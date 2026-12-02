"""Internal, provisional transcript-only scoring policy for ClassSimVR simulations."""

from decimal import Decimal, ROUND_HALF_UP

from .assessment_contracts import list_bti_rubric

SCORING_POLICY_VERSION = "classsimvr-provisional-v1"
OVERALL_SCORE_LABEL = "Provisional ClassSimVR Simulation Score"

# The descriptors are provisional simulation anchors, not official PPST/BTI ratings.
# Indicator 1.7.1 is limited to its verbal component; non-verbal behavior is never inferred.
SCORE_ANCHORS = {
    "1.1.1": [
        "Transcript gives no assessable content explanation, or contains a clearly unsupported or incorrect claim.",
        "Transcript gives a limited explanation with substantial gaps or an unresolved content error.",
        "Transcript gives a mostly accurate, relevant explanation with minor omissions.",
        "Transcript gives a clear, accurate, well-connected explanation supported by the session context.",
    ],
    "1.5.1": [
        "No question or thinking prompt is evidenced in the teacher's words.",
        "Prompts recall or a short answer, with little invitation to explain reasoning.",
        "Includes an evidence-backed prompt that invites explanation or comparison.",
        "Consistently invites analysis, justification, multiple approaches, or creative reasoning in the cited speech.",
    ],
    "1.6.1": [
        "Transcript provides no clear language choice supporting comprehension.",
        "Language is used with limited adaptation or occasional clarity barriers visible in the words.",
        "Language choices generally support the lesson and clarify key ideas.",
        "Language or code-switching is purposefully adapted to make the cited explanation accessible.",
    ],
    "1.7.1": [
        "No transcript evidence of a deliberate verbal communication strategy is present; non-verbal conduct is not inferred.",
        "Transcript shows a limited verbal strategy, with little evidence of clarifying or checking understanding.",
        "Transcript shows clear verbal explanation, signposting, or clarification that supports communication.",
        "Transcript shows varied, purposeful verbal strategies that clarify and sustain classroom communication.",
    ],
    "2.2.1": [
        "No transcript evidence supports respectful, fair, or caring interaction.",
        "Some respectful language appears, but equitable or caring practice is not clearly sustained.",
        "Cited speech shows respectful responses and fair opportunities or expectations.",
        "Cited speech consistently demonstrates respect, care, and equitable treatment of learners.",
    ],
    "2.3.1": [
        "No spoken directions or activity structure are evidenced.",
        "Directions are incomplete or sequence is difficult to follow in the cited words.",
        "Cited directions establish a mostly clear sequence or transition for a learning activity.",
        "Cited directions clearly organize meaningful activity steps and transitions.",
    ],
    "2.4.1": [
        "No teacher speech inviting or supporting learner participation is evidenced.",
        "Participation is invited narrowly or with little opportunity to contribute.",
        "Cited speech provides relevant opportunities for learners to respond or participate.",
        "Cited speech offers varied, inclusive opportunities and actively invites learner contributions.",
    ],
    "2.5.1": [
        "No teacher speech supporting purposeful learning or learner responsibility is evidenced.",
        "A task is stated, but its learning purpose or learner responsibility is unclear.",
        "Cited speech connects an activity to a learning purpose or asks learners to reflect.",
        "Cited speech clearly supports goal awareness, reflection, or learner ownership of learning.",
    ],
    "2.6.1": [
        "No transcript evidence supports a rating of the teacher's verbal behavior guidance.",
        "Cited guidance is limited or unclear; no broader classroom conduct is inferred.",
        "Cited speech gives clear, respectful behavior expectations or redirection.",
        "Cited speech gives consistent, respectful, non-violent guidance tied to learning expectations.",
    ],
    "3.1.1": [
        "No transcript evidence supports adapting instruction to learner needs or differences.",
        "Cited speech acknowledges a learner need but provides little adaptation.",
        "Cited speech makes a relevant adjustment or offers an accessible alternative.",
        "Cited speech clearly adapts explanation, support, or challenge to evidenced learner needs.",
    ],
}

TOTAL_INDICATORS = len(list_bti_rubric())
RUBRIC_CODES = {item.bti_code for item in list_bti_rubric()}


def coverage_label(observed_count: int) -> str:
    if observed_count == 0:
        return "Insufficient Evidence"
    if observed_count <= 2:
        return "Very Limited Evidence"
    if observed_count <= 4:
        return "Limited Evidence"
    if observed_count <= 7:
        return "Partial Indicator Coverage"
    if observed_count <= 9:
        return "Broad Indicator Coverage"
    if observed_count == TOTAL_INDICATORS:
        return "Full Indicator Coverage"
    raise ValueError("observed indicator count is outside the rubric")


def score_indicators(indicators: list[dict]) -> dict:
    """Score only unique, observed 1–4 ratings that carry teacher evidence IDs."""
    if len(indicators) > TOTAL_INDICATORS:
        raise ValueError("indicator count exceeds the approved rubric")
    seen: set[str] = set()
    ratings: list[int] = []
    for item in indicators:
        code = item.get("bti_code")
        if not isinstance(code, str) or not code:
            raise ValueError("indicator code is required")
        if code not in RUBRIC_CODES:
            raise ValueError("indicator code is not part of the approved rubric")
        if code in seen:
            raise ValueError("duplicate indicator code")
        seen.add(code)
        observed = item.get("observed")
        score = item.get("score")
        refs = item.get("evidence_refs", [])
        if observed is False:
            reason = item.get("not_observed_reason")
            if score is not None or refs or not isinstance(reason, str) or not reason.strip():
                raise ValueError("Not Observed indicators require a reason and cannot have score or evidence references")
            continue
        if observed is not True or isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 4:
            raise ValueError("indicators require valid observed scores from 1 to 4")
        if code not in SCORE_ANCHORS:
            raise ValueError("indicator has no approved transcript-only rating anchors")
        if not isinstance(refs, list) or not refs or any(type(ref) is not int or ref <= 0 for ref in refs):
            raise ValueError("valid observed scores require teacher evidence reference IDs")
        if len(set(refs)) != len(refs):
            raise ValueError("duplicate evidence reference IDs")
        ratings.append(score)

    count = len(ratings)
    overall = None
    if count:
        mean = Decimal(sum(ratings)) / Decimal(count)
        normalized = ((mean - Decimal(1)) / Decimal(3)) * Decimal(100)
        overall = int(normalized.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        overall = min(100, max(0, overall))
    return {
        "scoring_policy": SCORING_POLICY_VERSION,
        "overall_score_label": OVERALL_SCORE_LABEL,
        "overall_score": overall,
        "observed_indicator_count": count,
        "indicator_count": TOTAL_INDICATORS,
        "coverage_label": coverage_label(count),
    }
