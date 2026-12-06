#!/usr/bin/env python3
"""Plain-assert tests, same style as stock-momentum/. `python3 test_lab.py`.

The important ones are the controls: on pure noise the critic must pass
nothing, on a planted edge it must find it, and no strategy family may see
tomorrow. State goes to a temp dir; prices are synthetic so this runs offline.
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="labtest-")
os.environ["LAB_STATE"] = TMP
os.environ["LAB_DATA"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd

from lab import backtest, board, brain, config, critic, db, dsl, forward, regime, research, scout

IDX = pd.bdate_range("2005-01-03", "2026-09-30")


def noise_prices(seed=0, drift=0.0003):
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, 0.012, (len(IDX), len(config.UNIVERSE)))
    return pd.DataFrame(100 * np.exp(np.cumsum(r, axis=0)), index=IDX, columns=config.UNIVERSE)


def planted_prices(seed=1):
    """Every ETF drifts up or down in long regimes (~250 days): a trend
    filter should see it, buy & hold should not."""
    rng = np.random.default_rng(seed)
    cols = []
    for _ in config.UNIVERSE:
        sign = np.repeat(rng.choice([1.0, -1.0], len(IDX) // 250 + 1), 250)[: len(IDX)]
        r = sign * 0.0012 + rng.normal(0, 0.01, len(IDX))
        cols.append(100 * np.exp(np.cumsum(r)))
    return pd.DataFrame(np.array(cols).T, index=IDX, columns=config.UNIVERSE)


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        check.failed += 1


check.failed = 0


def t_validate():
    good = {"family": "sma_cross", "universe": ["spy"], "params": {"fast": 20, "slow": 100}}
    v = dsl.validate(good)
    check("validate normalises", v["universe"] == ["SPY"] and v["rebalance"] == "D")
    for bad, why in [({**good, "family": "magic"}, "family"),
                     ({**good, "params": {"fast": 100, "slow": 20}}, "fast<slow"),
                     ({**good, "params": {"fast": 1, "slow": 100}}, "range"),
                     ({**good, "universe": ["NVDA"]}, "outside universe"),
                     ({"family": "xs_momentum", "universe": ["SPY", "QQQ"],
                       "params": {"lookback": 100, "skip": 0, "top": 1}}, "xs needs 3")]:
        try:
            dsl.validate(bad)
            check(f"validate refuses {why}", False)
        except dsl.SpecError:
            check(f"validate refuses {why}", True)
    check("hash stable", dsl.spec_hash(good) == dsl.spec_hash({**good, "universe": ["SPY"]}))


def t_no_lookahead():
    """Weights at row t computed on data ending at t must equal weights at t
    computed on the full history. Any family that peeks fails this."""
    px = noise_prices(3)
    c = db.connect(Path(TMP) / "la.sqlite")
    specs = scout.random_ideas(c, 250, seed=7)
    missing = set(dsl.FAMILIES) - {s["family"] for s in specs}
    check("lookahead check covers every family", not missing, str(missing))
    month_end = IDX[IDX.to_period("M") == IDX[-400].to_period("M")][-1]
    friday = IDX[(IDX.dayofweek == 4) & (IDX < IDX[-200])][-1]
    bad = []
    for cut in (IDX[-300], month_end, friday, IDX[-301]):
        for s in specs:
            full = dsl.target_weights(s, px).loc[cut]
            part = dsl.target_weights(s, px.loc[:cut]).loc[cut]
            if not np.allclose(full.values, part.values):
                bad.append(f"{dsl.describe(s)} @ {cut.date()}")
    check("no family looks ahead", not bad, "; ".join(bad[:3]))


def t_next_day_execution():
    px = noise_prices(4)
    r = px.pct_change().fillna(0)
    w = np.sign(r[["SPY"]]).clip(lower=0)          # knows today's move at today's close
    m = backtest.run({"family": "sma_trend", "universe": ["SPY"], "params": {"n": 20}},
                     px, weights=w)["metrics"]
    check("same-day signal earns nothing (t+1 fill)", m["sharpe"] < 1.0, f"Sharpe {m['sharpe']:.2f}")
    cheat = backtest.run({"family": "sma_trend", "universe": ["SPY"], "params": {"n": 20}},
                         px, weights=w.shift(-1).fillna(0))["metrics"]
    check("a real peek would show (control)", cheat["sharpe"] > 5, f"Sharpe {cheat['sharpe']:.2f}")


def t_costs():
    px = noise_prices(5)
    s = {"family": "sma_cross", "universe": ["SPY"], "params": {"fast": 5, "slow": 30}}
    a = backtest.run(s, px, cost_bps=0)["metrics"]["cagr"]
    b = backtest.run(s, px, cost_bps=50)["metrics"]["cagr"]
    check("costs cost", b < a, f"{a:.3f} vs {b:.3f}")


def t_dsr():
    d = [critic.deflated_sharpe(1.0, 3000, 0, 3, n, 0.25) for n in (1, 10, 100, 2000)]
    check("DSR falls as trials rise", all(x > y for x, y in zip(d, d[1:])), str([round(x, 3) for x in d]))


def t_noise_control():
    """200 ideas on pure noise: nothing may pass."""
    c = db.connect(Path(TMP) / "noise.sqlite")
    tally = research.cycle(c, noise_prices(6), 200, seed=11, log=lambda *_: None)
    check("noise: nothing passes", tally["passed"] == 0, str(tally))


def t_parallel_matches_serial():
    """Judging in worker processes must give the same verdicts, trial numbers
    and DSRs as judging one at a time."""
    px = noise_prices(9, drift=0.0005)
    out = []
    for nw in (1, 3):
        c = db.connect(Path(TMP) / f"par{nw}.sqlite")
        research.cycle(c, px, 40, seed=5, log=lambda *_: None, n_workers=nw)
        out.append(c.execute("SELECT hash, verdict, killed_by, ROUND(COALESCE(dsr,-1),9), trials_at_test "
                             "FROM strategies ORDER BY hash").fetchall())
    check("parallel = serial", [tuple(r) for r in out[0]] == [tuple(r) for r in out[1]] and len(out[0]) == 40)


def t_screened_not_counted():
    c = db.connect(Path(TMP) / "screen.sqlite")
    px = noise_prices(10)
    # A 300-day crossover on one ETF barely trades: screened, not a trial.
    research.test_one(c, {"family": "sma_cross", "universe": ["SPY"],
                          "params": {"fast": 100, "slow": 300}, "rebalance": "M"}, px, "test")
    r = c.execute("SELECT killed_by FROM strategies").fetchone()
    check("low-trade idea screened out", r["killed_by"] == "min_trades")
    check("screened idea is not a trial", db.trials(c) == 0)


def t_planted_control():
    """A clear trend edge on every ETF: the critic must find it."""
    px = planted_prices()
    c = db.connect(Path(TMP) / "planted.sqlite")
    spec = {"family": "sma_trend", "universe": ["SPY"], "params": {"n": 100}, "rebalance": "D"}
    r = research.test_one(c, dict(spec), px, "test")
    check("planted edge passes", r["verdict"] == "passed", f"{r['verdict']} {r['reasons'][-1:]}")
    f = c.execute("SELECT * FROM forward").fetchone()
    check("survivor is frozen for forward testing", f is not None and f["status"] == "running")


def t_lessons_ban():
    c = db.connect(Path(TMP) / "ban.sqlite")
    px = noise_prices(8)
    for n in range(20, 20 + config.LESSON_BAN):
        research.test_one(c, {"family": "sma_trend", "universe": ["GLD"], "params": {"n": n}}, px, "test")
    check("repeat dead end is banned", ("sma_trend", "GLD") in scout.banned(c))
    ideas = scout.random_ideas(c, 300, seed=1)
    hit = [i for i in ideas if i["family"] == "sma_trend" and i["universe"] == ["GLD"]]
    check("scout skips banned pairs", not hit)
    check("scout skips already tested", all(not db.known(c, dsl.spec_hash(i)) for i in ideas))


def t_forward_and_outputs():
    px = planted_prices(2)
    c = db.connect(Path(TMP) / "fwd.sqlite")
    spec = dsl.validate({"family": "sma_trend", "universe": ["SPY", "QQQ"], "params": {"n": 80}})
    h = dsl.spec_hash(spec)
    c.execute("INSERT INTO strategies(hash,spec,family,ukey,created,verdict,reasons,is_metrics) "
              "VALUES(?,?,?,?,0,'passed','[]','{\"max_dd\":0.2,\"sharpe\":1}')",
              (h, __import__("json").dumps(spec), "sma_trend", "SPY+QQQ"))
    reg = IDX[-200]
    forward.register(c, h, reg, 0.2)
    res = forward.update_all(c, px)
    exp = config.FORWARD_CAPITAL * float((1 + backtest.run(spec, px, reg + pd.Timedelta(days=1))["ret"]).prod())
    check("forward equity = frozen spec after registration", abs(res[0]["equity"] - exp) < 1e-6)
    n = c.execute("SELECT COUNT(*) FROM paper_trades").fetchone()[0]
    check("paper trades logged", n > 0, f"{n}")
    check("paper trades all after registration",
          c.execute("SELECT MIN(date) FROM paper_trades").fetchone()[0] >= reg.strftime("%Y-%m-%d"))
    rg = regime.check(px, extra=pd.DataFrame({"^VIX": [35.0], "^VIX3M": [30.0], "^TNX": [4.0], "^IRX": [4.5]}))
    regime.save(c, rg)
    check("regime scores stress", rg["signals"]["vol"]["score"] == -2 and rg["signals"]["term"]["score"] == -1)
    out = Path(TMP) / "out"
    brain.build(c, out / "brain")
    check("brain written", (out / "brain" / "Index.md").exists() and (out / "brain" / "strategies" / f"{h}.md").exists())
    page = board.build(c, px, out / "board.html")
    check("board written", "Forward tests" in Path(page).read_text())


if __name__ == "__main__":
    for fn in [t_validate, t_no_lookahead, t_next_day_execution, t_costs, t_dsr,
               t_noise_control, t_parallel_matches_serial, t_screened_not_counted, t_planted_control, t_lessons_ban, t_forward_and_outputs]:
        try:
            fn()
        except Exception as e:  # a crash is a failure, not a skip
            import traceback
            traceback.print_exc()
            check(fn.__name__, False, f"{type(e).__name__}: {e}")
    print(f"\n{'FAILED ' + str(check.failed) if check.failed else 'all green'}")
    sys.exit(1 if check.failed else 0)
