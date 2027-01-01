"""Ready for real money? Checks the saved paper trades and writes a page.

    .venv/bin/python scripts/reality_check.py
"""
import sys
from datetime import date
from html import escape
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core.freeze_watch import gap_days  # noqa: E402
from core.reality_check import Report, run  # noqa: E402

OUT = ROOT / "reports" / "reality_check.html"


def rs(v: float) -> str:
    return f"{'-' if round(v) < 0 else ''}₹{abs(round(v)):,}"


def page(r: Report) -> str:
    steps = [("What the bot showed", r.total("shown")), ("Legal lot sizes", r.total("resize")),
             ("Brokerage and taxes", -r.total("charges")), ("Bid-ask spread on exits", -r.total("spread")),
             ("What real money would show", r.total("real"))]
    rows = "".join(f'<tr{" class=sum" if i in (0, 4) else ""}><td>{n}<td>{"+" if i in (1,2,3) and v > 0 else ""}{rs(v)}'
                   for i, (n, v) in enumerate(steps))
    checks = "".join(f'<li class="{ {True: "y", False: "n", None: "u"}[ok] }"><b>{escape(name)}</b><span>{escape(note)}</span>'
                     for name, ok, note in r.checks)
    group = lambda name: "".join(f"<tr><td>{escape(k)}<td>{rs(v)}" for k, v in r.by(name).items())
    trades = "".join(
        f'<tr><td>{t.id}<td>{escape(t.symbol)}<td class="{"" if t.lots_ok else "bad"}">{t.quantity}'
        f'<td>{rs(t.shown)}<td>{rs(-t.charges)}<td>{rs(-t.spread)}{"" if t.quoted else "*"}<td>{rs(t.real)}'
        for t in r.trades)
    failed = sum(ok is False for _, ok, _ in r.checks)
    return f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Omega: ready for real money?</title><style>
:root{{--bg:#fafaf7;--ink:#1d211f;--soft:#626a65;--line:#d9ddd6;--no:#a8261c;--yes:#1b6b45}}
@media(prefers-color-scheme:dark){{:root{{--bg:#151817;--ink:#e9ece8;--soft:#9ea8a1;--line:#343a36;--no:#ff9184;--yes:#76cf9f}}}}
body{{font:17px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--ink);max-width:760px;margin:0 auto;padding:40px 20px 80px}}
h1{{font-size:40px;line-height:1.1;letter-spacing:-.02em;margin:0 0 6px}}h2{{font-size:21px;margin:44px 0 8px}}p,span{{color:var(--soft)}}
table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}}td,th{{padding:9px 8px 9px 0;border-top:1px solid var(--line);text-align:left}}td:not(:first-child),th:not(:first-child){{text-align:right}}.all td:nth-child(2),.all th:nth-child(2){{text-align:left}}
.sum td{{font-weight:700;font-size:20px}}ul{{list-style:none;padding:0;margin:0}}li{{border-top:1px solid var(--line);padding:11px 0 11px 34px;position:relative}}li b,li span{{display:block}}
li:before{{position:absolute;left:4px;font-weight:700}}.y:before{{content:"✓";color:var(--yes)}}.n:before{{content:"✗";color:var(--no)}}.u:before{{content:"?"}}.bad{{color:var(--no);font-weight:700}}
.wrap{{overflow-x:auto}}.all{{font-size:14px;min-width:640px}}.two{{display:grid;grid-template-columns:1fr 1fr;gap:0 40px}}@media(max-width:560px){{.two{{grid-template-columns:1fr}}h1{{font-size:32px}}}}</style>
<h1>{"Ready for real money" if r.ready else "Not ready for real money"}</h1>
<p>{len(r.trades)} paper trades over {len(r.by("day"))} days. {f"{failed} of {len(r.checks)} checks fail." if failed else "No check fails."} Checked {date.today():%d %b %Y}.</p>
<h2>From paper to real</h2><table>{rows}</table>
<h2>Checks</h2><ul>{checks}</ul>
<div class="two"><div><h2>By type, real</h2><table>{group("kind")}</table></div><div><h2>By day, real</h2><table>{group("day")}</table></div></div>
<h2>Every trade</h2><p>Quantities in red would have been refused. * means no quote was near, so a typical spread is used.</p>
<div class="wrap"><table class="all"><tr><th>No.<th>Trade<th>Qty<th>Shown<th>Charges<th>Spread<th>Real{trades}</table></div></html>"""


def main() -> None:
    cfg = yaml.safe_load((ROOT / "config" / "instruments.yaml").read_text())
    cfg = cfg.get("instruments", cfg)
    lots = {k: cfg[k]["lot_size"] for k in ("NIFTY", "BANKNIFTY", "SENSEX")}
    r = run(ROOT / "data" / "omega.db", ROOT / "data" / "chain_history.db", lots, gap_days())
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(page(r))
    print("READY" if r.ready else "NOT READY", "for real money")
    print(f"Bot showed {rs(r.total('shown'))}. Real money would show {rs(r.total('real'))}")
    for name, ok, note in r.checks:
        print({True: "pass", False: "FAIL", None: "ask "}[ok], name, "-", note)
    print("Full page:", OUT)


if __name__ == "__main__":
    main()
