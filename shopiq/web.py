"""Public read-only page for the ShopIQ watch, plus a background wake every few hours.

  python -m shopiq.web            # serves on $PORT (default 8000) and runs a wake every WAKE_EVERY_HOURS

The page only reads files the wake writes: state/wakes.jsonl, output/digests, output/alerts.log,
output/proposals. It never sends, buys or changes anything. Data is mock unless --source live is set.
Set SHOPIQ_HOME to a persistent folder on Render, so state survives restarts.
"""

from __future__ import annotations

import asyncio
import hmac
import html
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from shopiq.wake import ROOT, ensure_folders, run_wake
from shopiq.__main__ import build_source, render
from shopiq.orchestrator import Orchestrator
from shopiq.sources import SyntheticSource

HOME = Path(os.environ.get("SHOPIQ_HOME", ROOT))
WAKE_EVERY_HOURS = float(os.environ.get("WAKE_EVERY_HOURS", "3"))


def _tail(path: Path, n: int) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8").splitlines()[-n:]


def _latest_csv() -> Path | None:
    csvs = sorted((HOME / "inbox").glob("*.csv"), key=lambda p: p.stat().st_mtime)
    return csvs[-1] if csvs else None


def wake_once() -> str:
    csv_path = _latest_csv()
    if csv_path is None:
        return "no CSV in inbox/"
    source, guard = build_source("mock", 30)
    rec = run_wake(HOME, csv_path, source, guard)
    return f"wake {rec['wake']} stop={rec['stop_reason']} events_in={rec['events_in']}"


def _scheduler() -> None:
    while True:
        try:
            if (HOME / "control" / "PAUSE").exists():
                print("wake skipped: control/PAUSE is on", flush=True)
            else:
                print(wake_once(), flush=True)
        except Exception as exc:  # keep the page up even if one wake fails
            print(f"wake failed: {exc}", flush=True)
        time.sleep(WAKE_EVERY_HOURS * 3600)


def render_page() -> str:
    wakes = [json.loads(line) for line in _tail(HOME / "state" / "wakes.jsonl", 20) if line.strip()]
    digest_dir = HOME / "output" / "digests"
    digests = sorted(digest_dir.glob("*.md")) if digest_dir.exists() else []
    latest_digest = digests[-1].read_text(encoding="utf-8") if digests else "No digest yet."
    alerts = _tail(HOME / "output" / "alerts.log", 20)
    paused = (HOME / "control" / "PAUSE").exists()

    def row(r: dict) -> str:
        cells = [r.get("wake", ""), r.get("input", ""), r.get("runs", ""), r.get("events_in", ""),
                 r.get("duplicates", ""), r.get("quarantined", ""), r.get("proposed", ""),
                 r.get("escalated", ""), r.get("stop_reason", ""), r.get("credits", ""), "0.00"]
        return "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in cells) + "</tr>"

    rows = "".join(row(r) for r in wakes) or "<tr><td colspan='11'>No wakes yet.</td></tr>"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ShopIQ watch</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 0; background: #f7f7f8; color: #14161c; }}
