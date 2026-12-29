"""The optional AssetFeed block in the AI Analysis prompt.

Every reply here is invented and served by httpx.MockTransport: nothing leaves
the machine and no real key is used. The mocked week ends the day before
yesterday, which is how late the newest day can arrive.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.src.services.ai import assetfeed, claude_ai

_KEY = "test-key-not-real"
_LAST = datetime.now(timezone.utc).date() - timedelta(days=2)
_DATES = [_LAST - timedelta(days=n) for n in range(6, -1, -1)]
_MENTIONS = [910, 940, 905, 930, 310, 280, 920]
_INDEX = [55, 57, None, 52, 61, 49, None]

_REPLY = (
    '{"sentiment":"neutral","sentiment_confidence":0.5,"today_bias":"x",'
    '"price_low":1.0,"price_high":2.0,"strategy_recommendation":"scale_out"}'
)


def _body(values, dates=None):
    series = [{"date": d.isoformat(), "value": v}
              for d, v in zip(dates or _DATES, values)]
    return {"success": True, "data": {"series": series}, "meta": None}


def _serve(monkeypatch, replies):
    """Answer each `kind` from `replies`; return the requests that were made."""
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        reply = replies[request.url.params["kind"]]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, json={"success": False})
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(
        assetfeed, "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return seen


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("ASSETFEED_API_KEY", _KEY)


def _lines():
    return asyncio.run(assetfeed.gold_lines())


def _analyse(monkeypatch, debug=False, reply=_REPLY):
    """The prompt the model was given and the answer the user is shown."""
    seen: list[str] = []

    async def complete(cfg, system, prompt, max_tokens, timeout=30):
        seen.append(prompt)
        return reply

    async def no_news():
        return []

    monkeypatch.setattr(claude_ai.ai_provider, "complete", complete)
    monkeypatch.setattr(claude_ai.ai_provider, "is_configured", lambda cfg: True)
    monkeypatch.setattr(claude_ai, "_fetch_gold_news", no_news)
    monkeypatch.setattr(claude_ai, "_is_debug", lambda: debug)
    result = asyncio.run(claude_ai.request_market_analysis(
        tick=None, candles=[], recent_signals=[], performance={},
        cfg={}, strategies=[],
    ))
    assert "error" not in result
    return seen[0], result


def _prompt(monkeypatch, debug=False):
    return _analyse(monkeypatch, debug)[0]


@pytest.mark.parametrize("value", [None, "", "   "])
def test_without_a_key_nothing_is_requested_or_added(monkeypatch, value):
    seen = _serve(monkeypatch, {})
    if value is None:
        monkeypatch.delenv("ASSETFEED_API_KEY")
    else:
        monkeypatch.setenv("ASSETFEED_API_KEY", value)

    assert _lines() == []
    assert seen == []


def test_it_asks_for_seven_days_of_gold_mentions_and_index(monkeypatch):
    seen = _serve(monkeypatch, {"mentions": _body(_MENTIONS),
                                "index": _body(_INDEX)})

    _lines()

    assert sorted(r.url.params["kind"] for r in seen) == ["index", "mentions"]
    for r in seen:
        assert r.url.host == "api.assetfeed.com"
        assert r.url.path == "/api/v2/get_chart_data"
        assert r.url.params["class"] == "commodity"
        assert r.url.params["identifier"] == "gold"
        assert r.url.params["days"] == "7"
        assert r.headers["Authorization"] == f"Bearer {_KEY}"


def test_each_day_that_arrived_is_listed_with_its_date_and_weekday(monkeypatch):
    _serve(monkeypatch, {"mentions": _body(_MENTIONS), "index": _body(_INDEX)})

    text = "\n".join(_lines())

    for day, mentions in zip(_DATES, _MENTIONS):
        assert f"{day:%a} {day.isoformat()}: {mentions} mentions" in text
    assert f"{_DATES[0].isoformat()}: 910 mentions, sentiment 55" in text
    # Nothing is invented for the days that have not arrived yet.
    assert (_LAST + timedelta(days=1)).isoformat() not in text
    assert "not a trading signal" in text


def test_a_null_day_is_not_shown_as_zero(monkeypatch):
    _serve(monkeypatch, {"mentions": _body(_MENTIONS), "index": _body(_INDEX)})

    rows = {line.split(":")[0].split()[-1]: line for line in _lines()
            if line.startswith("  ")}

    for day, value in zip(_DATES, _INDEX):
        row = rows[day.isoformat()]
        if value is None:
            assert row.endswith("sentiment: too few posts to tell")
        else:
            assert row.endswith(f"sentiment {value}")


@pytest.mark.parametrize("broken", [401, 422, 429, 500,
                                    httpx.ConnectTimeout("slow"),
                                    {"success": True, "data": None},
                                    {"success": True, "data": {}}])
def test_one_series_failing_still_leaves_the_other(monkeypatch, broken):
    _serve(monkeypatch, {"mentions": _body(_MENTIONS), "index": broken})

    text = "\n".join(_lines())

    assert "910 mentions" in text
    assert "sentiment 0" not in text


def test_nothing_is_added_when_both_fail_and_the_key_is_not_logged(
        monkeypatch, caplog):
    _serve(monkeypatch, {"mentions": 401, "index": 401})

    with caplog.at_level(logging.WARNING):
        assert _lines() == []

    assert "401" in caplog.text
    assert _KEY not in caplog.text


@pytest.mark.parametrize("status,code,message", [
    (401, "invalid_api_key", "the key was not accepted, check ASSETFEED_API_KEY"),
    (403, "tier_restricted", "does not include 30 days of history"),
    (429, "credits_exhausted", "no requests left for now"),
    (402, "payment_required", "no requests left for now"),
    (403, "account_blocked", "the key was refused"),
])
def test_a_refused_request_is_explained_in_the_log(
        monkeypatch, caplog, status, code, message):
    monkeypatch.setenv("ASSETFEED_DAYS", "30")
    body = {"success": False, "error": {"code": code}}
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, json=body)

    monkeypatch.setattr(
        assetfeed, "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with caplog.at_level(logging.WARNING):
        assert _lines() == []

    assert seen[0].url.params["days"] == "30"
    assert message in caplog.text
    assert _KEY not in caplog.text


def test_an_unknown_day_count_falls_back_to_seven(monkeypatch, caplog):
    monkeypatch.setenv("ASSETFEED_DAYS", "10")
    seen = _serve(monkeypatch, {"mentions": _body(_MENTIONS),
                                "index": _body(_INDEX)})

    with caplog.at_level(logging.WARNING):
        _lines()

    assert {r.url.params["days"] for r in seen} == {"7"}
    assert "ASSETFEED_DAYS=10" in caplog.text


def test_a_week_with_no_readings_adds_nothing(monkeypatch):
    _serve(monkeypatch, {"mentions": _body([None] * 7),
                         "index": _body([None] * 7)})

    assert _lines() == []


def test_the_lines_reach_the_market_analysis_prompt(monkeypatch):
    _serve(monkeypatch, {"mentions": _body(_MENTIONS), "index": _body(_INDEX)})

    prompt = _prompt(monkeypatch)

    assert f"{_LAST.isoformat()}: 920 mentions" in prompt
    assert prompt.index("920 mentions") < prompt.index("Task: Provide")


def test_a_failing_api_does_not_fail_the_analysis(monkeypatch):
    _serve(monkeypatch, {"mentions": 500, "index": 500})

    assert "AssetFeed" not in _prompt(monkeypatch)


def test_debug_mode_stays_off_the_network(monkeypatch):
    seen = _serve(monkeypatch, {})

    assert "AssetFeed" not in _prompt(monkeypatch, debug=True)
    assert seen == []


_SOURCE = (
    "Gold mention and sentiment data: AssetFeed (https://assetfeed.com/"
    "market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations"
    "&utm_content=forex-gold)"
)


@pytest.mark.parametrize("own", [None, "Not financial advice."])
def test_the_answer_names_assetfeed_when_its_data_was_used(monkeypatch, own):
    _serve(monkeypatch, {"mentions": _body(_MENTIONS), "index": _body(_INDEX)})
    reply = _REPLY if own is None else f'{_REPLY[:-1]},"disclaimer":"{own}"}}'

    _, result = _analyse(monkeypatch, reply=reply)

    # The panel prints `disclaimer` under the answer; the model's words stay.
    assert result["disclaimer"] == (_SOURCE if own is None else f"{own} {_SOURCE}")


@pytest.mark.parametrize("why", ["no key", "debug", "api down"])
def test_no_source_line_when_no_data_was_added(monkeypatch, why):
    _serve(monkeypatch, {"mentions": 500, "index": 500})
    if why == "no key":
        monkeypatch.delenv("ASSETFEED_API_KEY")

    _, result = _analyse(monkeypatch, debug=why == "debug")

    assert "AssetFeed" not in str(result)
