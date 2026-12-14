"""Offline checks for the trade.snev.dev pusher and Tom's dollar bookkeeping.

Uses the real paper state from the mini PC on 2026-12-14 and the prices the old dashboard showed then.
Run: python -m pytest tests/test_push.py   (or: python tests/test_push.py)
"""
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from vwapbot import push  # noqa: E402

STATE = HERE / "state-2026-12-14"
PX = {"EURUSD=X": 1.07854, "SPY": 706.12, "DIA": 489.41, "SXR8.DE": 713.76}


def tom_pl(d):  # the website's formula (trade.snev.dev app/Support/PaperStats.php)
    t, fx = d["tom"], d["eurusd"]
    open_ = sum((p["price"] - p["entry"]) * p["qty"] / (fx if p["currency"] == "USD" else 1) for p in t["positions"])
    return t["realized"] + open_ - sum(p["entry_fee_eur"] for p in t["positions"]) - t["financing_ibs"]


def test_snapshot_from_real_state():
    d = push.build(STATE, PX.get)
    assert [p["symbol"] for p in d["tom"]["positions"]] == ["SPY", "DIA"]
    assert round(tom_pl(d), 2) == -10.38
    assert d["eddie"]["qty"] == 4 and d["eddie"]["cash"] == 113.0
    assert [r["day"] for r in d["days"]] == ["2026-12-09", "2026-12-10", "2026-12-11"]
    # the old book (before usd_migrate) says +13.90: the FX phantom on the full dollar value
    assert d["tom"]["book_equity"] == 3013.90


def test_migration_makes_the_book_agree():
    from vwapbot.combo import usd_migrate
    with tempfile.TemporaryDirectory() as tmp:
        st = Path(tmp)
        for f in STATE.iterdir():
            shutil.copy(f, st / f.name)
        bk = json.loads((st / "combo_book.json").read_text())
        rows = json.loads((st / "ibs.json").read_text())
        usd_migrate(bk, {"SPY": 3, "DIA": 4, "QQQ": 0, "IWM": 0, "MDY": 0, "DAX": 0}, rows)
        assert round(bk["usd"], 2) == -4084.64            # 3 x 705.04 + 4 x 492.38
        assert round(bk["cash"], 2) == round(3000 - 1.8425 - 0.5261, 2)  # only fees and financing left in euros
        before = copy.deepcopy(bk)
        usd_migrate(bk, {"SPY": 3, "DIA": 4}, rows)       # runs once only
        assert bk == before
        (st / "combo_book.json").write_text(json.dumps(bk))
        d = push.build(st, PX.get)
        assert round(d["tom"]["book_equity"] - d["tom"]["deposited"], 2) == round(tom_pl(d), 2) == -10.38


def test_signature_format():
    assert push.sign("k" * 32, "1700000000", b"{}") == \
        __import__("hmac").new(b"k" * 32, b"1700000000.{}", "sha256").hexdigest()


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
