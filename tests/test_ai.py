"""Tests for the Gemini client wrapper and AI insights (no network calls)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ai.client import CALLS_KEY, AIError, GeminiClient, retry_after
from ai.factcheck import fact_check
from ai.insights_ai import (
    build_correction_prompt,
    build_prompt,
    generate_ai_insights,
    parse_insights,
)
from core.pipeline import analyze, prepare
from core.samples import EXAMPLES


class FakeError(Exception):
    """Mimics google.genai.errors.APIError (has a ``code``)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"HTTP {code}")
        self.code = code


class FakeModels:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def generate_content(self, model, contents, config):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)


def make_client(outcomes, counter=None, max_calls=10):
    fake = SimpleNamespace(models=FakeModels(outcomes))
    client = GeminiClient(
        "k",
        "test-model",
        counter if counter is not None else {},
        max_calls=max_calls,
        client_factory=lambda key: fake,
        sleep=lambda s: None,
    )
    return client, fake.models


@pytest.fixture(scope="module")
def retail():
    ex = EXAMPLES["retail"]
    return analyze(prepare(ex.read_bytes(), ex.filename))


def _payload(analysis) -> dict:
    f = analysis.facts.by_id()
    return {
        "summary": [
            {"text": f"Total revenue is {f['kpi.metric'].display}.", "fact_ids": ["kpi.metric"]},
            {"text": f"There are {f['dataset.rows'].display} records.", "fact_ids": ["dataset.rows"]},
            {"text": "Electronics leads.", "fact_ids": ["top.1.label", "made.up"]},
        ],
        "findings": [{"text": f"Health score is {f['health.score'].display}.", "fact_ids": ["health.score"]}] * 3,
        "recommendations": [{"hypothesis": "H", "evidence": "E", "how_to_validate": "V", "fact_ids": ["kpi.metric"]}] * 2,
        "caveats": ["Duplicates exist.", "Revenue may grow 12.5% next year."],
    }


def test_retries_then_succeeds():
    client, models = make_client([FakeError(503), FakeError(429), json.dumps({"ok": True})])
    assert client.generate_json("p", {}, "s") == {"ok": True}
    assert models.calls == 3
    assert client.calls_used == 1


def test_non_retryable_error_is_friendly():
    client, models = make_client([FakeError(404)])
    with pytest.raises(AIError, match="model was not found"):
        client.generate_json("p", {}, "s")
    assert models.calls == 1


class RateLimited(FakeError):
    """A 429 carrying the wait the way Gemini writes it."""

    def __init__(self, detail: str) -> None:
        super().__init__(429)
        self.detail = detail

    def __str__(self) -> str:
        return f"429 RESOURCE_EXHAUSTED. {self.detail}"


@pytest.mark.parametrize(
    ("detail", "seconds"),
    [
        ("You exceeded your current quota. Please retry in 26.433s.", 26.433),
        ("{'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '41s'}", 41.0),
        ('{"retryDelay": "7s"}', 7.0),
        ("Quota exceeded.", None),
    ],
)
def test_retry_after_reads_the_wait_gemini_asks_for(detail, seconds):
    assert retry_after(RateLimited(detail)) == seconds


def test_a_long_rate_limit_fails_fast_and_says_how_long_to_wait():
    """Sleeping through a 26 second limit would freeze the page; two quick retries cannot work either."""
    slept: list[float] = []
    client, models = make_client([RateLimited("Please retry in 26.4s."), json.dumps({"ok": True})])
    client._sleep = slept.append
    with pytest.raises(AIError, match="Try again in about 30 seconds"):
        client.generate_json("p", {}, "s")
    assert models.calls == 1 and slept == []


def test_a_short_rate_limit_waits_exactly_as_long_as_asked():
    slept: list[float] = []
    client, models = make_client([RateLimited("Please retry in 3.5s."), json.dumps({"ok": True})])
    client._sleep = slept.append
    assert client.generate_json("p", {}, "s") == {"ok": True}
    assert slept == [3.5] and models.calls == 2


def test_a_used_up_daily_quota_is_named_as_such():
    quota = "Quota exceeded for metric: generate_content_free_tier_requests, limit: 50, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier. Please retry in 40s."
    client, _ = make_client([RateLimited(quota)])
    with pytest.raises(AIError, match="daily Gemini quota is used up"):
        client.generate_json("p", {}, "s")


@pytest.mark.parametrize("outcomes", [[FakeError(500)] * 3, [RateLimited("Please retry in 60s.")], [FakeError(403)]])
def test_a_call_that_never_got_an_answer_is_not_charged(outcomes):
    counter = {CALLS_KEY: 4}
    client, _ = make_client(outcomes, counter=counter)
    with pytest.raises(AIError):
        client.generate_json("p", {}, "s")
    assert counter[CALLS_KEY] == 4 and client.calls_left == 6


def test_an_answer_that_cannot_be_used_is_still_charged():
    counter = {CALLS_KEY: 4}
    client, _ = make_client(["not json"], counter=counter)
    with pytest.raises(AIError):
        client.generate_json("p", {}, "s")
    assert counter[CALLS_KEY] == 5  # Gemini did the work, so it counts


def test_session_budget_enforced():
    client, _ = make_client([json.dumps({})], counter={CALLS_KEY: 2}, max_calls=2)
    with pytest.raises(AIError, match="used its 2 AI calls"):
        client.generate_json("p", {}, "s")


def test_invalid_json_raises():
    client, _ = make_client(["not json"])
    with pytest.raises(AIError, match="not valid JSON"):
        client.generate_json("p", {}, "s")


