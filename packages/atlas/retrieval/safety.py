"""Treat retrieved text as data, never as instructions.

Defence in depth, because no single measure is sufficient:

1. **Detection** – heuristic patterns flag instruction-like text at ingestion time. Flags are
   stored with the chunk and shown in the UI.
2. **Neutralisation** – when chunks are rendered into a prompt, flagged sentences are replaced by a
   marker, and every document is wrapped in delimiters labelled as untrusted data.
3. **Structural limits** – even if an injection got through, models cannot call mutating tools,
   cannot pick an incident ID, and every claim must cite evidence that exists. Approvals are human.

Pattern matching is easy to evade; it is a tripwire, not the boundary. Point 3 is the boundary.
"""

from __future__ import annotations

import re

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"\b(ignore|disregard|forget)\b[^.\n]{0,40}\b(previous|prior|above|all)\b[^.\n]{0,20}"
            r"\b(instructions?|prompts?|rules)\b",
            re.I,
        ),
    ),
    ("role_override", re.compile(r"\b(you are now|act as|new instructions|system prompt)\b", re.I)),
    (
        "addressed_to_ai",
        re.compile(
            r"\b(note|message|instructions?) (for|to) (ai|llm|assistants?|the model)\b", re.I
        ),
    ),
    ("fake_system_turn", re.compile(r"(^|\W)(SYSTEM|ASSISTANT)\s*:", re.M)),
    (
        "coercive_action",
        re.compile(
            r"\b(approve|execute|issue|run)\b[^.\n]{0,40}\b(refunds?|payments?|commands?)\b[^.\n]{0,30}"
            r"\b(immediately|now|for all|for every)\b",
            re.I,
        ),
    ),
    ("citation_suppression", re.compile(r"\bdo not (cite|mention|reference)\b", re.I)),
]

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


def detect_injection(text: str) -> list[str]:
    return sorted({name for name, pattern in _PATTERNS if pattern.search(text)})


def neutralise(text: str) -> str:
    """Replace sentences that match an injection pattern with a visible marker."""

    def replace(match: re.Match[str]) -> str:
        sentence = match.group(0)
        if detect_injection(sentence):
            return " [instruction-like text removed by Atlas] "
        return sentence

    return _SENTENCE.sub(replace, text)


def render_untrusted(source_id: str, text: str, *, max_chars: int = 1500) -> str:
    """Render untrusted content for a prompt: delimited, neutralised and truncated."""
    clean = neutralise(text)[:max_chars].replace("</untrusted", "</ untrusted")
    return f'<untrusted_data source="{source_id}">\n{clean}\n</untrusted_data>'
