"""A profile that is not ready yet is cached like one that is.

`build_profile()` reads and JSON-decodes the whole pro_snapshots corpus, and
caches the result for ten minutes -- but only when the result was a profile.
Below the readiness gates (60 positives, 60 negatives, a 30-point RSI spread)
the answer is None, the cache test `profile is not None` failed, and every
`profile_features()` call re-read the corpus. That is every Reversal Engine
cycle and every outcome check, on the event loop. Admin console diagnostics,
2026-12-10: stalls up to 1.7 s in `pro_profile._rows` / `_extract` <
`build_profile < profile_features < extract_features < _run_cycle` and
`< _try_live_execute < _check_outcomes`, several a few seconds apart.

"Not ready" is an answer, with the same ten-minute lifetime as a profile.
"""
from __future__ import annotations

import pytest

from backend.src.services.reversal_engine import pro_profile


@pytest.fixture
def corpus(monkeypatch):
    reads: list = []

    def _rows(background):
        reads.append(background)
        return [("BUY", '{"M15": {"rsi14": 55, "adx14": 20}}', "{}")]

    monkeypatch.setattr(pro_profile, "_rows", _rows)
    monkeypatch.setattr(pro_profile, "_cache", {"ts": 0.0, "profile": None})
    return reads


def test_a_not_ready_corpus_is_read_once_per_ttl(corpus):
    for _ in range(5):
        assert pro_profile.profile_features("BUY", 50.0, 20.0, 0.0) == pro_profile._NEUTRAL
    assert len(corpus) == 2, f"corpus read {len(corpus) // 2} times, expected once"


def test_it_is_read_again_once_the_ttl_has_passed(corpus, monkeypatch):
    now = {"t": 10_000.0}
    monkeypatch.setattr(pro_profile.time, "time", lambda: now["t"])
    pro_profile.build_profile()
    now["t"] += pro_profile._CACHE_TTL + 1
    pro_profile.build_profile()
    assert len(corpus) == 4


def test_force_still_reads(corpus):
    pro_profile.build_profile()
    pro_profile.build_profile(force=True)
    assert len(corpus) == 4
