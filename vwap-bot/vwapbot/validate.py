"""Three robustness tests for one chosen configuration (from a 'rational_edge' reel):

1. Monte Carlo trade order: reshuffle the backtest's trades 1,000 times. Was the
   backtest's max drawdown lucky? Report its percentile and the worst-5% drawdown
   you should be ready for.
2. Walk-forward: cut the history into consecutive windows. In each, pick the best
   of N random combinations on the in-sample part, then trade it on the next,
   unseen slice. Stitch the unseen slices together. This tests the *process* of
   picking a winner, not one lucky pick. Also shows the chosen config per window.
3. Sensitivity: nudge each numeric setting one step down and up. A plateau (the
   neighbours also make money) is believable; a spike (only the exact value works)
   is curve-fitting.
"""
from __future__ import annotations

import random
from dataclasses import replace

import numpy as np
import pandas as pd

from . import backtest, edge, search
from .rules import Config

NUDGE = {
    "stop_pct": 0.05, "target_pct": 0.10, "trail_pct": 0.05, "trail_arm_pct": 0.05,
    "lock_arm_pct": 0.05, "max_hold_min": 15, "chop_max_crosses": 1,
    "vol_mult": 0.3, "atr_min_bps": 2.0,
}


def _pf(tr) -> float:
    w = sum(t.pnl for t in tr if t.pnl > 0)
    l = -sum(t.pnl for t in tr if t.pnl < 0)
    return round(w / l, 3) if l > 0 else float("inf") if w > 0 else 0.0


def _maxdd(pnls) -> float:
    eq = np.concatenate([[0.0], np.cumsum(pnls)])
    return float((eq - np.maximum.accumulate(eq)).min())


def monte_carlo(trades, n: int = 1000, seed: int = 0) -> dict:
    p = np.array([t.pnl for t in trades])
    if len(p) < 5:
        return {"error": "too few trades"}
    real = _maxdd(p)
    rng = np.random.default_rng(seed)
    dds = np.array([_maxdd(rng.permutation(p)) for _ in range(n)])
    return {
        "trades": len(p), "backtest_max_dd": round(real, 2),
        "median_dd": round(float(np.median(dds)), 2),
        "worst_5pct_dd": round(float(np.percentile(dds, 5)), 2),
        "luckier_than": round(float(np.mean(dds < real)), 3),  # share of orders with a worse DD
    }


def walk_forward(df: pd.DataFrame, base: Config, windows: int = 5, trials: int = 100,
                 is_frac: float = 0.7, seed: int = 0, min_trades: int = 20) -> dict:
    days = sorted(set(df.day))
    # windows of (in-sample, out-of-sample) that roll forward; OOS slices don't overlap
    oos_len = max(5, int(len(days) * (1 - is_frac) / windows))
    is_len = max(10, int(len(days) * is_frac / 1))  # anchored on a fixed-length IS
    is_len = min(is_len, len(days) - windows * oos_len)
    rng = random.Random(seed)
    cands = [search.draw(rng, base) for _ in range(trials)] + [base]
    out, rows = [], []
    for w in range(windows):
        o0 = is_len + w * oos_len
        if o0 >= len(days):
            break
        isd, ood = days[o0 - is_len:o0], days[o0:o0 + oos_len]
        ins, oos = df[df.day.isin(isd)], df[df.day.isin(ood)]
        best, best_s = None, -1e18
        for c in cands:
            tr = backtest.run(ins, c)
            if len(tr) < min_trades:
                continue
            s = backtest.summary(tr, isd)["daily_sharpe"]
            if s > best_s:
                best, best_s = c, s
        if best is None:
            continue
        ins_net = sum(t.pnl for t in backtest.run(ins, best))
        tr = backtest.run(oos, best)
        fixed = backtest.run(oos, base)
        out += [t.pnl for t in tr]
        rows.append({"window": w + 1, "oos": f"{ood[0]}..{ood[-1]}", "picked_is_net": round(ins_net, 0),
                     "picked_oos_net": round(sum(t.pnl for t in tr), 0), "picked_oos_trades": len(tr),
                     "yours_oos_net": round(sum(t.pnl for t in fixed), 0), "yours_oos_trades": len(fixed)})
    return {"windows": rows, "stitched_oos_net": round(float(np.sum(out)), 0),
            "yours_stitched_net": round(float(sum(r["yours_oos_net"] for r in rows)), 0),
            "candidates_per_window": len(cands)}


