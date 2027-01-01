"""Fill data/experience.db with the five-year replay in data/research. Safe to run again: known trades are kept."""
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from core.experience import DB_PATH, add_cases, features  # noqa: E402

D = ROOT / "data" / "research"
signals = {}
for name in ("sig1_0.pkl", "sig1_2.pkl"):
    for s in pickle.loads((D / name).read_bytes()):
        for minute, x in s[1]:
            signals[s[0], minute, x["symbol"], x["side"]] = x
rows = []
for name in ("res5s_a.pkl", "res5s_b.pkl"):
    for _, trades in pickle.loads((D / name).read_bytes()):
        for day, symbol, qty, entry, _exit, net, when, _hold, _why, (index, side, _score, _conf, _kind, minute) in trades:
            rows.append(("past", day.isoformat(), when, symbol, features(signals[day, minute, index, side], minute),
                         net / (qty * entry), net))
add_cases(DB_PATH, rows)
print(f"{len(rows)} replayed trades offered to memory")
