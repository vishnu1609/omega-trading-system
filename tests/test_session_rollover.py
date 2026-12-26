"""main() left running overnight must still square off on the next trading day."""
import sys
from datetime import datetime as real_datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import dotenv

import core.position_manager as pm_mod
from core.database import OmegaDB

IST = ZoneInfo("Asia/Kolkata")


def test_square_off_runs_again_after_overnight_rollover(tmp_path, monkeypatch):
    # Importing main loads .env; keep real credentials out of the test run
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    import main

    ticks = [real_datetime(2026, 12, 23, 16, 0, tzinfo=IST),
             real_datetime(2026, 12, 24, 10, 0, tzinfo=IST),
             real_datetime(2026, 12, 24, 15, 11, tzinfo=IST),
             real_datetime(2026, 12, 24, 15, 12, tzinfo=IST)]
    tick = [0]

    class Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return ticks[tick[0]]

    class SteppingEvent:
        stopped = False

        def is_set(self):
            return self.stopped

        def set(self):
            self.stopped = True

        def wait(self, timeout=None):
            if tick[0] + 1 == len(ticks):
                self.stopped = True
            else:
                tick[0] += 1

    # main() uses __file__ to find its pid file and to kill processes holding the DB
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    monkeypatch.setattr("subprocess.run", MagicMock(return_value=MagicMock(stdout="")))
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.delenv("GROWW_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr(pm_mod, "POSITIONS_FILE", str(tmp_path / "positions.json"))
    monkeypatch.setattr(OmegaDB, "_instance", OmegaDB(tmp_path / "test.db"))
    monkeypatch.setattr(main, "load_config",
                        lambda: ({"strategy": {"mode": "paper"}}, {"instruments": {}}))
    for name in ("DhanBroker", "InstrumentMaster", "OptionChainResolver", "LiveFeed",
                 "Wallet", "OmegaStrategy", "SignalGenerator", "MarketCalendar",
                 "ChainCollector", "TradeMemory", "TokenKeeper", "_AlertClass", "OrderManager",
                 "RiskEngine", "uvicorn", "update_state", "register_bot", "signal",
                 "setup_logging", "generate_daily_report", "save_daily_report"):
        monkeypatch.setattr(main, name, MagicMock())
    monkeypatch.setattr(main, "datetime", Clock)
    monkeypatch.setattr(main, "threading",
                        MagicMock(Event=SteppingEvent, Thread=MagicMock()))
    risk = main.RiskEngine.return_value
    risk.all_sessions_done.side_effect = lambda: Clock.now().hour >= 15
    risk.is_daily_loss_breached.return_value = False

    squared_off = []
    main.OmegaStrategy.return_value.square_off_all.side_effect = (
        lambda: squared_off.append(Clock.now()))
    main.main()
    assert squared_off == [ticks[0], ticks[2]]