def sensitivity(df: pd.DataFrame, cfg: Config) -> dict:
    base_tr = backtest.run(df, cfg)
    base_pf = _pf(base_tr)
    rows = []
    for k, step in NUDGE.items():
        v = getattr(cfg, k)
        for sgn in (-1, 1):
            nv = type(v)(round(v + sgn * step, 4))
            if nv <= 0:
                continue
            tr = backtest.run(df, replace(cfg, **{k: nv}))
            if [t.pnl for t in tr] == [t.pnl for t in base_tr]:
                continue  # setting not in use by this config: says nothing about robustness
            rows.append({"setting": k, "from": v, "to": nv, "pf": _pf(tr),
                         "net": round(sum(t.pnl for t in tr), 0), "trades": len(tr)})
    pfs = [r["pf"] for r in rows if np.isfinite(r["pf"])]
    share = float(np.mean([p > 1 for p in pfs])) if pfs else 0.0
    return {"base_pf": base_pf, "base_net": round(sum(t.pnl for t in base_tr), 0),
            "neighbours": rows, "neighbours_profitable": round(share, 3),
            "median_neighbour_pf": round(float(np.median(pfs)), 3) if pfs else None,
            "verdict": "plateau" if share >= 0.8 and base_pf > 1 else ("spike" if base_pf > 1 else "loses")}


def report(df: pd.DataFrame, cfg: Config, wf_trials: int = 100, shuffles: int = 200) -> str:
    days = sorted(set(df.day))
    tr = backtest.run(df, cfg)
    ec = edge.checks(edge.trades_frame(tr, df),
                     edge.shuffled_tstats(df, cfg, len(tr), shuffles) if shuffles and tr else None)
    mc = monte_carlo(tr)
    wf = walk_forward(df, cfg, trials=wf_trials)
    se = sensitivity(df, cfg)
    L = [f"# Robustness: {cfg.name}", "", f"History {days[0]} .. {days[-1]}, {len(tr)} trades, "
         f"net ${sum(t.pnl for t in tr):,.0f}, profit factor {_pf(tr)}.", "",
         "## 1. Monte Carlo (trade order reshuffled 1,000x)"]
    if "error" in mc:
        L.append(mc["error"])
    else:
        L += [f"- Backtest max drawdown ${mc['backtest_max_dd']:,.0f}; median over reshuffles ${mc['median_dd']:,.0f}.",
              f"- Worst 5% of orders: **${mc['worst_5pct_dd']:,.0f}**. Size so you can sit through that.",
              f"- The backtest's own order was luckier than {mc['luckier_than']:.0%} of reshuffles."]
    L += ["", f"## 2. Walk-forward ({wf['candidates_per_window']} candidates re-picked per window)", "",
          "| window | unseen days | picked: in-sample $ | picked: unseen $ | trades | your config: unseen $ | trades |",
          "|---|---|---:|---:|---:|---:|---:|"]
    for r in wf["windows"]:
        L.append(f"| {r['window']} | {r['oos']} | {r['picked_is_net']:,.0f} | {r['picked_oos_net']:,.0f} | "
                 f"{r['picked_oos_trades']} | {r['yours_oos_net']:,.0f} | {r['yours_oos_trades']} |")
    L += [f"", f"Stitched unseen: re-picking process **${wf['stitched_oos_net']:,.0f}**, "
          f"your fixed config **${wf['yours_stitched_net']:,.0f}**. (Your config was chosen with the whole "
          "history in view, so its column is optimistic; the re-picking column is the honest one.)", "",
          "## 3. Sensitivity (each setting nudged one step)", "",
          f"Base profit factor {se['base_pf']}. Neighbours profitable: **{se['neighbours_profitable']:.0%}**, "
          f"median neighbour PF {se['median_neighbour_pf']}. Verdict: **{se['verdict']}**.", "",
          "| setting | from | to | PF | net $ | trades |", "|---|---:|---:|---:|---:|---:|"]
    for r in se["neighbours"]:
        L.append(f"| {r['setting']} | {r['from']} | {r['to']} | {r['pf']} | {r['net']:,.0f} | {r['trades']} |")
    if tr:
        L += ["", edge.markdown(ec, "$", start=4)]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- IBS (daily, per-ETF trades)

IBS_GRID = [(lo, hi) for lo in (0.05, 0.10, 0.15, 0.20) for hi in (0.70, 0.75, 0.80, 0.85, 0.90)]


def _ibs_t(daily, lo, hi, cost_bps, start=None, end=None):
    from . import ibs
    d = daily
    if start is not None:
        d = d[(d.time >= start) & (d.time < end)]
    tr = ibs.backtest(d, lo=lo, hi=hi, cost_bps=cost_bps)
    return tr, edge.tstat(tr.pnl) if len(tr) else 0.0


