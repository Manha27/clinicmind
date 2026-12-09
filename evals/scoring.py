"""Deterministic answer scoring (no LLM judge): reproducible, free, and instant to re-run.

A question has:
  expect : list of groups; every group needs at least one of its variants in the answer
  stale  : outdated values. Mentioning one WITHOUT saying it changed counts as a stale answer
  wrong  : values that make the answer wrong however it is phrased
"""
import re

ABSTAIN = [[
    "don't know", "do not know", "not mentioned", "no information", "not stated", "isn't mentioned",
    "not provided", "unknown", "not available", "doesn't say", "does not say", "not recorded",
    "no record", "not specified", "cannot find", "can't find", "not in the", "no mention",
]]

# words that show the answer is talking about a CHANGE ("was 60k, now 80k"), not stating the old value
HEDGES = (
    "previously", "earlier", "before", "was ", "from ", "changed", "updated", "increased", "raised",
    "instead", "no longer", "used to", "initially", "originally", "lowered", "reduced", "moved", "rescheduled",
)


def normalize(text: str) -> str:
    """Lower-case and write money/number amounts the same way: 80k, 80,000, Rs. 80000, 0.8 lakh -> 80000."""
    t = text.lower().replace("’", "'").replace("₹", " ")
    t = re.sub(r"(?<=\d),(?=\d)", "", t)  # 80,000 -> 80000
    t = re.sub(r"\b(?:rs\.?|inr)\s*(?=\d)", "", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?)\b", lambda m: str(int(round(float(m[1]) * 100000))), t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*k\b", lambda m: str(int(round(float(m[1]) * 1000))), t)
    return re.sub(r"\s+", " ", t).strip()


def contains(normalized_text: str, variant: str) -> bool:
    """Whole-number aware: '60000' must not match inside '160000'."""
    return re.search(r"(?<!\d)" + re.escape(normalize(variant)) + r"(?!\d)", normalized_text) is not None



def score(answer: str, question: dict) -> tuple[bool, bool]:
    """Returns (correct, stale)."""
    a = normalize(answer or "")

    if question["expect"] == ABSTAIN:
        abstention_patterns = [
            r"i don't know",
            r"i do not know",
            r"not mentioned",
            r".+ (?:is|are) not (?:mentioned|recorded|specified|stated)(?: .+)?",
            r"there is no mention of .+",
            r"there is no information(?: about .+)?",
            r"(?:the )?(?:conversation|chat|context) (?:doesn't|does not) specify .+",
            r"i (?:cannot|can't) find .+",
            r".+ not available",
            r"not recorded",
            r"not specified",
            r"not stated",
        ]

        clean = re.sub(r"[.!?]+$", "", a).strip()

        is_abstention = any(
            re.fullmatch(pattern, clean)
            for pattern in abstention_patterns
        )

        return bool(is_abstention), False

    has_expected = all(
        any(contains(a, v) for v in group)
        for group in question["expect"]
    )

    stale = False

    for value in question.get("stale", []):
        escaped = re.escape(normalize(value))

        matches = list(re.finditer(
            r"(?<!\d)" + escaped + r"(?!\d)",
            a
        ))

        for match in matches:
            prefix = a[max(0, match.start() - 60):match.start()]

            historical_reference = re.search(
                r"(?:was|from|previously|earlier|originally|initially|"
                r"used to|changed from|increased from|reduced from)"
                r"\s+(?:rs\.?\s*)?$",
                prefix
            )

            if not historical_reference or not has_expected:
                stale = True
                break

        if stale:
            break

    wrong = any(
        contains(a, v) for v in question.get("wrong", [])
    )

    return has_expected and not stale and not wrong, stale