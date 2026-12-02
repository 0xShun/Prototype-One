"""Train an offline, non-diagnostic next-check-in support-level prototype."""

import argparse
import json
import os
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

import joblib
from django import setup
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from intake.constants import CURRENT_SURVEY_VERSION, LEGACY_SURVEY_VERSION


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / 'model_prototype' / 'model_artifacts' / 'multinomial_support'
MIN_TRANSITIONS = 30
RANDOM_STATE = 42
TARGET_LABELS = ('Low', 'Moderate', 'High')
LEGACY_BLOCKS = (
    ('academic_burnout', tuple(range(1, 6)), 25),
    ('academic_stress', tuple(range(6, 11)), 25),
    ('social_media', tuple(range(11, 17)), 30),
    ('sleep_patterns', tuple(range(17, 21)), 20),
)
CURRENT_BLOCKS = (
    ('academic_burnout', 'academic_burnout_score', 35),
    ('academic_stress', 'academic_stress_score', 25),
    ('social_media', 'social_media_score', 30),
    ('sleep_patterns', 'sleep_patterns_score', 20),
)
CONTEXT_FIELDS = (
    'workload_hours',
    'sleep_hours',
    'study_habit_score',
    'social_media_hours',
    'deadline_pressure',
    'class_load',
    'mood_energy',
    'exercise_minutes',
    'sleep_consistency',
)
BLOCKS_BY_VERSION = {
    LEGACY_SURVEY_VERSION: LEGACY_BLOCKS,
    CURRENT_SURVEY_VERSION: CURRENT_BLOCKS,
}
CONTEXT_FIELDS_BY_VERSION = {
    LEGACY_SURVEY_VERSION: CONTEXT_FIELDS,
    CURRENT_SURVEY_VERSION: (),
}


def output_dir_for_version(survey_version):
    if survey_version not in BLOCKS_BY_VERSION:
        raise ValueError(f'Unsupported questionnaire version: {survey_version}.')
    if survey_version == LEGACY_SURVEY_VERSION:
        return OUTPUT_DIR
    return OUTPUT_DIR / f'version_{survey_version}'


def _configure_django():
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'studentsense.settings')
    setup()


def _feature_names(survey_version):
    if survey_version not in BLOCKS_BY_VERSION:
        raise ValueError(f'Unsupported questionnaire version: {survey_version}.')
    blocks = BLOCKS_BY_VERSION[survey_version]
    names = ['previous_total_score', 'checkin_count', 'days_since_previous']
    names.extend(f'{name}_score' for name, _, _ in blocks)
    names.extend(f'{name}_percent' for name, _, _ in blocks)
    names.extend(
        f'previous_{field}'
        for field in CONTEXT_FIELDS_BY_VERSION[survey_version]
    )
    names.extend(f'previous_support_{label.lower()}' for label in TARGET_LABELS)
    return names


def _row_from_pair(previous, current, checkin_count):
    previous_intake = previous.intake_response
    survey_version = previous_intake.survey_version
    if (
        survey_version not in BLOCKS_BY_VERSION
        or current.intake_response.survey_version != survey_version
    ):
        return None
    current_result = current.stress_level
    if current_result not in TARGET_LABELS or previous.stress_level not in TARGET_LABELS:
        return None

    row = {
        'student_id': previous_intake.student_id,
        'survey_version': survey_version,
        'target': current_result,
        'previous_total_score': previous_intake.survey_total_score,
        'checkin_count': checkin_count,
        'days_since_previous': max(
            0,
            (current.created_at - previous.created_at).total_seconds() / timedelta(days=1).total_seconds(),
        ),
    }
    for name, source, maximum in BLOCKS_BY_VERSION[survey_version]:
        if isinstance(source, str):
            score = getattr(previous_intake, source)
        else:
            score = sum(getattr(previous_intake, f'q{number}') for number in source)
        row[f'{name}_score'] = score
        row[f'{name}_percent'] = score / maximum * 100
    for field in CONTEXT_FIELDS_BY_VERSION[survey_version]:
        row[f'previous_{field}'] = getattr(previous_intake, field)
    for label in TARGET_LABELS:
        row[f'previous_support_{label.lower()}'] = int(previous.stress_level == label)
    return row


def build_transition_rows(results, survey_version=None):
    rows = []
    for student_results in results:
        ordered = sorted(student_results, key=lambda result: result.created_at)
        checkin_count = 1
        for previous, current in zip(ordered, ordered[1:]):
            previous_version = previous.intake_response.survey_version
            current_version = current.intake_response.survey_version
            if previous_version != current_version:
                checkin_count = 1
                continue
            if survey_version is not None and current_version != survey_version:
                checkin_count = 1
                continue
            row = _row_from_pair(previous, current, checkin_count)
            if row:
                rows.append(row)
                checkin_count += 1
            else:
                checkin_count = 1
    return rows


