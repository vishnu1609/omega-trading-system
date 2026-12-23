"""
SQLite-backed ML buffer — durable signal + trade storage with counterfactual logging.

Replaces the JSON trade_buffer.json that lost data on crashes and only stored
executed trades (selective-label bias). Now stores:
  1. Every signal (executed AND blocked) with features
  2. Trade outcomes linked back to signals
  3. Counterfactual outcomes for blocked signals (what WOULD have happened)

Schema designed for fast LightGBM training queries.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path

from ml.features import FEATURE_NAMES, side_direction

log = logging.getLogger(__name__)

DB_DIR = Path(__file__).parent.parent / "data" / "ml"
DB_PATH = DB_DIR / "omega_ml.db"


class MLBuffer:
    """SQLite-backed ML training buffer."""

    def __init__(self, db_path: Path | None = None):
        self._db_path = db_path or DB_PATH
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._create_tables()
        log.info("MLBuffer opened: %s (%d signals, %d trades)",
                 self._db_path, self.signal_count(), self.trade_count())

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                score REAL DEFAULT 0,
                confidence TEXT DEFAULT 'LOW',
                regime TEXT DEFAULT 'NORMAL',
                status TEXT NOT NULL,  -- EXECUTED, BLOCKED_SCORE, BLOCKED_CHOPPY, etc.
                features TEXT,         -- JSON array of feature values
                feature_names TEXT,    -- JSON array of feature names (for schema evolution)
                adx REAL DEFAULT 0,
                rsi REAL DEFAULT 50,
                choppiness REAL DEFAULT 50,
                atr_pct REAL DEFAULT 0,
                bb_position REAL DEFAULT 0.5,
                volume_ratio REAL DEFAULT 1.0,
                -- Outcome (filled later for EXECUTED signals, counterfactual for BLOCKED)
                outcome TEXT,          -- WIN, LOSS, PENDING, COUNTERFACTUAL_WIN, COUNTERFACTUAL_LOSS
                pnl REAL DEFAULT 0,
                r_multiple REAL DEFAULT 0,
                exit_reason TEXT,
                hold_seconds REAL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id INTEGER REFERENCES signals(id),
                timestamp REAL NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                entry_price REAL NOT NULL,
                exit_price REAL DEFAULT 0,
                pnl REAL DEFAULT 0,
                is_win INTEGER DEFAULT 0,
                regime TEXT DEFAULT 'NORMAL',
                features TEXT,
                exit_reason TEXT,
                hold_seconds REAL DEFAULT 0,
                r_multiple REAL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_signals_ts ON signals(timestamp);
            CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);
            CREATE INDEX IF NOT EXISTS idx_signals_outcome ON signals(outcome);
            CREATE INDEX IF NOT EXISTS idx_trades_ts ON trades(timestamp);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        columns = {r[1] for r in self._conn.execute("PRAGMA table_info(signals)")}
        # Advice given when the signal fired: our own model's, then Muse's
        for name, kind in (("p_win", "REAL"), ("ml_approved", "REAL"),
                           ("muse_p_win", "REAL"), ("muse_approved", "REAL"), ("muse_reason", "TEXT")):
            if name not in columns:
                self._conn.execute(f"ALTER TABLE signals ADD COLUMN {name} {kind}")
        self._conn.commit()

    def get_meta(self, key: str, default=None):
        row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key: str, value) -> None:
        self._conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))
        self._conn.commit()

    def log_signal(
        self,
        symbol: str,
        side: str,
        score: float,
        confidence: str,
        regime: str,
        status: str,
        features: list[float] | None = None,
        feature_names: list[str] | None = None,
        adx: float = 0,
        rsi: float = 50,
        choppiness: float = 50,
        atr_pct: float = 0,
        bb_position: float = 0.5,
        volume_ratio: float = 1.0,
        p_win: float | None = None,
        ml_approved: bool | None = None,
        timestamp: float | None = None,
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO signals
               (timestamp, symbol, side, score, confidence, regime, status,
                features, feature_names, adx, rsi, choppiness, atr_pct,
                bb_position, volume_ratio, outcome, p_win, ml_approved)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                timestamp or time.time(), symbol, side, score, confidence, regime, status,
                json.dumps(features) if features else None,
                json.dumps(feature_names) if feature_names else None,
                adx, rsi, choppiness, atr_pct, bb_position, volume_ratio,
                "PENDING" if status == "EXECUTED" else None,
                p_win, None if ml_approved is None else int(ml_approved),
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    def log_trade(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        regime: str,
        features: list[float] | None = None,
        signal_id: int | None = None,
        timestamp: float | None = None,
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO trades
               (signal_id, timestamp, symbol, direction, entry_price, regime, features)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                signal_id, timestamp or time.time(), symbol, direction, entry_price,
                regime, json.dumps(features) if features else None,
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    def close_trade(
        self,
        trade_id: int,
        exit_price: float,
        pnl: float,
        is_win: bool,
        exit_reason: str = "",
        hold_seconds: float = 0,
        r_multiple: float = 0,
    ) -> None:
        self._conn.execute(
            """UPDATE trades SET
               exit_price=?, pnl=?, is_win=?, exit_reason=?,
               hold_seconds=?, r_multiple=?
               WHERE id=?""",
            (exit_price, pnl, int(is_win), exit_reason, hold_seconds, r_multiple, trade_id),
        )
        # Also update the linked signal's outcome
        row = self._conn.execute(
            "SELECT signal_id FROM trades WHERE id=?", (trade_id,)
        ).fetchone()
        if row and row[0]:
            # A straddle has one signal and two legs, so judge it on their total
            pnl, r_multiple = self._conn.execute(
                "SELECT SUM(pnl), AVG(r_multiple) FROM trades WHERE signal_id=? AND exit_reason IS NOT NULL",
                (row[0],)).fetchone()
            outcome = "WIN" if pnl > 0 else "LOSS"
            self._conn.execute(
                "UPDATE signals SET outcome=?, pnl=?, r_multiple=?, exit_reason=?, hold_seconds=? WHERE id=?",
                (outcome, pnl, r_multiple, exit_reason, hold_seconds, row[0]),
            )
        self._conn.commit()

    def log_counterfactual(self, signal_id: int, would_have_won: bool, r_multiple: float) -> None:
        """Label a skipped signal with what the index did next."""
        self._conn.execute(
            "UPDATE signals SET outcome=?, pnl=0, r_multiple=?, exit_reason='INDEX_MOVE' WHERE id=?",
            ("COUNTERFACTUAL_WIN" if would_have_won else "COUNTERFACTUAL_LOSS",
             r_multiple, signal_id))
        self._conn.commit()

    def signal_features(self, signal_id: int | None) -> list[float] | None:
        row = self._conn.execute(
            "SELECT features FROM signals WHERE id=?", (signal_id,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def get_unlabelled_signals(self) -> list[dict]:
        """Skipped option buys with no price-based label.

        Labels without INDEX_MOVE were guessed from the score by older versions,
        so they count as unlabelled.
        """
        rows = self._conn.execute(
            """SELECT id, symbol, side, timestamp, features, feature_names FROM signals
               WHERE status != 'EXECUTED' AND side LIKE 'BUY%' AND features IS NOT NULL
               AND exit_reason IS NOT 'INDEX_MOVE'
               ORDER BY timestamp DESC LIMIT 500""").fetchall()
        return [{"id": r[0], "symbol": r[1], "side": r[2], "timestamp": r[3],
                 "features": self._feature_dict(r[4], r[5])} for r in rows]

    @staticmethod
    def _feature_dict(features: str, names: str | None) -> dict[str, float]:
        return dict(zip(json.loads(names) if names else FEATURE_NAMES, json.loads(features)))

    def training_rows(self) -> list[dict]:
        """Labelled signals, oldest first.

        Real trades closed within a minute are left out: they were shut by an
        entry-time rule, so the result says nothing about the signal.
        """
        rows = self._conn.execute(
            """SELECT timestamp, side, features, feature_names, outcome, hold_seconds, status
               FROM signals
               WHERE features IS NOT NULL AND (
                 (status = 'EXECUTED' AND outcome IN ('WIN', 'LOSS') AND hold_seconds >= 60)
                 OR (exit_reason = 'INDEX_MOVE' AND outcome LIKE 'COUNTERFACTUAL%'))
               ORDER BY timestamp DESC LIMIT 3000""").fetchall()
        return [{"start": r[0], "end": r[0] + max(r[5] or 0, 2700), "side": r[1],
                 "features": self._feature_dict(r[2], r[3]),
                 "won": int(r[4] in ("WIN", "COUNTERFACTUAL_WIN")),
                 "real": r[6] == "EXECUTED"}
                for r in reversed(rows) if side_direction(r[1])]

    def log_muse(self, signal_id: int, approved: bool, p_win: float, reason: str) -> None:
        """Save Muse's opinion. Runs on its own thread, so it uses its own connection."""
        conn = sqlite3.connect(str(self._db_path), timeout=10)
        try:
            with conn:
                conn.execute("UPDATE signals SET muse_approved=?, muse_p_win=?, muse_reason=? WHERE id=?",
                             (int(approved), p_win, reason, signal_id))
        finally:
            conn.close()

    def last_muse(self) -> dict | None:
        row = self._conn.execute(
            """SELECT timestamp, symbol, side, muse_approved, muse_p_win, muse_reason FROM signals
               WHERE muse_approved IS NOT NULL ORDER BY id DESC LIMIT 1""").fetchone()
        return row and {"time": row[0], "symbol": row[1], "side": row[2], "take": bool(row[3]),
                        "p_win": row[4], "reason": row[5]}

    def shadow_stats(self, column: str = "ml_approved") -> dict:
        """How a model's advice compares with results on trades taken since."""
        assert column in ("ml_approved", "muse_approved")
        rows = self._conn.execute(
            f"""SELECT {column}, COUNT(*), SUM(outcome = 'WIN'), SUM(pnl) FROM signals
               WHERE status = 'EXECUTED' AND outcome IN ('WIN', 'LOSS') AND {column} IS NOT NULL
               GROUP BY {column}""").fetchall()
        groups = {bool(r[0]): {"trades": r[1], "wins": r[2], "pnl": round(r[3], 2)} for r in rows}
        empty = {"trades": 0, "wins": 0, "pnl": 0}
        return {"approved": groups.get(True, empty), "advised_skip": groups.get(False, empty)}

    def get_trade_stats(self, direction: str | None = None) -> dict:
        row = self._conn.execute("""
            SELECT COUNT(*), SUM(is_win = 1), SUM(is_win = 0), SUM(pnl),
                   AVG(CASE WHEN is_win = 1 THEN pnl END),
                   AVG(CASE WHEN is_win = 0 THEN pnl END)
            FROM trades WHERE exit_reason IS NOT NULL AND (? IS NULL OR direction = ?)
        """, (direction, direction)).fetchone()
        total = row[0] or 0
        return {
            "total": total,
            "wins": row[1] or 0,
            "losses": row[2] or 0,
            "win_rate": round((row[1] or 0) / total * 100, 1) if total else 0,
            "total_pnl": round(row[3] or 0, 2),
            "avg_win": round(row[4] or 0, 2),
            "avg_loss": round(row[5] or 0, 2),
        }

    def signal_count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]

    def trade_count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]

    def recent_win_rate(self, n: int = 30) -> float:
        rows = self._conn.execute(
            "SELECT is_win FROM trades WHERE exit_reason IS NOT NULL ORDER BY timestamp DESC LIMIT ?",
            (n,),
        ).fetchall()
        if not rows:
            return 0.5
        return sum(r[0] for r in rows) / len(rows)

    def migrate_from_json(self, json_path: Path) -> int:
        """Import trades from the old JSON buffer."""
        if not json_path.exists():
            return 0
        try:
            trades = json.loads(json_path.read_text())
        except (json.JSONDecodeError, KeyError):
            return 0

        count = 0
        for t in trades:
            features = t.get("features")
            is_win = t.get("is_win", False)
            pnl = t.get("pnl", 0)
            symbol = t.get("symbol", "UNKNOWN")
            regime = t.get("regime", "NORMAL")
            ts = t.get("timestamp", time.time())

            sig_id = self._conn.execute(
                """INSERT INTO signals
                   (timestamp, symbol, side, score, confidence, regime, status,
                    features, outcome, pnl)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (ts, symbol, "UNKNOWN", 0, "UNKNOWN", regime, "MIGRATED",
                 json.dumps(features) if features else None,
                 "WIN" if is_win else "LOSS", pnl),
            ).lastrowid

            self._conn.execute(
                """INSERT INTO trades
                   (signal_id, timestamp, symbol, direction, entry_price, pnl,
                    is_win, regime, features)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (sig_id, ts, symbol, "LONG", 0, pnl, int(is_win), regime,
                 json.dumps(features) if features else None),
            )
            count += 1

        self._conn.commit()
        log.info("Migrated %d trades from JSON buffer", count)
        return count

    def close(self) -> None:
        self._conn.close()