def test_parse_drops_unknown_citations_and_factcheck_flags(retail):
    insights = parse_insights(_payload(retail), retail.facts, "test-model")
    assert insights.source == "ai"
    assert "made.up" not in insights.cited_ids()
    assert insights.notice and "removed" in insights.notice
    report = fact_check(insights.texts(), retail.facts)
    assert [c.raw for c in report.unverified] == ["12.5%"]


def test_fallback_on_error(retail):
    client, _ = make_client([FakeError(500)] * 3)
    result = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert result.source == "rules"
    assert "unavailable" in result.notice
    assert result.summary == retail.rule_insights.summary


def _clean_payload(analysis) -> dict:
    payload = _payload(analysis)
    payload["caveats"] = ["Duplicates exist.", "Growth next year is not something this file can show."]
    return payload


def test_a_draft_with_unverified_numbers_is_sent_back_once(retail):
    """The first draft invents 12.5%; the rewrite drops it, so the rewrite is what the visitor sees."""
    client, models = make_client([json.dumps(_payload(retail)), json.dumps(_clean_payload(retail))])
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert insights.source == "ai"
    assert models.calls == 2 and client.calls_used == 2
    assert not fact_check(insights.texts(), retail.facts).unverified
    assert "first draft had 1 number that did not match" in insights.notice
    assert "Every number in the rewrite checks out." in insights.notice
    assert "citation referred to facts that do not exist" in insights.notice  # the earlier notice is kept


def test_a_clean_draft_is_not_sent_back(retail):
    client, models = make_client([json.dumps(_clean_payload(retail))])
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert models.calls == 1 and client.calls_used == 1
    assert "first draft" not in (insights.notice or "")


def test_a_rewrite_that_is_no_better_is_thrown_away(retail):
    worse = _payload(retail)
    worse["caveats"] = ["Revenue may grow 12.5% next year.", "Costs could fall 31.7%."]
    client, models = make_client([json.dumps(_payload(retail)), json.dumps(worse)])
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert models.calls == 2
    assert [c.raw for c in fact_check(insights.texts(), retail.facts).unverified] == ["12.5%"]  # the draft stands
    assert "first draft" not in (insights.notice or "")


def test_a_partly_fixed_rewrite_says_what_is_left(retail):
    draft = _payload(retail)
    draft["caveats"] = ["Revenue may grow 12.5% next year.", "Costs could fall 31.7%."]
    client, _ = make_client([json.dumps(draft), json.dumps(_payload(retail))])
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert "first draft had 2 numbers" in insights.notice
    assert "1 number in the rewrite still could not be matched and is underlined below." in insights.notice


def test_the_draft_stands_when_the_correction_cannot_be_made(retail):
    # The second call fails: keep the AI draft with its number flagged, and do not charge for the failure.
    client, models = make_client([json.dumps(_payload(retail)), FakeError(403)])
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert insights.source == "ai" and models.calls == 2 and client.calls_used == 1
    # No budget left for a second call: it is not attempted.
    client, models = make_client([json.dumps(_payload(retail))], max_calls=1)
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights)
    assert insights.source == "ai" and models.calls == 1


def test_correction_prompt_names_each_failed_number_and_carries_only_facts(retail):
    first = parse_insights(_payload(retail), retail.facts, "test-model")
    unverified = fact_check(first.texts(), retail.facts).unverified
    prompt = build_correction_prompt(retail.facts, _payload(retail), unverified)
    assert '- "12.5%": no fact in the pack has this value' in prompt
    assert "Do not calculate a replacement" in prompt
    assert "Revenue may grow 12.5% next year." in prompt  # its own previous answer
    assert retail.facts.to_json() in prompt
    raw_dates = retail.profile.df["date"].dt.strftime("%Y-%m-%d").unique()[:50]
    assert [d for d in raw_dates if d in prompt and d not in ("2023-01-01", "2024-12-31")] == []


def test_prompt_contains_no_raw_rows(retail):
    prompt = build_prompt(retail.facts)
    raw_dates = retail.profile.df["date"].dt.strftime("%Y-%m-%d").unique()[:50]
    leaked = [d for d in raw_dates if d in prompt and d not in ("2023-01-01", "2024-12-31")]
    assert leaked == []
    assert len(prompt) < 60_000


def test_system_prompt_language_rule():
    from ai.insights_ai import LANGUAGES, system_prompt

    assert "Plain English" in system_prompt()
    spanish = system_prompt("Español")
    assert "Write every text field in Spanish" in spanish and "period as the decimal" in spanish
    assert "{language_rule}" not in spanish
    assert system_prompt("Klingon") == system_prompt()  # unknown languages fall back to English
    assert "English" in LANGUAGES and len(LANGUAGES) >= 6


def test_insights_in_another_language_are_still_fact_checked(retail):
    f = retail.facts.by_id()
    payload = _payload(retail)
    payload["summary"][0]["text"] = f"Los ingresos totales son {f['kpi.metric'].display}."
    payload["findings"] = [{"text": f"La puntuación de salud es {f['health.score'].display}.",
                            "fact_ids": ["health.score"]}] * 3
    seen = {}
    client, models = make_client([json.dumps(payload)])
    original = models.generate_content
    models.generate_content = lambda **kw: seen.update(kw) or original(**kw)
    insights = generate_ai_insights(client, retail.facts, retail.rule_insights, language="Español")
    assert insights.source == "ai" and insights.language == "Español"
    assert "Spanish" in str(seen["config"])
    report = fact_check([s.text for s in insights.summary + insights.findings], retail.facts)
    assert report.total >= 2 and not report.unverified
