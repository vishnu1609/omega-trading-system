"""Signals are labelled from real prices, trades are linked to them, and learning uses both."""
import json
import math
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import ml.engine as engine_mod
from core.position_manager import Position, PositionManager
from core.trade_memory import AdaptiveRule, TradeMemory
from ml.counterfactual import label_signal
from ml.features import FEATURE_NAMES, REDUCED_FEATURE_NAMES, Candle, extract_features, model_features
from ml.regime import REGIME_FEATURES
from ml.sqlite_buffer import MLBuffer
from ml.validation import walk_forward
from tests.test_straddle import CE, PE, IST, Clock, FakeChain, env, open_straddle, signal  # noqa: F401

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")).timestamp()


def bars(moves, start=T0, price=25000.0):
    """5-minute candles that close at price + move, starting one bar before `start`."""
    out, last = [Candle(start - 300, price, price, price, price, 0)], price
    for i, move in enumerate(moves):
        close = price + move
        out.append(Candle(start + i * 300, last, max(last, close), min(last, close), close, 0))
        last = close
    return out


# ---- labels: ATR 0.1% of 25000 = 25 points, so the barrier is 37.5 points

@pytest.mark.parametrize("side,moves,won", [
    ("BUY_CE", [10, 40, 50] + [50] * 7, True),
    ("BUY_PE", [10, 40, 50] + [50] * 7, False),
    ("BUY_PE", [-10, -40] + [-40] * 8, True),
    ("BUY_CE", [-40, 80] + [80] * 8, False),   # stopped out before the move came
    ("BUY_CE", [5] * 10, False),               # went nowhere: time decay loses
])
def test_label_follows_the_index(side, moves, won):
    assert label_signal(side, T0, 0.1, bars(moves))["won"] is won


def test_label_unknown_without_enough_later_candles():
    assert label_signal("BUY_CE", T0, 0.1, bars([40, 40])) is None
    assert label_signal("BUY_CE", T0, 0.1, []) is None
    assert label_signal("SELL_STRADDLE", T0, 0.1, bars([40] * 10)) is None


# ---- engine

