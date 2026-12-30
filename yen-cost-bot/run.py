"""python run.py setup | run | report"""
import getpass
import json
import statistics as stats
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from bot import Bot, read_json, write_json
from ctrader import Link
from messages import OpenApiMessages_pb2 as oa

SECRETS = Path.home() / ".config/yen-cost-bot/secrets.json"
DATA = Path(__file__).parent / "data"
REDIRECT = "http://localhost:8765/callback"
CHARGED, BASE = 0.80, 0.25  # pips per trade in Frank's backtest: 0.25 spread + 0.55 slippage


def setup():
    s = read_json(SECRETS, {})
    s["client_id"] = input(f"Client ID [{'keep' if s.get('client_id') else 'needed'}]: ").strip() or s["client_id"]
    s["client_secret"] = getpass.getpass(f"Client secret, stays hidden [{'keep' if s.get('client_secret') else 'needed'}]: ").strip() or s["client_secret"]
    q = urllib.parse.urlencode({"client_id": s["client_id"], "redirect_uri": REDIRECT, "scope": "trading", "product": "web"})
    print(f"\nOpen this link in your browser, tick ONLY the free trial account and click Allow:\n\nhttps://id.ctrader.com/my/settings/openapi/grantingaccess/?{q}\n")
    print("The page after that doesn't load. That is fine: copy its whole address and paste it here within a minute.")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(getpass.getpass("Address (stays hidden): ").strip()).query)["code"][0]
    q = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "client_id": s["client_id"], "client_secret": s["client_secret"]})
    with urllib.request.urlopen(f"https://openapi.ctrader.com/apps/token?{q}", timeout=20) as r:
        token = json.load(r)
    if not token.get("accessToken"):
        sys.exit(f"cTrader refused: {token.get('errorCode')} {token.get('description')}")
    s.update(access_token=token["accessToken"], refresh_token=token["refreshToken"], expires=time.time() + int(token["expiresIn"]))
    link = Link(lambda m: None)
    link.ask(oa.ProtoOAApplicationAuthReq(clientId=s["client_id"], clientSecret=s["client_secret"]))
    demo = [a.traderLogin for a in link.ask(oa.ProtoOAGetAccountListByAccessTokenReq(accessToken=s["access_token"])).ctidTraderAccount if not a.isLive]
    link.close()
    if not demo:
        sys.exit("No demo account was allowed. Run setup again and tick the free trial.")
    # A paid FTMO account is a demo account too, so the bot can't tell them apart: Sven names the number himself.
    n = int(input(f"Accounts: {', '.join(map(str, demo))}\nType the number of the FREE TRIAL: "))
    if n not in demo:
        sys.exit("That number isn't in the list.")
    s["account"] = n
    hook = getpass.getpass("Discord webhook for trade messages (Enter = none or keep): ").strip()
    if hook:
        s["discord_webhook"] = hook
    write_json(SECRETS, s)
    print(f"Saved in {SECRETS}, readable by you alone.")


def mean(v):
    m = stats.mean(v)
    return m, (2 * stats.stdev(v) / len(v) ** 0.5 if len(v) > 1 else None)


def report(trades):
    """Text with the cost per trade. Late market entries and trades without a known exit price are counted, not averaged."""
    done = [t for t in trades if t.get("exit_kind")]
    good = [t for t in done if (t["late_seconds"] or 0) < 60 and t["exit_cost_pips"] is not None]
    if not good:
        return f"{len(done)} finished trades, none usable yet."
    cost = [t["entry_cost_pips"] + t["exit_cost_pips"] for t in good]
    m, e = mean(cost)
    out = [f"{len(good)} of 60 trades measured ({len(done) - len(good)} left out: late entry or unknown exit price)."]
    for name, v in (("In, against the breakout price", [t["entry_cost_pips"] for t in good]), ("Out by the stop", [t["exit_cost_pips"] for t in good if t["exit_kind"] == "stop"]),
                    ("Out at 18:00 server time", [t["exit_cost_pips"] for t in good if t["exit_kind"] == "time"])):
        if v:
            out.append(f"  {name}: average {stats.mean(v):.2f} pip, middle {stats.median(v):.2f}, worst {max(v):.2f} ({len(v)}x)")
    out.append(f"Spread and slippage per trade: {m:.2f} pip" + (f", give or take {e:.2f}" if e is not None else "") + f". The backtest charges {CHARGED:.2f}.")
    out.append(f"Slippage alone, after {BASE} pip of spread: {m - BASE:.2f} pip. The backtest has 0.55; the agreed limit is about 1.")
    lots = sum(t["lots"] for t in good)
    out.append(f"Commission: ${-sum(t['commission_usd'] for t in good) / lots:.2f} per lot in and out. The backtest charges $5.00.")
    return "\n".join(out)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "setup":
        setup()
    elif what == "run":
        if not SECRETS.exists():
            sys.exit("Run setup first.")
        Bot(SECRETS, DATA).run()
    elif what == "report":
        print(report(list(read_json(DATA / "trades.json", {}).values())))
    else:
        sys.exit(__doc__)