def train(rows, survey_version=None):
    if len(rows) < MIN_TRANSITIONS:
        raise ValueError(
            f'Need at least {MIN_TRANSITIONS} student check-in transitions; found {len(rows)}.'
        )
    row_versions = {row.get('survey_version') for row in rows}
    if survey_version is None:
        if len(row_versions) != 1 or None in row_versions:
            raise ValueError('Training rows must identify one questionnaire version.')
        survey_version = next(iter(row_versions))
    if survey_version not in BLOCKS_BY_VERSION or row_versions != {survey_version}:
        raise ValueError('Training rows must all use the selected questionnaire version.')
    labels = sorted({row['target'] for row in rows}, key=TARGET_LABELS.index)
    if tuple(labels) != TARGET_LABELS:
        raise ValueError(f'Training data must contain all support levels: {TARGET_LABELS}; found {labels}.')

    feature_names = _feature_names(survey_version)
    groups = [row['student_id'] for row in rows]
    X = [[row[name] for name in feature_names] for row in rows]
    y = [row['target'] for row in rows]
    splitter = GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=RANDOM_STATE)
    train_indices, test_indices = next(splitter.split(X, y, groups))
    train_labels = {y[index] for index in train_indices}
    test_labels = {y[index] for index in test_indices}
    if train_labels != set(TARGET_LABELS) or test_labels != set(TARGET_LABELS):
        raise ValueError('Student-level split must contain Low, Moderate, and High in both partitions.')

    model = Pipeline([
        ('scale', StandardScaler()),
        ('classifier', LogisticRegression(
            class_weight='balanced',
            max_iter=2000,
            random_state=RANDOM_STATE,
        )),
    ])
    model.fit([X[index] for index in train_indices], [y[index] for index in train_indices])
    predictions = model.predict([X[index] for index in test_indices])
    metrics = {
        'transitions': len(rows),
        'train_transitions': len(train_indices),
        'test_transitions': len(test_indices),
        'train_students': len({groups[index] for index in train_indices}),
        'test_students': len({groups[index] for index in test_indices}),
        'class_counts': dict(Counter(y)),
        'accuracy': accuracy_score([y[index] for index in test_indices], predictions),
        'balanced_accuracy': balanced_accuracy_score([y[index] for index in test_indices], predictions),
        'macro_f1': f1_score([y[index] for index in test_indices], predictions, average='macro'),
        'confusion_matrix': confusion_matrix(
            [y[index] for index in test_indices],
            predictions,
            labels=TARGET_LABELS,
        ).tolist(),
        'target': 'next_checkin_support_level',
        'questionnaire_version': survey_version,
        'prototype_warning': (
            'Experimental research estimate from previous check-ins only; '
            'non-diagnostic and does not change current results or trigger alerts.'
        ),
    }
    return model, feature_names, metrics


def main(survey_version=CURRENT_SURVEY_VERSION):
    _configure_django()
    from intake.models import Result

    results = (
        Result.objects.filter(
            archived_at__isnull=True,
            intake_response__survey_version=survey_version,
        )
        .select_related('intake_response')
        .order_by('intake_response__student_id', 'created_at')
    )
    grouped = {}
    for result in results:
        grouped.setdefault(result.intake_response.student_id, []).append(result)
    rows = build_transition_rows(grouped.values(), survey_version=survey_version)
    try:
        model, feature_names, metrics = train(rows, survey_version=survey_version)
    except ValueError as error:
        raise SystemExit(
            f'Cannot train questionnaire version {survey_version}: {error}'
        ) from error

    output_dir = output_dir_for_version(survey_version)
    output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, output_dir / 'model.joblib')
    (output_dir / 'metadata.json').write_text(json.dumps({
        'feature_names': feature_names,
        'labels': list(TARGET_LABELS),
        'questionnaire_version': survey_version,
        'minimum_transitions': MIN_TRANSITIONS,
        'metrics': metrics,
    }, indent=2, default=float), encoding='utf-8')
    print(json.dumps(metrics, indent=2, default=float))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--survey-version',
        type=int,
        choices=tuple(BLOCKS_BY_VERSION),
        default=CURRENT_SURVEY_VERSION,
        help='Questionnaire version to train (defaults to the current version).',
    )
    main(parser.parse_args().survey_version)