def ibs_report(daily: pd.DataFrame, shuffles: int = 2000, cost_bps: float = 5.0, windows: int = 5) -> str:
    """All checks for the IBS bot on daily bars. Returns markdown."""
    from . import ibs
    daily = daily.assign(time=pd.to_datetime(daily.time))
    tr = ibs.backtest(daily, cost_bps=cost_bps)
    if tr.empty:
        return "# Robustness: IBS\n\nNo trades (are SPY/QQQ/IWM/DIA/MDY in the file?).\n"
    L = [f"# Robustness: IBS (lo {ibs.LO}, hi {ibs.HI}) on {', '.join(sorted(tr.ticker.unique()))}", "",
         f"Daily bars {daily.time.min().date()} .. {daily.time.max().date()}. {len(tr)} trades, "
         f"P&L in % per trade after {cost_bps:g} bps each side. Sizing and T-bills left out: "
         "this judges the per-trade edge, not the account curve.", ""]
    class _T:  # monte_carlo wants .pnl
        def __init__(self, p): self.pnl = p
    mc = monte_carlo([_T(p) for p in tr.sort_values("exit").pnl])
    L += ["## 1. Monte Carlo (trade order reshuffled 1,000x, sum of % per trade)",
          f"- Backtest max drawdown {mc['backtest_max_dd']:.1f}%-points; median over reshuffles {mc['median_dd']:.1f}.",
          f"- Worst 5% of orders: **{mc['worst_5pct_dd']:.1f}**.", ""]
    # walk-forward: re-pick lo/hi on the past, trade the next slice
    years = sorted(daily.time.dt.year.unique())
    span = max(1, len(years) // (windows + 1))
    L += ["## 2. Walk-forward (re-pick lo/hi from the grid on all years before, trade the next block)", "",
          "| unseen years | picked lo/hi | picked: unseen t | trades | fixed 0.10/0.80: unseen t |",
          "|---|---|---:|---:|---:|"]
    picked_all, fixed_all = [], []
    for w in range(windows):
        a = years[0] + span * (w + 1)
        b = a + span if w < windows - 1 else years[-1] + 1
        if a > years[-1]:
            break
        s0, s1 = pd.Timestamp(f"{years[0]}-01-01"), pd.Timestamp(f"{a}-01-01")
        best = max(IBS_GRID, key=lambda g: _ibs_t(daily, *g, cost_bps, s0, s1)[1])
        e = pd.Timestamp(f"{b}-01-01")
        ptr, pt = _ibs_t(daily, *best, cost_bps, s1, e)
        ftr, ft = _ibs_t(daily, ibs.LO, ibs.HI, cost_bps, s1, e)
        picked_all.append(ptr); fixed_all.append(ftr)
        L.append(f"| {a}-{b - 1} | {best[0]:.2f}/{best[1]:.2f} | {pt:.2f} | {len(ptr)} | {ft:.2f} |")
    pa = pd.concat(picked_all) if picked_all else pd.DataFrame({"pnl": []})
    fa = pd.concat(fixed_all) if fixed_all else pd.DataFrame({"pnl": []})
    L += ["", f"Stitched unseen: re-picking t-stat **{edge.tstat(pa.pnl):.2f}** ({len(pa)} trades), "
          f"fixed rule **{edge.tstat(fa.pnl):.2f}**.", "",
          "## 3. Sensitivity (t-stat over the whole history for each lo/hi)", "",
          "| lo \\ hi | " + " | ".join(f"{h:.2f}" for h in sorted({g[1] for g in IBS_GRID})) + " |",
          "|---|" + "---:|" * len({g[1] for g in IBS_GRID})]
    grid = {g: _ibs_t(daily, *g, cost_bps)[1] for g in IBS_GRID}
    for lo in sorted({g[0] for g in IBS_GRID}):
        L.append(f"| {lo:.2f} | " + " | ".join(f"{grid[(lo, h)]:.2f}" for h in sorted({g[1] for g in IBS_GRID})) + " |")
    pos = np.mean([v > 2 for v in grid.values()])
    L += ["", f"Cells with t > 2: **{pos:.0%}** ({'plateau' if pos >= 0.6 else 'spike' if pos > 0 else 'nothing'}).", ""]
    sh = ibs.shuffled_tstats(daily, tr, runs=shuffles, cost_bps=cost_bps) if shuffles else None
    L.append(edge.markdown(edge.checks(tr[["entry", "pnl", "prev_up"]].assign(side=tr.ticker), sh, intraday=False,
                                       streak_by="side"),
                           "%", start=4).replace("| side |", "| ETF |"))
    return "\n".join(L) + "\n"
