"""AI-written insights from the fact pack, with graceful fallback to rules.

The model receives only the fact pack (schema + aggregated, code-computed
facts). It is asked to *select and explain* those facts, cite their IDs and
phrase recommendations as hypotheses. It never receives raw rows and is told
never to calculate new numbers; the fact-checker verifies that afterwards,
and a draft that fails the check is sent back once with the checker's verdict.
"""

from __future__ import annotations

import json
from typing import Any

from ai.client import AIError, GeminiClient
from ai.factcheck import NumberClaim, fact_check
from core.facts import FactPack
from core.formatting import plural
from core.insights_rules import Insights, Recommendation, Statement

_STATEMENT = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "fact_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["text", "fact_ids"],
}
INSIGHTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "array", "items": _STATEMENT, "minItems": 3, "maxItems": 3},
        "findings": {"type": "array", "items": _STATEMENT, "minItems": 3, "maxItems": 5},
        "recommendations": {
            "type": "array",
            "minItems": 2,
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "hypothesis": {"type": "string"},
                    "evidence": {"type": "string"},
                    "how_to_validate": {"type": "string"},
                    "fact_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["hypothesis", "evidence", "how_to_validate", "fact_ids"],
            },
        },
        "caveats": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 5},
    },
    "required": ["summary", "findings", "recommendations", "caveats"],
}

SYSTEM_PROMPT = """You are a careful senior data analyst writing for business stakeholders.
You receive a FACT PACK: the schema of a dataset plus facts that code has already computed.
Each fact has an id, a label, a value and a display string.

Rules you must follow:
1. Use only numbers that appear in the fact pack. Write them as in the "display" field
   (rounding is fine). Never calculate new numbers: no sums, differences, ratios or
   averages of facts, and no counts you derived yourself.
2. Cite the ids of every fact you use in "fact_ids". Do not put ids in the text.
3. Describe patterns; do not invent causes. Any explanation is a hypothesis ("may", "could").
4. Recommendations are hypotheses with "evidence" (from cited facts) and "how_to_validate"
   (a concrete check the analyst could run).
5. Caveats must mention material data-quality issues from the health facts and the limits
   of the analysis.
6. {language_rule}
Return exactly 3 summary bullets, 3-5 findings, 2-4 recommendations and 2-5 caveats."""


# Languages the AI can write in. All are covered by the PDF's DejaVu font.
LANGUAGES = {
    "English": "English",
    "Español": "Spanish",
    "Français": "French",
    "Deutsch": "German",
    "Português": "Portuguese",
    "Italiano": "Italian",
    "Nederlands": "Dutch",
    "Tiếng Việt": "Vietnamese",
}
DEFAULT_LANGUAGE = "English"


def system_prompt(language: str = DEFAULT_LANGUAGE) -> str:
    """The system prompt, with the writing-language rule filled in.

    Numbers must keep the fact pack's display format (period decimals, comma
    thousands, $ and %) in every language, so the fact-checker can verify them.
    """
    name = LANGUAGES.get(language, "English")
    if name == "English":
        rule = "Plain English, short sentences, no markdown, no emoji."
    else:
        rule = (
            f"Write every text field in {name}, in short, plain sentences with no markdown and no emoji. "
            "Keep column names and group labels exactly as in the fact pack. Write numbers exactly as in "
            'the "display" strings (for example $785.3K, 34.6%, 1,204), with a period as the decimal '
            f"separator, even if {name} normally uses a comma."
        )
    return SYSTEM_PROMPT.replace("{language_rule}", rule)


def build_prompt(pack: FactPack) -> str:
    """User prompt containing the fact pack JSON."""
    return (
        "Write an executive summary, key findings, recommendations and caveats for this dataset.\n"
        "FACT PACK (JSON):\n" + pack.to_json()
    )


def _statements(items: list[dict[str, Any]], valid: set[str]) -> list[Statement]:
    out = []
    for item in items:
        text = str(item.get("text", "")).strip()
        if text:
            out.append(Statement(text, [i for i in item.get("fact_ids", []) if i in valid]))
    return out


