"""Train a versioned, non-diagnostic support signal from synthetic check-ins."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import lightgbm as lgb
import numpy as np
from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix
from sklearn.model_selection import train_test_split

from intake.constants import CURRENT_SURVEY_VERSION

OUTPUT_DIR = ROOT / 'intake' / 'model_artifacts' / f'version_{CURRENT_SURVEY_VERSION}'
QUESTION_NAMES = [f'q{i}' for i in range(1, 23)]
FEATURE_NAMES = [
    'academic_burnout_score',
    'academic_stress_score',
    'social_media_score',
    'sleep_patterns_score',
]
LABELS = ['Low', 'Moderate', 'High']
SEED = 20261113
SAMPLES_PER_LABEL = 4000


def _survey_labels(rows):
    blocks = (
        rows[:, :3].sum(axis=1) + (6 - rows[:, 3]) + rows[:, 4:7].sum(axis=1),
        rows[:, 7:12].sum(axis=1),
        rows[:, 12:18].sum(axis=1),
        rows[:, 18:22].sum(axis=1),
    )
    bands = []
    for scores, count in zip(blocks, (7, 5, 6, 4)):
        third = (count * 5 - count) / 3
        bands.append(np.where(
            scores <= count + third,
            0,
            np.where(scores <= count + (third * 2), 1, 2),
        ))
    bands = np.stack(bands, axis=1)
    high_count = (bands == 2).sum(axis=1)
    moderate_count = (bands == 1).sum(axis=1)
    high = (high_count >= 2) | (
        (bands[:, 0] == 2) & np.isin(bands[:, 1], (1, 2))
    )
    moderate = ~high & ((high_count >= 1) | (moderate_count >= 2))
    return np.where(high, 2, np.where(moderate, 1, 0))


def survey_label(row):
    return LABELS[_survey_labels(np.asarray(row).reshape(1, -1))[0]]


def _model_features(rows):
    return np.column_stack((
        rows[:, :3].sum(axis=1) + (6 - rows[:, 3]) + rows[:, 4:7].sum(axis=1),
        rows[:, 7:12].sum(axis=1),
        rows[:, 12:18].sum(axis=1),
        rows[:, 18:22].sum(axis=1),
    ))


def generate_training_data(samples_per_label=SAMPLES_PER_LABEL, seed=SEED):
    rng = np.random.default_rng(seed)
    rows_by_label = [[] for _ in LABELS]
    while any(len(rows) < samples_per_label for rows in rows_by_label):
        candidates = rng.integers(
            1,
            6,
            size=(50000, len(QUESTION_NAMES)),
        )
        candidate_labels = _survey_labels(candidates)
        for label, rows in enumerate(rows_by_label):
            remaining = samples_per_label - len(rows)
            if remaining > 0:
                matching = candidates[candidate_labels == label][:remaining]
                rows.extend(matching)
    rows = np.concatenate([
        np.asarray(rows, dtype=np.int8) for rows in rows_by_label
    ])
    labels = np.repeat(np.arange(len(LABELS)), samples_per_label)
    return rows, labels


def _train(rows, labels):
    dataset = lgb.Dataset(rows, label=labels, feature_name=FEATURE_NAMES)
    return lgb.train(
        {
            'objective': 'multiclass',
            'num_class': len(LABELS),
            'learning_rate': 0.05,
            'num_leaves': 31,
            'min_data_in_leaf': 20,
            'feature_fraction': 0.9,
            'bagging_fraction': 0.9,
            'bagging_freq': 1,
            'verbosity': -1,
            'seed': SEED,
        },
        dataset,
        num_boost_round=180,
    )


def main():
    rows, labels = generate_training_data()
    features = _model_features(rows)
    train_rows, test_rows, train_labels, test_labels = train_test_split(
        features,
        labels,
        test_size=0.2,
        random_state=SEED,
        stratify=labels,
    )
    evaluation_model = _train(train_rows, train_labels)
    predicted_labels = evaluation_model.predict(test_rows).argmax(axis=1)
    metrics = {
        'accuracy': accuracy_score(test_labels, predicted_labels),
        'balanced_accuracy': balanced_accuracy_score(test_labels, predicted_labels),
        'confusion_matrix': confusion_matrix(
            test_labels,
            predicted_labels,
            labels=range(len(LABELS)),
        ).tolist(),
    }
    model = _train(features, labels)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    model.save_model(str(OUTPUT_DIR / 'studentsense_support_model.txt'))
    (OUTPUT_DIR / 'metadata.json').write_text(
        json.dumps({
            'labels': LABELS,
            'features': FEATURE_NAMES,
            'questions': QUESTION_NAMES,
            'questionnaire_version': CURRENT_SURVEY_VERSION,
            'random_seed': SEED,
            'training_rows': len(rows),
            'samples_per_label': SAMPLES_PER_LABEL,
            'training_class_counts': {
                label: int((labels == index).sum())
                for index, label in enumerate(LABELS)
            },
            'sampling_method': (
                'Equal samples per scoring label selected from uniformly generated '
                '1-5 response patterns.'
            ),
            'evaluation_rows': len(test_rows),
            'evaluation_metrics': metrics,
            'training_note': (
                'Synthetic responses labeled by the StudentSense questionnaire scoring '
                'rules, sampled equally across labels. Metrics measure reproduction of '
                'those rules only; probabilities are not real-world prevalence estimates '
                'and do not validate student wellbeing outcomes or clinical use.'
            ),
        }, indent=2),
        encoding='utf-8',
    )
    print(json.dumps({
        'training_rows': len(rows),
        'evaluation_rows': len(test_rows),
        'labels': LABELS,
        'evaluation_metrics': metrics,
        'artifact_directory': str(OUTPUT_DIR),
    }, indent=2))


if __name__ == '__main__':
    main()
