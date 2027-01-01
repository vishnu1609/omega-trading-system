"""The exchange's stop and the bot can never both sell the same trade."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

import core.order_manager as om_mod
import strategies.omega_complete as oc
from core.broker_base import BrokerError, OrderResponse
from tests.test_live_entry_price import BUY, Feed, stale_chain  # noqa: F401
from tests.test_straddle import env  # noqa: F401


class Exchange:
    """Answers about orders the way Dhan does. `sell_on_cancel`: the stop fills just before the cancel arrives."""

    def __init__(self, broker, monkeypatch):
        self.stops, self.sales, self.silent, self.fill_first, self.n = {}, [], False, 0, 0
        self.fills = None                 # None: fill every order at once. A number: fill only that many, then wait
        for name in ("place_order", "cancel_order", "get_order_status"):
            monkeypatch.setattr(broker, name, getattr(self, name))
        monkeypatch.setattr(broker, "check_pending_sl_orders", lambda: [])

    def place_order(self, order):
        self.n += 1
        if str(order.order_type).endswith("SL"):
            self.stops[str(self.n)] = {"orderStatus": "PENDING", "filledQty": 0, "averageTradedPrice": 0,
                                       "quantity": order.quantity, "level": order.trigger_price}
            return OrderResponse(order_id=str(self.n), status="PENDING")
        if self.fills is not None:
            oid, got = str(self.n), self.fills
            self.stops[oid] = {"orderStatus": "PENDING", "filledQty": 0, "averageTradedPrice": 0, "quantity": order.quantity, "level": 0}
            if got:
                self.fill(oid, got, 94.0)
            return OrderResponse(order_id=oid, status="TRANSIT")
        if order.transaction_type == "SELL":
            self.sales.append(order.quantity)
        return OrderResponse(order_id=str(self.n), status="TRADED", fill_price=order.price, fill_quantity=order.quantity)

    def fill(self, oid, qty, price):
        s = self.stops[oid]
        s.update(filledQty=qty, averageTradedPrice=price, orderStatus="TRADED" if qty == s["quantity"] else "PART_TRADED")

    def cancel_order(self, oid):
        if self.fill_first:
            self.fill(oid, self.fill_first, 90.0)
            self.fill_first = 0
        if self.silent or self.stops[oid]["orderStatus"] == "TRADED":
            raise BrokerError("DH-906: order cannot be cancelled")
        self.stops[oid]["orderStatus"] = "CANCELLED"
        return OrderResponse(order_id=oid, status="CANCELLED")

    def get_order_status(self, oid):
        if self.silent:
            raise BrokerError("no answer")
        return self.stops[oid]

    @property
    def resting(self):
        return [s["level"] for s in self.stops.values() if s["orderStatus"] == "PENDING"]


@pytest.fixture
def held(stale_chain, monkeypatch):  # noqa: F811
    """One NIFTY option, just bought at 100."""
    monkeypatch.setattr(om_mod.time, "sleep", lambda *_: None)
    x = Exchange(stale_chain.broker, monkeypatch)
    stale_chain.s.live_feed = Feed(100.0)
    stale_chain.s.process_signal(dict(BUY))
    pos, = stale_chain.pm.open_positions
    return SimpleNamespace(s=stale_chain.s, pm=stale_chain.pm, x=x, pos=pos, tg=stale_chain.s.tg)


def later(monkeypatch, seconds):
    monkeypatch.setattr(oc.datetime, "current", oc.datetime.current + timedelta(seconds=seconds))


def price(h, p):
    h.s.live_feed = Feed(p)
    h.s.live_feed.get_ltp = lambda *_: p
    h.s._stop_check.clear()
    h.s.monitor_positions()


def test_during_the_delay_the_exchange_holds_only_the_wide_stop(held, monkeypatch):
    assert held.x.resting == [50.0]
    price(held, held.pos.trail_sl - 1)                     # past the bot's stop, which is still switched off
    assert held.pm.open_positions and held.x.resting == [50.0]
    later(monkeypatch, 500)
    price(held, 101.0)
    assert held.x.resting == [held.pos.trail_sl]           # one stop, now where the bot sells


def test_the_bot_cancels_the_stop_before_it_sells(held):
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL")
    assert held.x.sales == [65] and not held.x.resting


@pytest.mark.parametrize("sold,then", [(65, []), (30, [35])])
def test_a_stop_that_fills_first_is_not_sold_again(held, sold, then):
    held.x.fill_first = sold
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL")
    assert held.x.sales == then                            # only what the stop had left
    t, = held.pm.closed_trades
    assert t.exit_price == pytest.approx((90.0 * sold + 95.0 * sum(then)) / 65, abs=.01)


def test_a_stop_that_filled_by_itself_closes_the_trade(held):
    held.x.fill(held.pos.sl_order_id, 65, 49.0)
    price(held, 100.0)
    assert not held.pm.open_positions and held.x.sales == []
    assert held.pm.closed_trades[0].exit_price == 49.0


def test_no_answer_about_the_stop_means_no_sale_yet(held):
    held.x.silent = True
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL") is False
    assert held.pm.open_positions and held.x.sales == []
    assert any("NOT SOLD YET" in str(c) for c in held.tg.send.call_args_list)
    with pytest.raises(RuntimeError):
        held.s.close_manually(held.pos, "MANUAL_CLOSE")
    held.x.silent = False
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL") and held.x.sales == [65]


def test_closing_twice_sells_once(held):
    held.s._exit_position(held.pos, 95.0, "TRAIL_SL")
    held.s._exit_position(held.pos, 95.0, "MANUAL_CLOSE")
    assert held.x.sales == [65]


def test_a_part_sale_leaves_a_stop_for_the_rest(held):
    held.pos.quantity = 130
    assert held.s._partial_exit(held.pos, 65, 110.0)
    price(held, 101.0)
    assert [s["quantity"] for s in held.x.stops.values() if s["orderStatus"] == "PENDING"] == [65]


@pytest.mark.parametrize("status", ["REJECTED", "EXPIRED"])
def test_a_lost_stop_is_placed_again(held, status):
    held.x.stops[held.pos.sl_order_id]["orderStatus"] = status
    price(held, 101.0)
    assert held.x.resting == [50.0]


def test_paper_stops_lost_in_a_restart_do_not_trap_the_trade(stale_chain):  # noqa: F811
    stale_chain.s.live_feed = Feed(100.0)
    stale_chain.s.process_signal(dict(BUY))
    pos, = stale_chain.pm.open_positions
    stale_chain.broker._pending_sl.clear()
    assert stale_chain.s._exit_position(pos, 95.0, "TRAIL_SL") and not stale_chain.pm.open_positions


# ── fills are booked only when the exchange confirms them ──────────────
def test_a_failed_sale_is_not_booked_as_sold(held):
    held.x.fills = 0
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL") is False
    assert held.pm.open_positions == [held.pos] and not held.pm.closed_trades and held.pos.quantity == 65
    held.x.fills = None
    held.s.om._orders.clear()                              # the next try comes a second later, under a new tag
    price(held, 101.0)
    assert held.x.resting == [50.0]                        # protected again while it waits
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL") and len(held.pm.closed_trades) == 1


def test_a_sale_filled_in_part_books_only_that_part(held):
    held.pos.quantity, held.x.fills = 130, 65
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL") is False
    assert held.pos.quantity == 65
    t, = held.pm.closed_trades
    assert (t.quantity, t.exit_price) == (65, 94.0)


def test_a_late_fill_is_booked_at_its_real_price(held):
    held.x.fills = 65
    assert held.s._exit_position(held.pos, 95.0, "TRAIL_SL")
    assert held.pm.closed_trades[0].exit_price == 94.0


@pytest.mark.parametrize("fills,opened", [(0, []), (65, [65])])
def test_a_buy_opens_only_what_was_filled(stale_chain, monkeypatch, fills, opened):  # noqa: F811
    monkeypatch.setattr(om_mod.time, "sleep", lambda *_: None)
    x = Exchange(stale_chain.broker, monkeypatch)
    x.fills = fills
    stale_chain.s.live_feed = Feed(100.0)
    stale_chain.s.process_signal(dict(BUY))
    assert [p.quantity for p in stale_chain.pm.open_positions] == opened


def test_a_buy_without_an_answer_warns_and_opens_nothing(stale_chain, monkeypatch):  # noqa: F811
    monkeypatch.setattr(om_mod.time, "sleep", lambda *_: None)
    x = Exchange(stale_chain.broker, monkeypatch)
    x.fills, x.silent = 0, True
    stale_chain.s.live_feed = Feed(100.0)
    stale_chain.s.process_signal(dict(BUY))
    assert not stale_chain.pm.open_positions
    assert any("CHECK THE DHAN APP" in str(c) for c in stale_chain.s.tg.send.call_args_list)
