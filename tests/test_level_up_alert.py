"""A stop that moves up is not a sale. The phone used to say "TRADE CLOSED, P&L +0.00"."""
from datetime import timedelta
from unittest.mock import MagicMock

from core.position_manager import Position
from tests.test_straddle import Clock, env  # noqa: F401


def test_level_up_says_still_open_with_the_profit_so_far(env):  # noqa: F811
    env.pm.add_position(Position(
        symbol="NIFTY26000CE", security_id="1001", exchange_segment="NSE_FNO", option_type="CE",
        direction="LONG", quantity=65, entry_price=209.2, sl_price=192.46, trail_sl=192.46, tp_price=225.94,
        peak_price=209.2, confidence="MEDIUM", dynamic_level=1, strategy="omega_complete",
        entry_time=Clock.current - timedelta(minutes=4)))
    env.s.tg = MagicMock()
    env.broker.prices = {"1001": 227.2}
    env.s.monitor_positions()
    assert env.pm.get_position("1001").dynamic_level == 2
    env.s.tg.sl_hit.assert_not_called()
    said = [c.args[0] for c in env.s.tg.send.call_args_list if "level 2" in c.args[0]]
    assert len(said) == 1 and said[0].startswith("STILL OPEN") and "+1,170.00" in said[0]
