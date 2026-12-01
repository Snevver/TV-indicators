"""tracker.py: the benchmark math and the strategy valuation. `python test_tracker.py`.

The valuation must be cash + shares*price -- the STRATEGY's slice -- not the
whole Trading 212 account, or free funds sitting in the account inflate the
money-over-time line.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
import tracker


def test_on_or_before_picks_last_close_not_after():
    closes = {"2026-01-02": 100.0, "2026-01-05": 110.0, "2026-01-06": 111.0}
    assert tracker._on_or_before(closes, "2026-01-05") == 110.0
    # A Saturday: fall back to Friday's close, never Monday's.
    assert tracker._on_or_before(closes, "2026-01-03") == 100.0
    # Before the series starts: no answer.
    assert tracker._on_or_before(closes, "2025-12-31") is None


def test_on_or_before_handles_hourly_keys():
    # The series is now hourly; a deposit date is still a plain date, and must
    # match the LAST bar of that day, not miss the day entirely.
    closes = {"2026-01-02T14": 100.0, "2026-01-02T15": 101.0,
              "2026-01-05T09": 110.0, "2026-01-05T10": 111.0}
    assert tracker._on_or_before(closes, "2026-01-02") == 101.0    # last bar, 2nd
    assert tracker._on_or_before(closes, "2026-01-03") == 101.0    # Saturday
    assert tracker._on_or_before(closes, "2026-01-05") == 111.0
    assert tracker._on_or_before(closes, "2025-12-31") is None


def test_bench_value_is_money_weighted():
    # 100 in at price 100 (1 unit) + 100 in at price 50 (2 units) = 3 units.
    # Now at price 200 -> 600.
    closes = {"2026-01-02": 100.0, "2026-02-02": 50.0, "2026-03-02": 200.0}
    deposits = [("2026-01-02", 100.0), ("2026-02-02", 100.0)]
    assert tracker.bench_value(deposits, closes, 200.0) == 600.0


def test_bench_value_none_without_data():
    assert tracker.bench_value([], {"2026-01-02": 100.0}, 100.0) is None
    assert tracker.bench_value([("2026-01-02", 100.0)], None, None) is None


def test_strategy_total_is_cash_plus_held_shares():
    book = {"cash": 1004.98, "deposited": 2000.0,
            "positions": {"AAA": 2.0, "BBB": 1.0}}
    px = {"AAA": 100.0, "BBB": 24.0}
    # 1004.98 + 200 + 24 = 1228.98  -- NOT the 5000 sitting in the account.
    assert tracker.strategy_total(book, px) == 1228.98


def test_strategy_total_tolerates_a_missing_price():
    book = {"cash": 50.0, "deposited": 50.0, "positions": {"AAA": 3.0}}
    assert tracker.strategy_total(book, {}) == 50.0        # just the cash


def test_strategy_total_none_for_an_unfunded_book():
    assert tracker.strategy_total({"cash": 0.0, "positions": {}}, {}) is None
    assert tracker.strategy_total({}, {}) is None


def test_fresh_latest_totals_is_per_track_and_time_boxed():
    import tempfile
    now = datetime.now(timezone.utc)
    stamp = lambda mins: (now - timedelta(minutes=mins)).isoformat()
    d = tempfile.mkdtemp()
    p = os.path.join(d, "latest.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"tracks": {
            "live": {"total": 2000.65, "as_of": stamp(2)},      # just refreshed
            "demo": {"total": 1102.0, "as_of": stamp(600)},     # hours stale
        }}, fh)
    old = tracker.LATEST
    tracker.LATEST = p
    try:
        # Only the recently-refreshed track is trusted; the stale one is left
        # for tracker's own mark.
        assert tracker.fresh_latest_totals(max_age_s=3600) == {"live": (2000.65, 0.0)}
        # No as_of at all -> not trusted.
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"tracks": {"live": {"total": 2000.65}}}, fh)
        assert tracker.fresh_latest_totals() == {}
        # Missing file -> {}.
        tracker.LATEST = os.path.join(d, "gone.json")
        assert tracker.fresh_latest_totals() == {}
    finally:
        tracker.LATEST = old



def test_fresh_total_keeps_the_books_uninvested_cash():
    """The header reports holdings only; the chart must not read the rest as loss.

    refresh_live() writes the live track with cash forced to 0, because the
    ACCOUNT's free funds are not the strategy's. tracker then used that total
    verbatim, so the strategy's own uninvested cash -- a recorded contribution
    not yet spent -- vanished from the money line and showed up as a loss until
    the next rebalance deployed it. That is the ~100 step the chart drew on
    1 December 2026.
    """
    import tempfile
    d = tempfile.mkdtemp()
    old = tracker.LATEST
    tracker.LATEST = os.path.join(d, "latest.json")
    try:
        now = datetime.now(timezone.utc).isoformat()
        json.dump({"currency": "EUR", "tracks": {
            # live: refresh_live()'s shape -- holdings only, cash blanked.
            "live": {"total": 2106.75, "cash": 0.0, "as_of": now},
            # demo: the full --json shape -- invested + cash already included.
            "demo": {"total": 1243.62, "cash": 40.0, "as_of": now},
        }}, open(tracker.LATEST, "w"))

        fresh = tracker.fresh_latest_totals()
        assert fresh["live"] == (2106.75, 0.0)
        assert fresh["demo"] == (1243.62, 40.0)

        # The caller's arithmetic, as main() does it.
        def combine(name, book_cash):
            head_total, head_cash = fresh[name]
            return round(head_total + max(0.0, book_cash - head_cash), 2)

        # live: 100 of contribution sitting uninvested is added back.
        assert combine("live", 100.0) == 2206.75
        # demo: the stored figure already carries it -- never counted twice.
        assert combine("demo", 40.0) == 1243.62
        # a book with less cash than the header claims is left alone, not cut.
        assert combine("demo", 5.0) == 1243.62
    finally:
        tracker.LATEST = old


def test_strategy_total_is_cash_plus_shares():
    # The invariant this file exists to protect, stated directly.
    bk = {"positions": {"AAPL": 2.0}, "cash": 100.0, "deposited": 500.0}
    assert tracker.strategy_total(bk, {"AAPL": 150.0}) == 400.0
    # With the broker's own holdings figure, cash is still added.
    assert tracker.strategy_total(bk, {}, held_value=300.0) == 400.0
    # Never funded -> no row at all, rather than a misleading zero.
    assert tracker.strategy_total({"positions": {}, "cash": 0.0,
                                   "deposited": 0.0}, {}) is None


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {name}: {e}")
    print("all passed" if not fails else f"{fails} failed")
    sys.exit(1 if fails else 0)
