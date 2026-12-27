"""The price stream reads continuously, and REST keeps covering whatever it misses."""
import asyncio
import json
import struct
import threading
import time

import pytest
import websockets

from core.dhan_access import data_access
from core.live_feed import LiveFeed


def ticker(sec_id, price, seg=0):
    return struct.pack("<BHBIfI", 2, 16, seg, sec_id, price, 0)


class FakeDhan:
    """A local WebSocket server that speaks Dhan's packet format."""

    def __init__(self, first=()):
        self.first, self.opened, self.live, self.messages = list(first), 0, set(), []
        self.loop, ready = asyncio.new_event_loop(), threading.Event()

        async def client(ws):
            self.opened += 1
            self.live.add(ws)
            try:
                async for msg in ws:
                    self.messages.append(json.loads(msg))
                    for packet in self.first:
                        await ws.send(packet)
            finally:
                self.live.discard(ws)

        async def serve():
            self.server = await websockets.serve(client, "127.0.0.1", 0)
            self.url = f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
            ready.set()

        def run():
            self.loop.create_task(serve())
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        assert ready.wait(5)

    def send(self, packet):
        async def go():
            for ws in list(self.live):
                await ws.send(packet)
        asyncio.run_coroutine_threadsafe(go(), self.loop).result(5)


def until(check, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def start(monkeypatch):
    from dhanhq import MarketFeed
    monkeypatch.setattr("core.live_feed.BASE_RECONNECT_DELAY", 0.1)
    monkeypatch.setattr(LiveFeed, "_rest_poll_loop", lambda self: None)
    data_access.ok()
    feeds = []

    def go(server, instruments=((0, "13", 15),)):
        monkeypatch.setattr(MarketFeed, "market_feed_wss", server.url)
        feed = LiveFeed("1", "token")
        feeds.append(feed)
        feed.start(list(instruments))
        return feed
    yield go
    for feed in feeds:
        feed.stop()


def test_prices_keep_arriving_on_one_connection(start):
    dhan = FakeDhan([ticker(13, 25000.0)])
    feed = start(dhan)
    assert until(lambda: feed.get_ltp("13", "IDX_I") == 25000.0)
    for price in (25010.0, 25020.0, 25030.0):
        dhan.send(ticker(13, price))
        assert until(lambda: feed.get_ltp("13", "IDX_I") == price)
    assert dhan.opened == 1
    health = feed.get_health_metrics()
    assert health["mode"] == "websocket" and health["ws_connected"]


def test_new_option_is_added_to_the_open_stream(start):
    dhan = FakeDhan([ticker(13, 25000.0)])
    feed = start(dhan)
    assert until(lambda: feed.get_ltp("13", "IDX_I") > 0)
    feed.subscribe([(2, "4321", 15)])
    assert until(lambda: any(i["SecurityId"] == "4321" for m in dhan.messages for i in m["InstrumentList"]))
    dhan.send(ticker(4321, 101.5, seg=2))
    assert until(lambda: feed.get_ltp("4321", "NSE_FNO") == 101.5)


def test_reconnects_after_dhan_ends_the_session_and_leaves_no_socket_open(start):
    dhan = FakeDhan([ticker(13, 25000.0)])
    feed = start(dhan)
    assert until(lambda: feed.get_ltp("13", "IDX_I") > 0)
    dhan.send(struct.pack("<BHBIH", 50, 10, 0, 0, 805))
    assert until(lambda: dhan.opened == 2 and len(dhan.live) == 1)


def test_new_token_reconnects_once_and_stop_closes_the_socket(start):
    dhan = FakeDhan([ticker(13, 25000.0)])
    feed = start(dhan)
    assert until(lambda: feed.get_ltp("13", "IDX_I") > 0)
    feed.update_token("newer")
    assert until(lambda: dhan.opened == 2 and len(dhan.live) == 1)
    assert until(lambda: feed._ws_feed.access_token == "newer" and feed._ws_connected)
    began = time.time()
    feed.stop()
    assert time.time() - began < 1
    assert until(lambda: not dhan.live)


def test_rest_is_the_main_source_until_the_stream_delivers():
    feed = LiveFeed("1", "t")
    feed._ws_connected = True
    assert not feed._ws_streaming()
    feed._process_ws_tick({"exchange_segment": 0, "security_id": 13, "LTP": "25000.00"})
    assert feed._ws_streaming()
    feed._last_ws_tick -= 60
    assert not feed._ws_streaming()


def test_a_packet_without_a_price_keeps_the_last_price():
    feed = LiveFeed("1", "t")
    feed._process_ws_tick({"exchange_segment": 2, "security_id": 9, "LTP": "55.50"})
    feed._process_ws_tick({"exchange_segment": 2, "security_id": 9, "prev_close": "50.00", "prev_OI": 7})
    assert feed.get_ltp("9", "NSE_FNO") == 55.5
    quote = feed.get_quote("9", "NSE_FNO")
    assert quote["ltp"] == 55.5 and quote["close"] == 50.0
