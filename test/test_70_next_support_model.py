import json
import random
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import joblib
from django.test import SimpleTestCase
from django.utils import timezone

from intake.constants import CURRENT_SURVEY_VERSION, LEGACY_SURVEY_VERSION
from intake.models import IntakeResponse
from intake.views import _generate_survey_result
from model_prototype.generate_next_support_qa_data import _responses_for_level
from model_prototype.predict_multinomial_support import compatible_history, predict
from model_prototype.train_multinomial_support_model import (
    MIN_TRANSITIONS,
    TARGET_LABELS,
    _feature_names,
    build_transition_rows,
    train,
)


class NextSupportModelTests(SimpleTestCase):
    def test_qa_generator_uses_current_questionnaire_and_real_scoring_rules(self):
        rng = random.Random(42)

        for support_level in TARGET_LABELS:
            response = IntakeResponse(
                survey_version=CURRENT_SURVEY_VERSION,
                **_responses_for_level(support_level, rng),
            )

            generated_level, _, _, _ = _generate_survey_result(response)

            self.assertEqual(generated_level, support_level)
            self.assertEqual(
                len([name for name in response.__dict__ if name.startswith('q')]),
                22,
            )

    def make_result(self, student_id, survey_version, support_level, days):
        response = IntakeResponse(
            survey_version=survey_version,
            **{
                f'q{question}': 1 + ((student_id + days + question) % 5)
                for question in range(1, 23)
            },
        )
        response.student_id = student_id
        return SimpleNamespace(
            intake_response=response,
            stress_level=support_level,
            created_at=timezone.now() + timedelta(days=days),
        )

    def make_training_histories(self):
        sequences = []
        labels = ('Low', 'Moderate', 'High', 'Low', 'Moderate')
        for student_id in range(10):
            sequences.append([
                self.make_result(
                    student_id,
                    CURRENT_SURVEY_VERSION,
                    label,
                    student_id * 100 + checkin_index * 7,
                )
                for checkin_index, label in enumerate(labels)
            ])
        return sequences

    def test_transition_rows_use_version_two_scored_blocks_and_skip_version_changes(self):
        legacy_history = [
            self.make_result(1, LEGACY_SURVEY_VERSION, 'Low', 0),
            self.make_result(1, LEGACY_SURVEY_VERSION, 'Moderate', 7),
            self.make_result(1, CURRENT_SURVEY_VERSION, 'High', 14),
            self.make_result(1, CURRENT_SURVEY_VERSION, 'Low', 21),
        ]

        rows = build_transition_rows([legacy_history])

        self.assertEqual([row['survey_version'] for row in rows], [1, 2])
        self.assertEqual([row['checkin_count'] for row in rows], [1, 1])
        current_intake = legacy_history[2].intake_response
        current_row = rows[1]
        self.assertEqual(
            current_row['academic_burnout_score'],
            current_intake.academic_burnout_score,
        )
        self.assertEqual(
            current_row['academic_stress_percent'],
            current_intake.academic_stress_score / 25 * 100,
        )
        self.assertNotIn('previous_workload_hours', current_row)

    def test_version_two_model_trains_and_predicts_from_compatible_history(self):
        histories = self.make_training_histories()
        rows = build_transition_rows(histories, survey_version=CURRENT_SURVEY_VERSION)
        model, feature_names, metrics = train(rows, survey_version=CURRENT_SURVEY_VERSION)

        self.assertGreaterEqual(len(rows), MIN_TRANSITIONS)
        self.assertEqual(metrics['questionnaire_version'], CURRENT_SURVEY_VERSION)
        self.assertEqual(feature_names, _feature_names(CURRENT_SURVEY_VERSION))
        self.assertNotIn('previous_workload_hours', feature_names)

        with tempfile.TemporaryDirectory() as temporary_directory:
            artifact_dir = Path(temporary_directory)
            joblib.dump(model, artifact_dir / 'model.joblib')
            (artifact_dir / 'metadata.json').write_text(json.dumps({
                'feature_names': feature_names,
                'labels': list(TARGET_LABELS),
                'questionnaire_version': CURRENT_SURVEY_VERSION,
            }), encoding='utf-8')

            prediction = predict(histories[0], artifact_dir=artifact_dir)

        self.assertIn(prediction.label, TARGET_LABELS)
        self.assertEqual(prediction.checkin_count, 5)
        self.assertAlmostEqual(sum(prediction.probabilities.values()), 1, places=5)

    def test_predict_requires_two_checkins_and_does_not_cross_questionnaire_versions(self):
        first = self.make_result(2, LEGACY_SURVEY_VERSION, 'Low', 0)
        second = self.make_result(2, CURRENT_SURVEY_VERSION, 'Moderate', 7)
        latest = self.make_result(2, CURRENT_SURVEY_VERSION, 'High', 14)

        self.assertEqual(compatible_history([first, second, latest]), [second, latest])
        with self.assertRaisesRegex(ValueError, 'Need at least 2 Wellbeing Checks'):
            predict([second])

    def test_training_requires_enough_transitions_and_all_support_levels(self):
        histories = self.make_training_histories()
        rows = build_transition_rows(histories, survey_version=CURRENT_SURVEY_VERSION)

        with self.assertRaisesRegex(ValueError, f'Need at least {MIN_TRANSITIONS}'):
            train(rows[:MIN_TRANSITIONS - 1], survey_version=CURRENT_SURVEY_VERSION)

        low_only = [{**row, 'target': 'Low'} for row in rows]
        with self.assertRaisesRegex(ValueError, 'must contain all support levels'):
            train(low_only, survey_version=CURRENT_SURVEY_VERSION)