@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr("ml.regime.MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(engine_mod, "MLBuffer", lambda: MLBuffer(tmp_path / "ml.db"))
    monkeypatch.setattr(engine_mod.OmegaMLEngine, "_migrate_json_buffer", lambda self: None)
    return engine_mod.OmegaMLEngine


def add_signals(buffer, count, win=lambda i: i % 2 == 0, status="BLOCKED_SCORE"):
    for i in range(count):
        won = win(i)
        features = {n: 0.0 for n in FEATURE_NAMES} | {"adx_14": 40.0 if won else 10.0, "atr_pct": 0.1}
        sid = buffer.log_signal(
            symbol="NIFTY", side="BUY_CE", score=50, confidence="LOW", regime="", status=status,
            features=[features[n] for n in FEATURE_NAMES], feature_names=FEATURE_NAMES,
            timestamp=T0 + i * 4000)
        buffer.log_counterfactual(sid, won, 1.0 if won else -1.0)


def close_trades(eng, count):
    for _ in range(count):
        eng.record_trade_outcome(None, "NIFTY26000CE", "LONG", 100, 110, 650, "TP", 600, 1.0)


def test_guessed_labels_are_replaced_but_real_ones_kept(engine):
    eng = engine()
    add_signals(eng.buffer, 1)
    sid = eng.buffer.log_signal(symbol="NIFTY", side="BUY_CE", score=50, confidence="LOW", regime="",
                                status="BLOCKED_SCORE", features=[0.1] * 51, feature_names=FEATURE_NAMES,
                                timestamp=T0)
    eng.buffer._conn.execute(
        "UPDATE signals SET outcome='COUNTERFACTUAL_LOSS', exit_reason='LOW_SCORE' WHERE id=?", (sid,))
    assert [s["id"] for s in eng.buffer.get_unlabelled_signals()] == [sid]
    assert eng.counterfactual.resolve({"NIFTY": bars([10, 40] + [50] * 8)}) == 1
    row = eng.buffer._conn.execute("SELECT outcome FROM signals WHERE id=?", (sid,)).fetchone()
    assert row[0] == "COUNTERFACTUAL_WIN"
    assert eng.buffer.get_unlabelled_signals() == []


def test_training_rows_are_oldest_first(engine):
    eng = engine()
    add_signals(eng.buffer, 5)
    starts = [r["start"] for r in eng.buffer.training_rows()]
    assert starts == sorted(starts) and len(starts) == 5


def test_retrain_count_survives_restart(engine):
    close_trades(engine(), 7)
    eng = engine()
    assert eng.trades_since_retrain == 7
    add_signals(eng.buffer, 100)
    close_trades(eng, 8)
    assert eng.trades_since_retrain == 0 and eng._lgbm_trained
    again = engine()
    assert again._lgbm_trained and again.trades_since_retrain == 0


def test_no_training_on_one_sided_labels(engine):
    eng = engine()
    add_signals(eng.buffer, 100, win=lambda i: False)
    assert eng._full_retrain() is False and not eng._lgbm_trained


def test_model_with_other_inputs_is_ignored(engine):
    import lightgbm as lgb
    import numpy as np
    path = engine_mod.MODEL_DIR / "lgbm_signal.txt"
    path.parent.mkdir(parents=True)
    X = np.random.default_rng(0).random((60, 51))
    lgb.train({"objective": "binary", "verbose": -1}, lgb.Dataset(X, X[:, 0] > 0.5), 2).save_model(str(path))
    assert not engine()._lgbm_trained


def test_walk_forward_reports_against_baseline(engine):
    eng = engine()
    add_signals(eng.buffer, 150)
    result = walk_forward(eng.buffer.training_rows())
    assert result["beats_baseline"] and result["accuracy"] > 90 > result["baseline_accuracy"]


def test_walk_forward_never_trains_on_later_or_unfinished_signals():
    rows = [{"start": i * 100, "end": i * 100 + 2700, "side": "BUY_CE",
             "features": {"adx_14": i}, "won": i % 2} for i in range(150)]
    adx = REDUCED_FEATURE_NAMES.index("adx_14")
    seen = []

    def fit(X, y):
        seen.append(X[:, adx].max())

        def predict(test):
            assert X[:, adx].max() + 27 < test[:, adx].min()
            return test[:, adx] * 0 + 0.5
        return SimpleNamespace(predict=predict)

    assert walk_forward(rows, fit=fit) and seen


def test_direction_flips_for_puts():
    f = {"momentum_5": 2.0, "rsi_14": 70.0}
    up, down = model_features(f, "BUY_CE"), model_features(f, "BUY_PE")
    m, r = REDUCED_FEATURE_NAMES.index("momentum_5"), REDUCED_FEATURE_NAMES.index("rsi_14")
    assert (up[m], down[m], up[r], down[r]) == (2.0, -2.0, 70.0, 30.0)
    assert list(model_features(f, "SELL_PE")[:-1]) == list(up[:-1])


def test_regime_inputs_exist():
    assert set(REGIME_FEATURES) <= set(FEATURE_NAMES)


# ---- strategy to engine

def candles():
    out = []
    for i in range(80):
        base = 26000 + 40 * math.sin(i / 6)
        out.append(SimpleNamespace(timestamp=Clock.current - timedelta(minutes=5 * (80 - i)),
                                   open=base, high=base + 8, low=base - 8, close=base + 3, volume=100))
    return out


@pytest.fixture
def ml_env(env, engine, memory):  # noqa: F811
    env.ml = env.s.ml_engine = engine()
    env.s.sig_gen = SimpleNamespace(_candle_store={"NIFTY": candles()})
    env.s.memory = memory
    env.s.option_chain.resolve_lot_size = lambda *a, **kw: 65
    return env


def signal_rows(ml):
    return ml.buffer._conn.execute("SELECT id, status, outcome, features FROM signals").fetchall()


def test_trade_result_reaches_its_entry_signal(ml_env):
    open_straddle(ml_env)
    (sid, status, outcome, features), = signal_rows(ml_env.ml)
    assert (status, outcome) == ("EXECUTED", "PENDING") and len(json.loads(features)) == 51
    assert {p.ml_signal_id for p in ml_env.pm.open_positions} == {sid}

    Clock.current += timedelta(minutes=10)
    ml_env.broker.prices = {CE: 35.0, PE: 35.0}
    ml_env.s.monitor_positions()
    assert not ml_env.pm.open_positions
    linked = ml_env.ml.buffer._conn.execute(
        "SELECT signal_id, exit_price, features FROM trades").fetchall()
    assert len(linked) == 2 and all(r[0] == sid and r[1] > 0 and r[2] == features for r in linked)
    assert signal_rows(ml_env.ml)[0][2] == "WIN"


def test_straddle_signal_is_judged_on_both_legs(ml_env):
    open_straddle(ml_env)
    ce, pe = (ml_env.pm.get_position(s) for s in (CE, PE))
    for pos, price in ((ce, ce.entry_price + 30), (pe, pe.entry_price - 10)):
        ml_env.broker.prices[pos.security_id] = price
        ml_env.s._exit_position(pos, price, "TEST")
    assert signal_rows(ml_env.ml)[0][2] == "LOSS"


def test_spread_result_reaches_memory_and_signal(ml_env):
    env = ml_env
    contracts = {26000: ("2001", 100.0), 26100: ("2002", 60.0)}
    base = FakeChain().resolve_atm_option("NIFTY", 26000, "CE")

    def pair(*a, **kw):
        return tuple(replace(base, strike=k, security_id=sid, ltp=ltp, trade_symbol=f"NIFTY{k}CE")
                     for k, (sid, ltp) in contracts.items())
    env.s.option_chain.resolve_spread_pair = pair
    env.s.process_signal(signal(side="SELL_CE_SPREAD", confidence="LOW"))
    pos, = env.pm.open_positions
    assert pos.is_spread and pos.ml_signal_id
    env.broker.prices = {"2001": 40.0, "2002": 20.0}
    Clock.current += timedelta(minutes=10)
    pos.current_price, pos.hedge_current_price = 40.0, 20.0
    env.s._exit_spread(pos, 40.0, "TEST")
    trade, = env.s.memory._trades
    assert trade.strategy == "omega_spread" and trade.quantity == pos.original_quantity
    assert 0 < trade.r_multiple < 2
    assert signal_rows(env.ml)[0][1:3] == ("EXECUTED", "WIN")


def test_skipped_signal_is_recorded_as_skipped(ml_env):
    ml_env.s._day_context = {"vix": {"vix": 25.0}}
    ml_env.s.process_signal(signal())
    assert all(r[1] != "EXECUTED" for r in signal_rows(ml_env.ml))


# ---- R multiples and restarts

def test_r_multiple_uses_rupees_at_risk_and_original_stop(tmp_path, monkeypatch):
    monkeypatch.setattr("core.position_manager.POSITIONS_FILE", str(tmp_path / "p.json"))
    pos = Position(symbol="NIFTY26000CE", security_id="1", exchange_segment="NSE_FNO", option_type="CE",
                   direction="LONG", quantity=130, entry_price=100, sl_price=80, ml_signal_id=9)
    pos.sl_price = 105
    pos.quantity, pos.partial_pnl = 65, 650.0
    assert pos.r_multiple(2600) == 1.0
    pm = PositionManager()
    pm.add_position(pos)
    pm.save_state()
    again = PositionManager()
    again.load_state()
    back = again.open_positions[0]
    assert (back.ml_signal_id, back.partial_pnl, back.r_multiple(2600)) == (9, 650.0, 1.0)


def test_spread_r_multiple_uses_max_loss():
    pos = Position(symbol="X", security_id="1", exchange_segment="NSE_FNO", option_type="CE",
                   direction="SHORT", quantity=65, entry_price=50, sl_price=82, is_spread=True, max_loss=70)
    assert pos.r_multiple(-4550) == -1.0


# ---- learned rules

def rule(condition, modifier=-20, action="PENALIZE"):
    return AdaptiveRule(id="r", pattern="test", condition=condition, action=action,
                        score_modifier=modifier, confidence=1.0, sample_size=20, win_rate=0.2,
                        baseline_win_rate=0.5, created_at=datetime.now(IST).isoformat(),
                        last_evaluated=datetime.now(IST).isoformat())


@pytest.fixture
def memory(tmp_path):
    return TradeMemory(tmp_path / "memory.json")


def adjustment(mem, symbol="NIFTY", strategy="omega_complete", **kw):
    return mem.get_score_adjustment(symbol=symbol, side="BUY_CE", entry_hour=10, entry_day=1,
                                    strategy=strategy, **kw)[0]


def test_rules_apply_only_where_they_match(memory):
    memory._adaptive_rules = [rule({"symbol_base": "NIFTY", "strategy": "omega_complete"})]
    assert adjustment(memory) < 0
    assert adjustment(memory, symbol="BANKNIFTY") == 0
    assert adjustment(memory, strategy="omega_spread") == 0


def test_rule_with_unknown_condition_never_applies(memory):
    memory._adaptive_rules = [rule({"moon_phase": "full"})]
    assert adjustment(memory) == 0


def test_size_rule_for_skipped_stops_still_applies(memory):
    memory._adaptive_rules = [rule({"sl_skip_rate_above": 0.1}, -10, "REDUCE_SIZE")]
    assert memory.get_position_size_modifier("NIFTY26000CE") <= 0.5


@pytest.mark.parametrize("action", ["PENALIZE", "BLOCK"])
def test_learned_rule_never_stops_a_signal(ml_env, memory, action):
    memory._adaptive_rules = [rule({"signal_confidence": "MEDIUM"}, -14, action)]
    ml_env.s.memory = memory
    ml_env.s.guardrails = None
    ml_env.s.process_signal(signal(side="BUY_CE", score=45, volatility_regime="NORMAL", adx=30))
    assert "EXECUTED" in [r[1] for r in signal_rows(ml_env.ml)]
    assert memory._adaptive_rules[0].hit_count > 0      # it matched, and only left a note
