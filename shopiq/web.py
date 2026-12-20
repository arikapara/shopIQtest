"""Public read-only page for the ShopIQ watch, plus a background wake every few hours.

  python -m shopiq.web            # serves on $PORT (default 8000) and runs a wake every WAKE_EVERY_HOURS

The page only reads files the wake writes: state/wakes.jsonl, output/digests, output/alerts.log,
output/proposals. It never sends, buys or changes anything. Data is mock unless --source live is set.
Set SHOPIQ_HOME to a persistent folder on Render, so state survives restarts.
"""

from __future__ import annotations

import html
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from shopiq.wake import ROOT, ensure_folders, run_wake
from shopiq.__main__ import build_source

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


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (stdlib name)
        if self.path not in ("/", "/index.html"):
            self.send_error(404)
            return
        body = render_page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # keep logs short
        print(fmt % args, flush=True)


def main() -> None:
    ensure_folders(HOME)
    threading.Thread(target=_scheduler, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    print(f"ShopIQ watch on port {port}, home {HOME}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
