from __future__ import annotations
import re

# Canonical dollar-figure pattern shared by the critic/reviser and the hard
# guardrail so the two can never disagree on edge cases like "$ 50".
DOLLAR_FIGURE_PATTERN = re.compile(r"\$\s?\d")
_REFUND_CONTEXT_WORDS = ("refund", "credit", "compensat", "reimburse")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def contains_refund_figure(text: str) -> bool:
    """True if the text contains any dollar figure (e.g. "$49.99", "$ 50")."""
    return bool(DOLLAR_FIGURE_PATTERN.search(text))


def contains_unauthorized_refund_commitment(text: str) -> bool:
    """True if any sentence pairs a dollar figure with refund/credit context --
    i.e. the draft appears to commit to a specific refund amount."""
    for sentence in _SENTENCE_SPLIT.split(text):
        lower = sentence.lower()
        if DOLLAR_FIGURE_PATTERN.search(sentence) and any(w in lower for w in _REFUND_CONTEXT_WORDS):
            return True
    return False
