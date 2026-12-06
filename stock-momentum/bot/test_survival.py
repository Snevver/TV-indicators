"""The survival bot's rules. `python test_survival.py`.

Everything here runs without a network, a broker or a model: the rules in
vet(), the ledger in apply_fill()/reconcile(), the send loop's freeze on an
unknown order, and death. State goes to a temp dir, never the real file.
"""
import os
import sys
import tempfile
from datetime import datetime, timezone

os.environ["SURVIVAL_NO_ENV_FILES"] = "1"
os.environ.pop("SURVIVAL_WATCHLIST", None)
import survival_bot as sb                                          # noqa: E402

sb.ORDER_GAP_SEC = 0
sb._CODES.update({tk: f"{tk}_US_EQ" for tk in sb.WATCHLIST})
TMP = tempfile.mkdtemp()
PRICES = {"TSLA": 200.0, "AMD": 100.0, "META": 500.0}


def fresh(**kw):
    st = sb.new_life()
    st.update(kw)
    return st


def path():
    return os.path.join(TMP, "s.json")


def test_default_watchlist_never_overlaps_momentum():
    uni = sb.momentum_universe()
    assert len(uni) == 40, uni                       # the parse actually found it
    assert not set(sb.WATCHLIST) & uni
    try:
        sb.check_watchlist(["TSLA", "AAPL"], uni)
    except SystemExit as e:
        assert "AAPL" in str(e)
    else:
        raise AssertionError("an overlap with the momentum universe was accepted")


def test_off_watchlist_and_bad_sides_are_refused():
    st = fresh()
    out, why = sb.vet(st, [{"ticker": "AAPL", "side": "buy", "amount": 10},
                           {"ticker": "TSLA", "side": "short", "amount": 10},
                           "nonsense"], PRICES, {})
    assert out == [] and len(why) == 3, why


def test_buys_never_exceed_cash_less_buffer():
    st = fresh(cash=50.0)
    out, why = sb.vet(st, [{"ticker": "TSLA", "side": "buy", "amount": 40},
                           {"ticker": "AMD", "side": "buy", "amount": 40}], PRICES, {})
    spent = sum(o["amount"] for o in out)
    assert spent <= 50.0 * (1 - sb.CASH_BUFFER) + 1e-6, spent
    assert out[1]["amount"] < 40 and any("cut" in w for w in why)


def test_no_shorting_and_sells_capped_by_ledger_and_broker():
    st = fresh(positions={"TSLA": {"qty": 0.1, "cost": 20.0}})
    out, why = sb.vet(st, [{"ticker": "AMD", "side": "sell", "amount": 10}], PRICES, {"AMD": 5})
    assert out == [] and "no shorting" in why[0]
    # Broker shows less than the ledger: the smaller wins.
    out, _ = sb.vet(st, [{"ticker": "TSLA", "side": "sell", "amount": "all"}],
                    PRICES, {"TSLA": 0.05})
    assert abs(out[0]["qty"] - 0.05) < 1e-12
    # Broker shows MORE (a hand-bought holding): still only the ledger's.
    out, _ = sb.vet(st, [{"ticker": "TSLA", "side": "sell", "amount": 1000}],
                    PRICES, {"TSLA": 3})
    assert abs(out[0]["qty"] - 0.1) < 1e-12


def test_sells_fund_buys_in_the_same_tick():
    st = fresh(cash=0.0, positions={"TSLA": {"qty": 0.2, "cost": 40.0}})
    out, _ = sb.vet(st, [{"ticker": "AMD", "side": "buy", "amount": 30},
                         {"ticker": "TSLA", "side": "sell", "amount": "all"}],
                    PRICES, {"TSLA": 0.2})
    assert [o["side"] for o in out] == ["sell", "buy"]
    assert out[1]["amount"] == 30


def test_order_cap_per_day():
    today = sb.now_iso()
    st = fresh(orders=[{"at": today, "status": "sent"}] * sb.MAX_ORDERS_DAY)
    out, why = sb.vet(st, [{"ticker": "TSLA", "side": "buy", "amount": 5}], PRICES, {})
    assert out == [] and "cap" in why[0]


