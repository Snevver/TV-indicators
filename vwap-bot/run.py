#!/usr/bin/env python3
"""VWAP bot command line.

  python run.py download --start 2021-01-01            # 1-minute QQQ from Alpaca into data/
  python run.py backtest                               # the 3 bots on that history -> state/backtest.db
  python run.py search --n 2000                        # try 2,000 combinations, honest report
  python run.py adopt --trial 1347 --bot "QQQ"         # copy a search result into a paper bot
  python run.py paper                                  # paper trade on Alpaca (paper endpoint only)
  python run.py web --host 0.0.0.0                     # dashboard on :6770 (LAN only!)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from vwapbot import backtest, data, indicators, search  # noqa: E402
from vwapbot.rules import Config, default_bots  # noqa: E402
from vwapbot.store import Store  # noqa: E402

STATE = Path(os.environ.get("VWAPBOT_STATE", HERE / "state"))
DATA = HERE / "data" / "qqq_1m.csv.gz"


def load_env():
    for f in (Path("/etc/vwap-bot.env"), Path.home() / ".config/vwap-bot/vwap-bot.env"):
        if f.exists():
            for line in f.read_text().splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"'))


def load_bars(path: str | None) -> pd.DataFrame:
    p = Path(path) if path else DATA
    if not p.exists():
        raise SystemExit(f"No data at {p}. Run: python run.py download --start 2021-01-01")
    df = data.load_csv(p)
    print(f"{len(df):,} bars, {df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d}, "
          f"{indicators.bar_minutes(df)}-minute")
    return df


def fmt(s: dict) -> str:
    return (f"{s['trades']:>4} trades  net ${s['net']:>10,.0f}  win {s['win_rate']:.0%}  "
            f"avg win ${s['avg_win']:,.0f} / avg loss ${s['avg_loss']:,.0f}  "
            f"maxDD ${s['max_drawdown']:,.0f}  QQQ-in-favour {s['und_move_bps']:+.1f}bps")


def cmd_download(a):
    end = a.end or pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    df = data.download_history("QQQ", a.start, end, DATA)
    print(f"saved {len(df):,} bars to {DATA}")


def cmd_backtest(a):
    df = load_bars(a.data)
    st = Store(STATE / "backtest.db")
    bots = default_bots() if a.defaults else st.bots()
    x15 = indicators.add_indicators(df, 15)
    days = sorted(set(x15.day))
    st.clear_trades()
    st.db.execute("delete from bars")
    st.db.commit()
    keep = set(days[-a.chart_days:])
    st.put_bars(x15[x15.day.isin(keep)])
    print()
    for c in bots:
        x = x15 if c.or_minutes == 15 else indicators.add_indicators(df, c.or_minutes)
        tr = backtest.run(x, c)
        for t in backtest.trades_to_dicts(tr):
            st.add_trade(t)
        s = backtest.summary(tr, days)
        rb = backtest.random_baseline(x, c, len(tr), seeds=a.seeds)
        pct = float(np.mean(np.array(rb) < s["net"])) if rb else 0
        print(f"{c.name:<10} {fmt(s)}")
        print(f"{'':<10} beats {pct:.0%} of random-entry runs (same exits, same costs; median random ${np.median(rb):,.0f})")
    st.replace_bots(bots)
    print(f"\nwritten to {STATE / 'backtest.db'}: open the dashboard and pick the Backtest book")


def cmd_search(a):
    df = load_bars(a.data)
    x = indicators.add_indicators(df, 15)
    out = STATE / "search.json"
    rep = search.run_search(x, a.n, out, holdout_frac=a.holdout, seed=a.seed, workers=a.workers)
    md = search_markdown(rep)
    (STATE / "search-report.md").write_text(md)
    Store(STATE / "backtest.db").meta("report", json.dumps(rep))
    print(md)


def search_markdown(r: dict) -> str:
    L = [f"# Search report", "",
         f"History {r['history']}, holdout from **{r['holdout_from']}** (never used to rank).",
         f"Trials so far: **{r['trials_total']:,}** ({r['trials_with_enough_trades']:,} with >= {search.MIN_TRADES} trades). "
         f"Passed every check: **{r['passed']}**.", ""]
    ra = r.get("rank_agreement")
    if ra is not None:
        L += [f"In-sample rank vs holdout rank, all trials: **{ra:+.2f}** "
              "(1 = past ranking predicts the future perfectly, 0 = not at all).", ""]
    L += ["## Top results, ranked on the in-sample period only", "",
          "| # | trial | entries | in-sample $ | trades | win | DSR | holdout $ | trades | win | 2x spread $ | beats random | pass |",
          "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for k, f in enumerate(r["finalists"], 1):
        c, i, h = f["config"], f["in_sample"], f["holdout"]
        ents = ", ".join(e for e in search.ENTRY_FLAGS if search._uses(c, e)) or ""
        if c["style"] in ("trend", "both"):
            ents = (ents + ", trend").strip(", ")
        L.append(f"| {k} | {f['id']} | {ents} | {i['net']:,.0f} | {i['trades']} | {i['win_rate']:.0%} | {f['dsr']:.2f} | "
                 f"{h['net']:,.0f} | {h['trades']} | {h['win_rate']:.0%} | {f['holdout_2x_spread']['net']:,.0f} | "
                 f"{f['random_beaten']:.0%} | {'YES' if f['passed'] else 'no'} |")
    L += ["", "## Which switches helped (median $ per trade, trials with vs without)", "",
          "| switch | kind | in-sample with | without | holdout with | without |", "|---|---|---:|---:|---:|---:|"]
    for f in r.get("families", []):
        L.append(f"| {f['switch']} | {f['kind']} | {f['in_sample_with']:.0f} | {f['in_sample_without']:.0f} | "
                 f"{f['holdout_with']:.0f} | {f['holdout_without']:.0f} |")
    return "\n".join(L) + "\n"


def cmd_adopt(a):
    js = json.loads((STATE / "search.json").read_text())
    t = next((t for t in js["trials"] if t["id"] == a.trial), None)
    if t is None:
        raise SystemExit(f"no trial {a.trial}")
    st = Store(STATE / "paper.db")
    names = [c.name for c in st.bots()]
    if a.bot not in names:
        raise SystemExit(f"bot must be one of {names}")
    cfg = Config.from_dict(dict(t["config"], name=a.bot, enabled=True))
    st.save_bot(cfg)
    print(f"{a.bot} now runs trial {a.trial} on paper")


def cmd_validate(a):
    from vwapbot import validate
    if a.ibs:
        import pandas as pd
        daily = pd.read_csv(a.data or HERE.parent / "_data-export" / "data" / "etfs_daily.csv.gz")
        md = validate.ibs_report(daily, shuffles=a.shuffles if a.shuffles is not None else 2000)
        out = STATE / "robustness-IBS.md"
        out.write_text(md)
        print(md)
        print(f"saved to {out}")
        return
    if a.trial is not None:
        js = json.loads((STATE / "search.json").read_text())
        t = next((t for t in js["trials"] if t["id"] == a.trial), None)
        if t is None:
            raise SystemExit(f"no trial {a.trial}")
        cfg = Config.from_dict(dict(t["config"], name=f"trial {a.trial}"))
    else:
        bots = {c.name: c for c in Store(STATE / "paper.db").bots()}
        if a.bot not in bots:
            raise SystemExit(f"--bot must be one of {list(bots)}, or use --trial")
        cfg = bots[a.bot]
    df = load_bars(a.data)
    x = indicators.add_indicators(df, cfg.or_minutes)
    md = validate.report(x, cfg, wf_trials=a.wf_trials,
                         shuffles=a.shuffles if a.shuffles is not None else 200)
    out = STATE / f"robustness-{cfg.name.replace(' ', '_')}.md"
    out.write_text(md)
    print(md)
    print(f"saved to {out}")


def cmd_paper(a):
    from vwapbot.paper import run_paper
    run_paper(Store(STATE / "paper.db"), poll=a.poll, once=a.once)


def cmd_ibs(a):
    from vwapbot.ibs import run_ibs
    run_ibs(STATE / "ibs.json")


def cmd_ibs_cfd(a):
    from vwapbot.ibs_cfd import run_ibs_cfd
    run_ibs_cfd(STATE / "ibs.json", STATE / "ibs_cfd_book.json")


def cmd_web(a):
    from vwapbot.web import serve
    serve({"paper": STATE / "paper.db", "backtest": STATE / "backtest.db"}, a.host, a.port)


def main():
    load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("download"); p.add_argument("--start", default="2021-01-01"); p.add_argument("--end")
    p.set_defaults(f=cmd_download)
    p = sub.add_parser("backtest"); p.add_argument("--data"); p.add_argument("--defaults", action="store_true")
    p.add_argument("--seeds", type=int, default=40); p.add_argument("--chart-days", type=int, default=60)
    p.set_defaults(f=cmd_backtest)
    p = sub.add_parser("search"); p.add_argument("--data"); p.add_argument("--n", type=int, default=1000)
    p.add_argument("--holdout", type=float, default=0.3); p.add_argument("--seed", type=int)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 2); p.set_defaults(f=cmd_search)
    p = sub.add_parser("adopt"); p.add_argument("--trial", type=int, required=True); p.add_argument("--bot", required=True)
    p.set_defaults(f=cmd_adopt)
    p = sub.add_parser("validate"); p.add_argument("--data"); p.add_argument("--trial", type=int)
    p.add_argument("--bot", default="Steady"); p.add_argument("--wf-trials", type=int, default=100)
    p.add_argument("--ibs", action="store_true", help="validate the IBS rule on daily ETF bars instead")
    p.add_argument("--shuffles", type=int, help="random-entry runs for the label shuffle (200 bot / 2000 IBS)")
    p.set_defaults(f=cmd_validate)
    p = sub.add_parser("paper"); p.add_argument("--poll", type=int, default=10); p.add_argument("--once", action="store_true")
    p.set_defaults(f=cmd_paper)
    p = sub.add_parser("ibs"); p.set_defaults(f=cmd_ibs)
    p = sub.add_parser("ibs-cfd"); p.set_defaults(f=cmd_ibs_cfd)
    p = sub.add_parser("web"); p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=6770)
    p.set_defaults(f=cmd_web)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
