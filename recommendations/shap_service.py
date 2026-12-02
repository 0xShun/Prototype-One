from functools import lru_cache
from itertools import product
from math import factorial


SUPPORT_BANDS = ('Low', 'Moderate', 'High')


@lru_cache(maxsize=None)
def _uniform_likert_band_distribution(item_count, reverse_scored_indices, band_for_score):
    """Build band probabilities assuming each 1-5 answer is equally likely."""
    score_counts = {0: 1}
    reverse_scored_indices = set(reverse_scored_indices)

    for index in range(item_count):
        answer_scores = (
            tuple(6 - answer for answer in range(1, 6))
            if index in reverse_scored_indices
            else tuple(range(1, 6))
        )
        next_score_counts = {}
        for score, count in score_counts.items():
            for answer_score in answer_scores:
                total_score = score + answer_score
                next_score_counts[total_score] = (
                    next_score_counts.get(total_score, 0) + count
                )
        score_counts = next_score_counts

    band_counts = dict.fromkeys(SUPPORT_BANDS, 0)
    for score, count in score_counts.items():
        band = band_for_score(score, item_count)
        band_counts[band] += count

    total_patterns = 5 ** item_count
    return tuple(
        (band, count / total_patterns)
        for band, count in band_counts.items()
    )


def exact_shapley_values(instance, background, output_for_instance):
    """Return exact Shapley values for a small categorical feature set."""
    feature_names = tuple(instance)
    feature_count = len(feature_names)
    total_coalitions = 1 << feature_count
    baseline_values = {
        feature: tuple(background[feature])
        for feature in feature_names
    }

    def coalition_value(mask, target_output):
        fixed_features = {
            feature_names[index]: instance[feature_names[index]]
            for index in range(feature_count)
            if mask & (1 << index)
        }
        missing_features = [
            feature_names[index]
            for index in range(feature_count)
            if not mask & (1 << index)
        ]
        expected_output = 0.0
        background_choices = [
            baseline_values[feature]
            for feature in missing_features
        ]
        for choices in product(*background_choices):
            values = dict(fixed_features)
            probability = 1.0
            for feature, (band, band_probability) in zip(missing_features, choices):
                values[feature] = band
                probability *= band_probability
            if output_for_instance(values) == target_output:
                expected_output += probability
        return expected_output

    target_output = output_for_instance(instance)
    coalition_values = {
        mask: coalition_value(mask, target_output)
        for mask in range(total_coalitions)
    }
    denominator = factorial(feature_count)
    shapley_values = {}

    for feature_index, feature in enumerate(feature_names):
        feature_mask = 1 << feature_index
        contribution = 0.0
        for mask in range(total_coalitions):
            if mask & feature_mask:
                continue
            coalition_size = mask.bit_count()
            weight = (
                factorial(coalition_size)
                * factorial(feature_count - coalition_size - 1)
                / denominator
            )
            contribution += weight * (
                coalition_values[mask | feature_mask] - coalition_values[mask]
            )
        shapley_values[feature] = contribution

    return shapley_values


def support_factor_shap_values(
    bands,
    item_counts,
    band_for_score,
    output_for_instance,
):
    background = {
        factor: _uniform_likert_band_distribution(
            item_counts[factor],
            (3,) if factor == 'academic burnout' else (),
            band_for_score,
        )
        for factor in bands
    }
    return exact_shapley_values(bands, background, output_for_instance)