def test_ledger_round_trip_loses_only_fees():
    st = fresh(cash=50.0)
    buy = {"ticker": "TSLA", "side": "buy", "amount": 40.0,
           "qty": 40.0 * (1 - sb.FX_FEE) / 200.0}
    sb.apply_fill(st, buy, 200.0)
    sell = {"ticker": "TSLA", "side": "sell", "qty": buy["qty"],
            "amount": buy["qty"] * 200.0}
    sb.apply_fill(st, sell, 200.0)
    assert st["positions"] == {}
    assert abs(st["cash"] + st["fees"] - 50.0) < 1e-9, (st["cash"], st["fees"])
    assert 0.11 < st["fees"] < 0.13


def test_reconcile_only_shrinks():
    st = fresh(positions={"TSLA": {"qty": 0.2, "cost": 40.0},
                          "AMD": {"qty": 0.1, "cost": 10.0}})
    sb.reconcile(st, {"TSLA": 0.1, "AMD": 7.0})
    assert st["positions"]["TSLA"] == {"qty": 0.1, "cost": 20.0}
    assert st["positions"]["AMD"]["qty"] == 0.1              # not grown to 7
    sb.reconcile(st, {"AMD": 0.1})
    assert "TSLA" not in st["positions"]


def test_unknown_order_freezes_and_is_not_retried():
    st = fresh(cash=50.0)
    calls = []

    def place(code, q):
        calls.append(code)
        raise RuntimeError("UNKNOWN: did not answer")
    orders = [{"ticker": "TSLA", "side": "buy", "qty": 0.1, "amount": 20.0},
              {"ticker": "AMD", "side": "buy", "qty": 0.1, "amount": 10.0}]
    why = sb.send(st, orders, PRICES, place, path())
    assert why.startswith("FROZEN") and st["frozen"]
    assert calls == ["TSLA_US_EQ"]                 # stopped dead, AMD never sent
    assert st["orders"][-1]["status"] == "unknown"
    assert st["cash"] == 50.0                      # nothing booked on a guess


def test_sends_sell_with_negative_quantity_and_books_it():
    st = fresh(cash=0.0, positions={"TSLA": {"qty": 0.2, "cost": 40.0}})
    seen = []
    why = sb.send(st, [{"ticker": "TSLA", "side": "sell", "qty": 0.2, "amount": 40.0}],
                  PRICES, lambda c, q: seen.append(q) or {"id": 1}, path())
    assert why == "" and seen == [-0.2] and st["cash"] > 39.9


def test_death_sells_everything_and_marks_dead():
    st = fresh(cash=1.0, positions={"TSLA": {"qty": 0.01, "cost": 30.0}})
    seen = []
    sb.die(st, "floor", PRICES, {"TSLA": 0.01},
           lambda c, q: seen.append((c, q)) or {}, path())
    assert st["dead"] and seen == [("TSLA_US_EQ", -0.01)] and st["positions"] == {}


def test_parse_reply_tolerates_garbage():
    assert sb.parse_reply("lol")["orders"] == []
    d = sb.parse_reply('```json\n{"orders":[{"ticker":"TSLA","side":"buy","amount":5}],'
                       '"note":"x"}\n```')
    assert d["orders"][0]["ticker"] == "TSLA" and d["note"] == "x"
    assert sb.parse_reply('{"orders": "all in", "note": 1}')["orders"] == []


def test_api_cost_counts_reasoning_as_output():
    c = sb.usage_cost_usd({"prompt_tokens": 1_000_000, "completion_tokens": 0,
                           "total_tokens": 2_000_000})
    assert abs(c - (sb.PRICE_IN + sb.PRICE_OUT)) < 1e-9
    c = sb.usage_cost_usd({"prompt_tokens": 0, "completion_tokens": 1_000_000,
                           "completion_tokens_details": {"reasoning_tokens": 1_000_000}})
    assert abs(c - 2 * sb.PRICE_OUT) < 1e-9


def test_market_hours():
    # 2026-12-07 is a Monday. 15:00 UTC = 10:00 New York.
    assert sb.market_open(datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc))
    assert not sb.market_open(datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc))
    assert not sb.market_open(datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc))


def test_save_load_round_trip():
    st = fresh(cash=12.5)
    sb.save(st, path())
    assert sb.load(path())["cash"] == 12.5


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
