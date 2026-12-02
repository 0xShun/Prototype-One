import json
import logging
from pathlib import Path

from .constants import CURRENT_SURVEY_VERSION, LEGACY_SURVEY_VERSION

logger = logging.getLogger(__name__)
MODEL_DIR = Path(__file__).resolve().parent / 'model_artifacts'
MODEL_PATHS = {
    LEGACY_SURVEY_VERSION: (
        MODEL_DIR / 'studentsense_support_model.txt',
        MODEL_DIR / 'metadata.json',
    ),
    CURRENT_SURVEY_VERSION: (
        MODEL_DIR / f'version_{CURRENT_SURVEY_VERSION}' / 'studentsense_support_model.txt',
        MODEL_DIR / f'version_{CURRENT_SURVEY_VERSION}' / 'metadata.json',
    ),
}
LABELS = ('Low', 'Moderate', 'High')
QUESTION_COUNTS = {
    LEGACY_SURVEY_VERSION: 20,
    CURRENT_SURVEY_VERSION: 22,
}
BLOCKS = (
    ('Academic burnout', 'academic_burnout_score', 'academic_burnout'),
    ('Academic stress and workload', 'academic_stress_score', 'academic_stress'),
    ('Social media usage', 'social_media_score', 'social_media'),
    ('Sleep patterns and habits', 'sleep_patterns_score', 'sleep_patterns'),
)


def predict_support_signal(intake):
    model_paths = MODEL_PATHS.get(intake.survey_version)
    if model_paths is None:
        return {
            'label': 'Unavailable',
            'probabilities': {},
            'factors': ['A model trained for this questionnaire version is not available.'],
        }
    model_path, metadata_path = model_paths
    if not model_path.exists() or not metadata_path.exists():
        return {
            'label': 'Unavailable',
            'probabilities': {},
            'factors': ['Generated response patterns are not available in this environment.'],
        }

    try:
        import lightgbm as lgb

        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        if intake.survey_version == CURRENT_SURVEY_VERSION:
            feature_names = [score_attribute for _, score_attribute, _ in BLOCKS]
            question_names = [
                f'q{i}'
                for i in range(1, QUESTION_COUNTS[intake.survey_version] + 1)
            ]
            if metadata.get('questions') != question_names:
                raise ValueError('Model question metadata does not match the questionnaire.')
        else:
            feature_names = [
                f'q{i}'
                for i in range(1, QUESTION_COUNTS[intake.survey_version] + 1)
            ]
        if metadata.get('features') != feature_names:
            raise ValueError('Model feature metadata does not match the questionnaire.')
        if metadata.get('labels') != list(LABELS):
            raise ValueError('Model label metadata does not match the support levels.')
        if metadata.get('questionnaire_version', LEGACY_SURVEY_VERSION) != intake.survey_version:
            raise ValueError('Model metadata does not match the questionnaire version.')
        model = lgb.Booster(model_file=str(model_path))
        features = [[getattr(intake, name) for name in feature_names]]
        probabilities = model.predict(features)[0]
        labels = metadata['labels']
        predicted_index = max(range(len(probabilities)), key=probabilities.__getitem__)
        maxima = intake.survey_block_maxima
        block_scores = [
            (
                name,
                getattr(intake, score_attribute),
                maxima[maximum_key],
            )
            for name, score_attribute, maximum_key in BLOCKS
        ]
        factors = [
            f'{name} ({score}/{maximum})'
            for name, score, maximum in block_scores
        ]
        factors.sort(
            key=lambda factor: int(factor.rsplit('(', 1)[1].split('/', 1)[0]),
            reverse=True,
        )
        return {
            'label': labels[predicted_index],
            'probabilities': {
                labels[index]: round(float(probability) * 100, 1)
                for index, probability in enumerate(probabilities)
            },
            'factors': factors[:3],
        }
    except (ImportError, OSError, KeyError, TypeError, ValueError, IndexError):
        logger.exception('Unable to generate the StudentSense model support signal.')
        return {
            'label': 'Unavailable',
            'probabilities': {},
            'factors': ['Generated response patterns are not available in this environment.'],
        }
