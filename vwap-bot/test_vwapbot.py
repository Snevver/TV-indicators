"""Offline tests on synthetic bars. Run: python -m pytest -q test_vwapbot.py  (or python test_vwapbot.py)"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.request
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vwapbot import backtest, indicators, search  # noqa: E402
from vwapbot.rules import Config, ExitManager, default_bots  # noqa: E402
from vwapbot.store import Store  # noqa: E402


def bars(days=10, minutes=1, drift=0.0, vol=0.0006, seed=0, start=600.0):
    rng = np.random.default_rng(seed)
    out, px = [], start
    for d in pd.bdate_range("2026-03-02", periods=days):
        for t in pd.date_range(d + pd.Timedelta(hours=9, minutes=30), d + pd.Timedelta(hours=15, minutes=59),
                               freq=f"{minutes}min", tz="America/New_York"):
            r = drift + vol * rng.standard_normal()
            o = px
            c = px * (1 + r)
            h, l = max(o, c) * (1 + abs(vol * rng.standard_normal()) / 3), min(o, c) * (1 - abs(vol * rng.standard_normal()) / 3)
            out.append((t, o, h, l, c, 1000 + rng.integers(0, 500)))
            px = c
    df = pd.DataFrame(out, columns=["t", "open", "high", "low", "close", "volume"]).set_index("t")
    df.index = pd.DatetimeIndex(df.index)
    return df


def test_vwap_and_opening_range():
    x = indicators.add_indicators(bars(2, 1), or_minutes=15)
    first = x.iloc[0]
    assert abs(first.vwap - (first.high + first.low + first.close) / 3) < 1e-9
    day1 = x[x.day == x.day.iloc[0]]
    assert day1.or_high.iloc[:14].isna().all()          # not known during the range
    assert day1.or_high.iloc[14] == day1.high.iloc[:15].max()  # known when its last bar closes
    # VWAP resets each day
    d2 = x[x.day == x.day.iloc[-1]].iloc[0]
    assert abs(d2.vwap - (d2.high + d2.low + d2.close) / 3) < 1e-9


def test_entries_fill_next_bar_and_close_same_day():
    x = indicators.add_indicators(bars(8, 1, seed=3))
    for cfg in default_bots():
        for t in backtest.run(x, cfg):
            assert t.entry_time[:10] == t.exit_time[:10] == t.day
            assert t.exit_time > t.entry_time
            assert pd.Timestamp(t.exit_time).hour * 60 + pd.Timestamp(t.exit_time).minute <= 16 * 60


def test_original_signals_once_per_day_per_direction():
    x = indicators.add_indicators(bars(10, 1, seed=5))
    cfg = Config(name="OG", trend_filter=False, chop_filter=False, rsi_guard=False, loss_brake=False,
                 daily_loss_limit=False, max_hold_min=3)
    tr = backtest.run(x, cfg)
    keys = [(t.day, t.reason, t.side) for t in tr]
    assert len(tr) > 10
    assert len(keys) == len(set(keys))


def test_stop_assumed_before_target_in_same_bar():
    cfg = Config(stop_pct=0.1, target_pct=0.1)
    em = ExitManager(cfg, 1.0)
    stop, why = em.stop_level()
    assert abs(stop - 0.9) < 1e-12 and why == "Stop loss"
    # trailing only arms past trail_arm and never lowers the stop
    em.update_peak(1.5)
    s2, why2 = em.stop_level()
    assert why2 == "Trailing stop" and abs(s2 - 1.5 * (1 - cfg.trail_pct)) < 1e-12


def test_daily_loss_limit_halts_the_day():
    x = indicators.add_indicators(bars(10, 1, seed=11, vol=0.002))
    base = Config(name="b", trend_filter=False, chop_filter=False, rsi_guard=False, loss_brake=False,
                  stop_pct=0.5, quick_target=False, trailing_stop=False, profit_lock=False, max_hold_min=5)
    tight = replace(base, daily_loss_limit=True, daily_loss_usd=1.0)
    loose = replace(base, daily_loss_limit=False)
    for day in sorted(set(x.day)):
        t_day = [t for t in backtest.run(x, tight) if t.day == str(day)]
        losses_before_last = [t for t in t_day[:-1] if sum(u.pnl for u in t_day[:t_day.index(t) + 1]) <= -1.0]
        assert not losses_before_last  # nothing traded after the limit was hit
    assert len(backtest.run(x, loose)) >= len(backtest.run(x, tight))


def test_trend_bot_finds_direction_in_a_trending_market():
    up = indicators.add_indicators(bars(10, 1, drift=0.0002, vol=0.0004, seed=2))
    tr = backtest.run(up, Config(name="T", style="trend", loss_brake=False, daily_loss_limit=False))
    assert tr and all(t.side == "CALL" for t in tr[:5])


def test_costs_cost_money():
    x = indicators.add_indicators(bars(10, 1, seed=8))
    c = Config(name="c", trend_filter=False, chop_filter=False)
    a = sum(t.pnl for t in backtest.run(x, replace(c, half_spread=0.0, fee_per_contract=0.0)))
    b = sum(t.pnl for t in backtest.run(x, c))
    assert b < a


def test_deflated_sharpe_falls_with_more_trials():
    rng = np.random.default_rng(0)
    d = rng.normal(50, 300, 250)
    one = backtest.deflated_sharpe(d, 1, 0.01)
    many = backtest.deflated_sharpe(d, 5000, 0.01)
    assert one > many


def test_search_counts_every_trial_and_reports_holdout():
    x = indicators.add_indicators(bars(20, 5, seed=4))
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "s.json"
        old = search.MIN_TRADES
        search.MIN_TRADES = 5
        try:
            r1 = search.run_search(x, 12, out, seed=1, workers=1)
            r2 = search.run_search(x, 8, out, seed=2, workers=1)
        finally:
            search.MIN_TRADES = old
        assert r1["trials_total"] == 12 and r2["trials_total"] == 20
        js = json.loads(out.read_text())
        assert len({t["id"] for t in js["trials"]}) == 20
        assert all("holdout" in f and "checks" in f for f in r2["finalists"])


def test_store_and_web_api():
    from vwapbot.web import make_handler
    from http.server import ThreadingHTTPServer
    with tempfile.TemporaryDirectory() as td:
        books = {"paper": Path(td) / "paper.db", "backtest": Path(td) / "bt.db"}
        st = Store(books["backtest"])
        x = indicators.add_indicators(bars(3, 1, seed=1))
        st.put_bars(x)
        for t in backtest.trades_to_dicts(backtest.run(x, Config(name="QQQ OG", trend_filter=False))):
            st.add_trade(t)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(books))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        js = json.load(urllib.request.urlopen(base + "/api/summary?book=backtest"))
        assert [b["name"] for b in js["bots"]] == ["QQQ", "QQQ OG", "QQQ TREND"]
        assert js["trades"] and js["days"]
        assert json.load(urllib.request.urlopen(base + f"/api/bars?book=backtest&day={js['days'][0]}"))
        req = urllib.request.Request(base + "/api/bot?book=paper", method="POST",
                                     data=json.dumps({"name": "QQQ", "stop_pct": 0.33, "enabled": False}).encode())
        assert json.load(urllib.request.urlopen(req))["ok"]
        c = next(b for b in Store(books["paper"]).bots() if b.name == "QQQ")
        assert c.stop_pct == 0.33 and c.enabled is False and c.trend_filter is True
        assert b"ORBITAL DESK" in urllib.request.urlopen(base + "/").read()
        assert b"VWAP BOTS" in urllib.request.urlopen(base + "/classic").read()
        assert b"Three.js Authors" in urllib.request.urlopen(base + "/vendor/three.module.min.js").read(400)
        assert urllib.request.urlopen(base + "/fonts/archivo-latin-800-normal.woff2").headers["Content-Type"] == "font/woff2"
        assert b"OrbitControls" in urllib.request.urlopen(base + "/vendor/addons/controls/OrbitControls.js").read()
        for bad in ("/vendor/../vwapbot/web.py", "/vendor/%2e%2e/run.py", "/fonts/../hq.html"):
            try:
                urllib.request.urlopen(base + bad)
                raise AssertionError("served a file outside vendor/")
            except urllib.error.HTTPError as e:
                assert e.code == 404
        srv.shutdown()


def test_discord_trade_message():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from vwapbot import discord
    got = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    x = indicators.add_indicators(bars(3, 1, seed=1))
    t = backtest.trades_to_dicts(backtest.run(x, Config(name="QQQ OG", trend_filter=False)))[0]
    assert discord.post_trade(t, -120.0, url=f"http://127.0.0.1:{srv.server_port}/hook")
    e = got[0]["embeds"][0]
    assert "QQQ OG" in e["title"] and t["side"] in e["title"]
    body = json.dumps(e)
    for k in ("VWAP", "EMA 9/21/50", "RSI 14", "Exit reason", "Bot today"):
        assert k in body
    srv.shutdown()
    # no URL configured: nothing sent, no error
    import os
    os.environ.pop("VWAPBOT_DISCORD_WEBHOOK", None)
    assert discord.post_trade(t) is False


def test_validate_report_runs():
    from vwapbot import validate
    x = indicators.add_indicators(bars(25, 5, seed=6))
    cfg = Config(name="v", trend_filter=False, chop_filter=False)
    mc = validate.monte_carlo(backtest.run(x, cfg), n=200)
    assert "error" in mc or mc["worst_5pct_dd"] <= mc["median_dd"] <= 0
    md = validate.report(x, cfg, wf_trials=5, shuffles=5)
    assert "Monte Carlo" in md and "Walk-forward" in md and "Sensitivity" in md
    assert "t-stat" in md and "Label shuffle" in md and "Break it" in md


def test_edge_checks():
    import pandas as pd
    from vwapbot import edge
    rng = __import__("numpy").random.default_rng(0)
    days = pd.bdate_range("2020-01-01", periods=400)
    tr = pd.DataFrame({"entry": days + pd.Timedelta(hours=10), "pnl": rng.normal(1, 5, 400)})
    r = edge.checks(tr, shuffled_t=[0.0, 1.0, 5.0])
    assert abs(r["t"] - edge.tstat(tr.pnl)) < 0.01 and r["shuffle"]["beats"] in (0.667, 1.0)
    assert len(r["halves"]) == 2 and sum(h["trades"] for h in r["halves"]) == 400
    assert r["ex_top10"]["net"] < r["net"] and r["rolling"]["window"] == 50
    assert edge.tstat([1, 1, 1]) == 0.0 and edge.verdict(3.5) == "something"


def test_ibs_backtest():
    import pandas as pd
    from vwapbot import ibs
    d = pd.DataFrame({"time": pd.bdate_range("2024-01-01", periods=4), "ticker": "SPY",
                      "high": [11, 11, 11, 11], "low": [10, 10, 10, 10], "close": [10.05, 10.5, 10.9, 10.0]})
    tr = ibs.backtest(d, cost_bps=0)
    assert len(tr) == 1 and tr.days[0] == 2 and abs(tr.pnl[0] - 100 * (10.9 / 10.05 - 1)) < 1e-9


def test_paper_module_only_knows_the_paper_endpoint():
    src = (Path(__file__).resolve().parent / "vwapbot" / "paper.py").read_text()
    assert 'PAPER_URL = "https://paper-api.alpaca.markets"' in src
    assert "https://api.alpaca.markets" not in src


def test_ibs_rule():
    from vwapbot.ibs import decide, ibs, targets
    assert ibs(110, 100, 100.5) == 0.05 and ibs(100, 100, 100) == 0.5
    assert decide(0.05, False) and decide(0.05, True)          # buy / keep
    assert not decide(0.85, True) and not decide(0.85, False)  # sell / stay out
    assert decide(0.5, True) and not decide(0.5, False) and not decide(0.1, False)
    px = {"SPY": 100, "QQQ": 100, "IWM": 100, "DIA": 100, "MDY": 100, "SGOV": 100}
    t = targets(["SPY"], 30000, px)       # one held: a third, the rest in T-bills
    assert t["SPY"] == 99 and t["QQQ"] == 0 and t["SGOV"] == 196
    t = targets(["SPY", "QQQ", "IWM", "DIA"], 40000, px)  # four held: a quarter each
    assert t["SPY"] == t["DIA"] == 99 and t["SGOV"] == 3  # only the rounding left over
    src = (Path(__file__).resolve().parent / "vwapbot" / "ibs.py").read_text()
    assert 'Alpaca("IBS_")' in src  # its own paper account, never the VWAP bot's


def test_smc_double_bos_long():
    import importlib.util
    import numpy as np
    import pandas as pd
    spec = importlib.util.spec_from_file_location("smc", Path(__file__).resolve().parent / "research" / "smc_bos.py")
    smc = importlib.util.module_from_spec(spec); __import__("sys").modules["smc"] = smc; spec.loader.exec_module(smc)
    # swing high 101, swing low 99, BOS1 close 102, leg high 103, pull back to 100.5, BOS2 close 104, then up to target
    path = [100, 100.5, 101, 100.5, 100, 99.5, 99, 99.5, 100, 100.5, 102, 103, 102.5, 101.5, 100.5, 101, 102, 104,
            104.5, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115]
    t = pd.date_range("2024-01-02 15:00", periods=len(path), freq="5min", tz="UTC")
    c = np.array(path, float)
    df = pd.DataFrame({"open": np.r_[c[0], c[:-1]], "high": c + 0.1, "low": c - 0.1, "close": c}, index=t)
    df["high"] = df[["open", "close"]].max(axis=1) + 0.1
    df["low"] = df[["open", "close"]].min(axis=1) - 0.1
    tr = smc.backtest(df, smc.P(swing=2, bias="none", session_flat=False, min_risk_bps=0), cost_bps=0)
    assert len(tr) == 1 and tr.side[0] == "long" and tr.why[0] == "target"
    assert abs(tr.pnl[0] - 2.5) < 1e-9


if __name__ == "__main__":
    fns = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for f in fns:
        f()
        print("ok", f.__name__)
    print(f"{len(fns)} passed")