header {{ background: #fff; border-bottom: 1px solid #e3e5ea; padding: 14px 24px; }}
main {{ max-width: 1100px; margin: 0 auto; padding: 24px; display: grid; gap: 18px; }}
.card {{ background: #fff; border: 1px solid #e3e5ea; border-radius: 10px; padding: 16px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid #e3e5ea; white-space: nowrap; }}
pre {{ white-space: pre-wrap; font-size: 13px; margin: 0; }}
.note {{ color: #6b7180; font-size: 13px; }}
</style></head>
<body>
<header><strong>ShopIQ watch</strong> <span class="note">· mock data · shadow mode: proposals only, nothing is bought or sent</span></header>
<main>
<section class="card"><p class="note">Status: {"PAUSED (control/PAUSE is on)" if paused else "running. A wake runs every %g hours." % WAKE_EVERY_HOURS}</p></section>
<section class="card"><h3>Wake log</h3><div style="overflow:auto"><table>
<thead><tr><th>Wake</th><th>Input</th><th>Runs</th><th>Events in</th><th>Duplicates</th><th>Quarantined</th><th>Proposed</th><th>Escalated</th><th>Stop</th><th>Credits</th><th>Model $</th></tr></thead>
<tbody>{rows}</tbody></table></div></section>
<section class="card"><h3>Latest digest</h3><pre>{html.escape(latest_digest)}</pre></section>
<section class="card"><h3>Alerts</h3><pre>{html.escape(chr(10).join(alerts) or "No alerts.")}</pre></section>
</main></body></html>"""


MAX_QUERY_CHARS = 100


def search_enabled() -> bool:
    return bool(os.environ.get("SEARCH_PASSWORD"))


def check_password(given: str) -> bool:
    """Constant-time compare. Search stays off entirely when SEARCH_PASSWORD is not set."""
    expected = os.environ.get("SEARCH_PASSWORD", "")
    return bool(expected) and hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def run_search(query: str, cap: float) -> str:
    """Full orchestration (research, price, quality, merge) on SYNTHETIC data only.

    Live ShopSavvy is deliberately not reachable from the public page.
    """
    report = asyncio.run(Orchestrator(SyntheticSource(), cap=cap).run(query))
    return render(report)


SEARCH_FORM = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ShopIQ search</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 0; background: #f7f7f8; color: #14161c; }}
header {{ background: #fff; border-bottom: 1px solid #e3e5ea; padding: 14px 24px; }}
main {{ max-width: 760px; margin: 0 auto; padding: 24px; display: grid; gap: 18px; }}
.card {{ background: #fff; border: 1px solid #e3e5ea; border-radius: 10px; padding: 16px; }}
label {{ display: block; font-size: 13px; margin: 10px 0 4px; }}
input {{ width: 100%; box-sizing: border-box; padding: 8px; font-size: 14px; }}
button {{ margin-top: 14px; padding: 9px 16px; font-size: 14px; }}
pre {{ white-space: pre-wrap; font-size: 13px; margin: 0; }}
.note {{ color: #6b7180; font-size: 13px; }}
</style></head>
<body>
<header><strong>ShopIQ search</strong> <span class="note">· synthetic data · search only, nothing is bought</span></header>
<main>
<section class="card">
<form method="post" action="/search">
<label for="q">What are you looking for?</label>
<input id="q" name="q" maxlength="{max_chars}" required value="{query}">
<label for="cap">Hard cap per item, USD (max 200)</label>
<input id="cap" name="cap" type="number" min="1" max="200" step="0.01" value="{cap}" required>
<label for="pw">Password</label>
<input id="pw" name="password" type="password" required>
<button type="submit">Search</button>
</form>
</section>
{result}
</main></body></html>"""


def render_search_page(query: str = "", cap: str = "200", result: str = "") -> str:
    block = f'<section class="card"><h3>Result</h3><pre>{html.escape(result)}</pre></section>' if result else ""
    return SEARCH_FORM.format(max_chars=MAX_QUERY_CHARS, query=html.escape(query),
                              cap=html.escape(cap), result=block)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (stdlib name)
        if self.path in ("/", "/index.html"):
            self._send(200, render_page().encode("utf-8"))
        elif self.path == "/search":
            if not search_enabled():
                self.send_error(404)
                return
            self._send(200, render_search_page().encode("utf-8"))
        else:
            self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/search" or not search_enabled():
            self.send_error(404)
            return
        length = min(int(self.headers.get("Content-Length", "0") or 0), 4096)
        form = parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"))
        query = form.get("q", [""])[0].strip()
        cap_text = form.get("cap", ["200"])[0].strip()
        password = form.get("password", [""])[0]

        if not check_password(password):
            self._send(403, render_search_page(query, cap_text, "Wrong password.").encode("utf-8"))
            return
        try:
            cap = float(cap_text)
        except ValueError:
            cap = -1
        if not query or len(query) > MAX_QUERY_CHARS or not (0 < cap <= 200):
            msg = f"Enter a search of 1 to {MAX_QUERY_CHARS} characters and a cap between 1 and 200 USD."
            self._send(400, render_search_page(query, cap_text, msg).encode("utf-8"))
            return
        result = run_search(query, cap)
        self._send(200, render_search_page(query, cap_text, result).encode("utf-8"))

    def log_message(self, fmt, *args):  # keep logs short; never logs request bodies
        print(fmt % args, flush=True)


def main() -> None:
    ensure_folders(HOME)
    threading.Thread(target=_scheduler, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    print(f"ShopIQ watch on port {port}, home {HOME}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
