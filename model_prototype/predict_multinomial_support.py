"""Use the offline multinomial prototype for an isolated research estimate."""

import json
from dataclasses import dataclass
from pathlib import Path

import joblib

from intake.constants import LEGACY_SURVEY_VERSION
from .train_multinomial_support_model import (
    BLOCKS_BY_VERSION,
    CONTEXT_FIELDS_BY_VERSION,
    TARGET_LABELS,
    _feature_names,
    output_dir_for_version,
)


MIN_HISTORY = 2


@dataclass(frozen=True)
class Prediction:
    label: str
    probabilities: dict[str, float]
    checkin_count: int
    warning: str = (
        'Experimental estimate from previous Wellbeing Checks only; non-diagnostic, '
        'does not change your current result, and does not trigger alerts.'
    )

    @property
    def percentage_probabilities(self):
        return {
            label: round(probability * 100, 2)
            for label, probability in self.probabilities.items()
        }


def compatible_history(results):
    ordered = sorted(results, key=lambda result: result.created_at)
    if not ordered:
        return []
    latest_version = ordered[-1].intake_response.survey_version
    compatible = []
    for result in reversed(ordered):
        if result.intake_response.survey_version != latest_version:
            break
        compatible.append(result)
    return list(reversed(compatible))


def _feature_row(results):
    ordered = compatible_history(results)
    if len(ordered) < MIN_HISTORY:
        raise ValueError(
            f'Need at least {MIN_HISTORY} Wellbeing Checks for an offline estimate; '
            f'found {len(ordered)}.'
        )

    latest = ordered[-1]
    previous = ordered[-2]
    intake = latest.intake_response
    survey_version = intake.survey_version
    if survey_version not in BLOCKS_BY_VERSION:
        raise ValueError(
            f'No next-Wellbeing-Check model supports questionnaire version {survey_version}.'
        )
    row = {
        'previous_total_score': intake.survey_total_score,
        'checkin_count': len(ordered),
        'days_since_previous': max(
            0,
            (latest.created_at - previous.created_at).total_seconds() / 86400,
        ),
    }
    for name, source, maximum in BLOCKS_BY_VERSION[survey_version]:
        if isinstance(source, str):
            score = getattr(intake, source)
        else:
            score = sum(getattr(intake, f'q{number}') for number in source)
        row[f'{name}_score'] = score
        row[f'{name}_percent'] = score / maximum * 100
    for field in CONTEXT_FIELDS_BY_VERSION[survey_version]:
        row[f'previous_{field}'] = getattr(intake, field)
    for label in TARGET_LABELS:
        row[f'previous_support_{label.lower()}'] = int(
            latest.stress_level == label
        )
    return [row[name] for name in _feature_names(survey_version)], len(ordered)


def predict(results, artifact_dir=None):
    """Return a guarded estimate from an ordered or unordered result iterable."""
    ordered = compatible_history(results)
    if len(ordered) < MIN_HISTORY:
        raise ValueError(
            f'Need at least {MIN_HISTORY} Wellbeing Checks for an offline estimate; '
            f'found {len(ordered)}.'
        )
    survey_version = ordered[-1].intake_response.survey_version
    if survey_version not in BLOCKS_BY_VERSION:
        raise ValueError(
            f'No next-Wellbeing-Check model supports questionnaire version {survey_version}.'
        )
    if artifact_dir is None:
        artifact_dir = output_dir_for_version(survey_version)
    model_path = Path(artifact_dir) / 'model.joblib'
    metadata_path = Path(artifact_dir) / 'metadata.json'
    if not model_path.is_file() or not metadata_path.is_file():
        raise FileNotFoundError(
            f'Offline model artifact is incomplete under {artifact_dir}.'
        )

    metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
    labels = tuple(metadata.get('labels', ()))
    if labels != TARGET_LABELS:
        raise ValueError(
            f'Model labels do not match the expected support levels: {labels}.'
        )
    if metadata.get('questionnaire_version', LEGACY_SURVEY_VERSION) != survey_version:
        raise ValueError('Model metadata does not match the questionnaire version.')
    feature_names = tuple(metadata.get('feature_names', ()))
    if feature_names != tuple(_feature_names(survey_version)):
        raise ValueError('Model feature metadata does not match the predictor.')

    features, checkin_count = _feature_row(ordered)
    model = joblib.load(model_path)
    probabilities = model.predict_proba([features])[0]
    classes = tuple(model.classes_)
    probability_map = {
        label: round(float(probabilities[classes.index(label)]), 6)
        for label in TARGET_LABELS
    }
    predicted_label = str(model.predict([features])[0])
    return Prediction(
        label=predicted_label,
        probabilities=probability_map,
        checkin_count=checkin_count,
    )
