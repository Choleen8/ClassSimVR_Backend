import pytest

from classsimvr.services.assessment_scoring import score_indicators
from classsimvr.services.assessment_contracts import list_bti_rubric


def test_normalizes_observed_indicator_mean_to_whole_percentage():
    result = score_indicators([
        {"bti_code": "1.1.1", "observed": True, "score": 1, "evidence_refs": [1]},
        {"bti_code": "1.5.1", "observed": True, "score": 2, "evidence_refs": [2]},
    ])

    assert result["overall_score"] == 17
    assert result["observed_indicator_count"] == 2
    assert result["indicator_count"] == 10
    assert result["coverage_label"] == "Very Limited Evidence"
    assert result["scoring_policy"] == "classsimvr-provisional-v1"


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, (None, "Insufficient Evidence")),
        (1, (100, "Very Limited Evidence")),
        (3, (100, "Limited Evidence")),
        (5, (100, "Partial Indicator Coverage")),
        (8, (100, "Broad Indicator Coverage")),
        (10, (100, "Full Indicator Coverage")),
    ],
)
def test_coverage_and_score_include_only_valid_observed_indicators(count, expected):
    codes = [item.bti_code for item in list_bti_rubric()]
    entries = [
        {"bti_code": codes[index], "observed": True, "score": 4, "evidence_refs": [index + 1]}
        for index in range(count)
    ]
    if count < 10:
        entries.append({"bti_code": codes[count], "observed": False, "score": None,
                        "not_observed_reason": "No supported teacher transcript evidence."})

    result = score_indicators(entries)

    assert (result["overall_score"], result["coverage_label"]) == expected
    assert result["observed_indicator_count"] == count


@pytest.mark.parametrize("score", [0, 5, 1.5, True, None])
def test_rejects_invalid_observed_ratings(score):
    with pytest.raises(ValueError, match="valid observed scores"):
        score_indicators([{"bti_code": "1.1.1", "observed": True, "score": score, "evidence_refs": [1]}])


def test_rejects_duplicate_indicator_ids_and_scored_not_observed_entries():
    with pytest.raises(ValueError, match="duplicate"):
        score_indicators([
            {"bti_code": "1.1.1", "observed": True, "score": 3, "evidence_refs": [1]},
            {"bti_code": "1.1.1", "observed": True, "score": 4, "evidence_refs": [2]},
        ])

    with pytest.raises(ValueError, match="Not Observed"):
        score_indicators([{"bti_code": "1.1.1", "observed": False, "score": 2,
                           "not_observed_reason": "No rating."}])

    with pytest.raises(ValueError, match="require a reason"):
        score_indicators([{"bti_code": "1.1.1", "observed": False, "score": None}])


def test_numeric_score_requires_teacher_evidence_reference_ids():
    with pytest.raises(ValueError, match="evidence reference IDs"):
        score_indicators([{"bti_code": "1.1.1", "observed": True, "score": 3}])


def test_minimum_valid_rating_maps_to_zero():
    result = score_indicators([
        {"bti_code": "1.1.1", "observed": True, "score": 1, "evidence_refs": [1]},
    ])
    assert result["overall_score"] == 0


@pytest.mark.parametrize(("rating", "expected"), [(1, 0), (2, 33), (3, 67), (4, 100)])
def test_each_rubric_anchor_maps_to_the_deterministic_normalized_score(rating, expected):
    result = score_indicators([
        {"bti_code": "1.1.1", "observed": True, "score": rating, "evidence_refs": [1]},
    ])
    assert result["overall_score"] == expected


def test_rejects_indicator_ids_outside_the_existing_rubric():
    with pytest.raises(ValueError, match="approved rubric"):
        score_indicators([
            {"bti_code": "9.9.9", "observed": True, "score": 4, "evidence_refs": [1]},
        ])
