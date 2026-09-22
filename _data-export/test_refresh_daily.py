"""_merge's one job: append new bars without duplicating an overlapping day.
`python test_refresh_daily.py`."""
import sys
import pandas as pd
import refresh_daily as rd


def test_merge_drops_the_overlap_and_keeps_the_new_value():
    old = pd.DataFrame({"time": pd.to_datetime(["2026-08-25", "2026-08-26"]),
                         "ticker": ["AAPL", "AAPL"], "close": [1.0, 2.0]})
    # 08-26 refetched (the overlap window) plus one genuinely new day.
    new = pd.DataFrame({"time": pd.to_datetime(["2026-08-26", "2026-08-27"]),
                         "ticker": ["AAPL", "AAPL"], "close": [2.5, 3.0]})
    m = rd._merge(old, new)
    assert len(m) == 3, len(m)
    row = m[m["time"] == "2026-08-26"].iloc[0]
    assert row["close"] == 2.5, "the refetched value should win, not the stale one"


def test_merge_is_a_noop_on_an_empty_new_frame():
    old = pd.DataFrame({"time": pd.to_datetime(["2026-08-25"]),
                         "ticker": ["AAPL"], "close": [1.0]})
    empty = old.iloc[0:0]
    m = rd._merge(old, empty)
    assert len(m) == 1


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