def parse_insights(payload: dict[str, Any], pack: FactPack, model: str) -> Insights:
    """Convert the model's JSON into :class:`Insights`, dropping unknown citations."""
    valid = set(pack.by_id())
    cited = {i for key in ("summary", "findings", "recommendations") for item in payload.get(key, []) for i in item.get("fact_ids", [])}
    unknown = cited - valid
    recs = [
        Recommendation(
            hypothesis=str(r.get("hypothesis", "")).strip(),
            evidence=str(r.get("evidence", "")).strip(),
            how_to_validate=str(r.get("how_to_validate", "")).strip(),
            fact_ids=[i for i in r.get("fact_ids", []) if i in valid],
        )
        for r in payload.get("recommendations", [])
        if r.get("hypothesis")
    ]
    insights = Insights(
        summary=_statements(payload.get("summary", []), valid)[:3],
        findings=_statements(payload.get("findings", []), valid)[:5],
        recommendations=recs[:4],
        caveats=[str(c).strip() for c in payload.get("caveats", []) if str(c).strip()][:5],
        source="ai",
        model=model,
    )
    if not insights.summary or not insights.findings:
        raise AIError("Gemini's response was missing required sections.")
    if unknown:
        insights.notice = (f"{plural(len(unknown), 'citation')} referred to facts that do not exist "
                           "and were removed.")
    return insights


def build_correction_prompt(pack: FactPack, payload: dict[str, Any], unverified: list[NumberClaim]) -> str:
    """Ask for a rewrite of ``payload`` that fixes the numbers the fact-check could not match.

    Like the first prompt it carries only the fact pack, plus the model's own previous answer
    and the checker's verdict on each failed number.
    """
    problems = "\n".join(f'- "{c.raw}": {c.reason or "no fact in the pack has this value"}' for c in unverified)
    return (
        "A checker compared every number in your previous answer with the fact pack. "
        "These numbers did not match:\n" + problems + "\n"
        "Rewrite the answer in the same JSON structure. For each of those numbers, either replace it with "
        'the right figure copied from a fact\'s "display" string, or remove the claim if no fact supports '
        "it. Do not calculate a replacement. Keep everything that was already correct.\n"
        "PREVIOUS ANSWER (JSON):\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        "FACT PACK (JSON):\n" + pack.to_json()
    )


def _corrected(
    client: GeminiClient, pack: FactPack, payload: dict[str, Any], first: Insights, language: str
) -> Insights:
    """Send a draft with unverified numbers back once. Returns the better of the two versions.

    The rewrite is kept only if it has fewer unverified numbers than the draft; if the second
    call fails, or there is no budget left for it, the draft stands and its numbers stay flagged.
    """
    before = fact_check(first.texts(), pack).unverified
    if not before or client.calls_left <= 0:
        return first
    try:
        rewrite = client.generate_json(build_correction_prompt(pack, payload, before), INSIGHTS_SCHEMA,
                                       system_prompt(language))
        second = parse_insights(rewrite, pack, client.model)
    except AIError:
        return first
    after = fact_check(second.texts(), pack).unverified
    if len(after) >= len(before):
        return first
    second.language = first.language
    outcome = (
        "Every number in the rewrite checks out." if not after
        else f"{plural(len(after), 'number')} in the rewrite still could not be matched and "
             f"{'is' if len(after) == 1 else 'are'} underlined below."
    )
    note = (f"The first draft had {plural(len(before), 'number')} that did not match the data, so Gemini was "
            f"asked to correct it. {outcome}")
    second.notice = f"{second.notice} {note}" if second.notice else note
    return second


def generate_ai_insights(
    client: GeminiClient, pack: FactPack, fallback: Insights, language: str = DEFAULT_LANGUAGE
) -> Insights:
    """Ask Gemini for insights; on any failure return ``fallback`` with a notice.

    A draft whose numbers do not all pass the fact-check is sent back once for correction
    (see :func:`_corrected`), which uses one more of the session's AI calls.
    """
    try:
        payload = client.generate_json(build_prompt(pack), INSIGHTS_SCHEMA, system_prompt(language))
        insights = parse_insights(payload, pack, client.model)
        insights.language = language if language in LANGUAGES else DEFAULT_LANGUAGE
        return _corrected(client, pack, payload, insights, language)
    except AIError as exc:
        reason = str(exc)
    except Exception:  # defensive: never let AI break the page
        reason = "An unexpected error occurred while generating AI insights."
    fallback_copy = Insights(
        summary=fallback.summary,
        findings=fallback.findings,
        recommendations=fallback.recommendations,
        caveats=fallback.caveats,
        source="rules",
        notice=f"AI insights are unavailable: {reason} Showing rule-based insights instead.",
    )
    return fallback_copy
