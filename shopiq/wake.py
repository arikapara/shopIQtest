"""Unattended watch wake: shadow mode, level 1 only.

Reads a CSV of watches from inbox/, runs the existing ShopIQ orchestrator once per row,
compares the result with state/seen.json and writes proposals and a digest to output/.
It never sends, buys, books, posts or notifies anyone. Code computes every number and rule.

  python -m shopiq.wake                                  # newest CSV in inbox/, mock data, free
  python -m shopiq.wake --input inbox/night1.csv
  python -m shopiq.wake --source live --max-credits 30   # ShopSavvy, uses your key and credits

CSV columns (header row required): query,cap_usd and optional deliver_within_days
Kill switch: create control/PAUSE. The wake stops before its next run.
Limits: at most MAX_RUNS orchestrator runs per wake; live credits capped by --max-credits.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import secrets
import sys
import time
from pathlib import Path
from typing import Any

from shopiq.cost import BudgetExceeded
from shopiq.models import Status
from shopiq.orchestrator import Orchestrator

ROOT = Path(__file__).resolve().parent.parent
MAX_RUNS = 3          # full runs of the system per wake
DROP_FRACTION = 0.05  # a price down by 5% or more is a change worth a proposal
PRICE_MAX_AGE_HOURS = 24  # rule kept for live data; the current source gives no price timestamp, so it is not checked
MAX_CAP_USD = 100_000  # sanity limit for a row; anything above is quarantined
FOLDERS = ("inbox", "state", "control", "nights", "output/proposals", "output/digests")


def ensure_folders(root: Path) -> None:
    for folder in FOLDERS:
        (root / folder).mkdir(parents=True, exist_ok=True)


def _load(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _save(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def event_id(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def read_rows(path: Path) -> tuple[list[tuple[str, float, int | None]], list[tuple[int, str]]]:
    """Return (valid watches as (query, cap, deliver_within_days), quarantined rows)."""
    good: list[tuple[str, float, int | None]] = []
    bad: list[tuple[int, str]] = []
    with path.open(newline="", encoding="utf-8") as f:
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            query = (row.get("query") or "").strip()
            try:
                cap = float(row.get("cap_usd") or "")
            except ValueError:
                cap = float("nan")
            raw_days = (row.get("deliver_within_days") or "").strip()
            days: int | None = None
            if raw_days:
                try:
                    days = int(raw_days)
                except ValueError:
                    days = -1
            if not query:
                bad.append((line_no, "query is empty"))
            elif not (0 < cap <= MAX_CAP_USD):  # also rejects NaN
                bad.append((line_no, f"cap_usd must be a number above 0 (got {row.get('cap_usd')!r})"))
            elif days is not None and days < 0:
                bad.append((line_no, f"deliver_within_days must be a whole number of days (got {raw_days!r})"))
            else:
                good.append((query, cap, days))
    return good, bad


def shipping_flag(offer, deliver_within_days: int | None) -> str:
    """Date rule: a flag for a human, never a rejection. Unknown shipping is flagged, not guessed."""
    if deliver_within_days is None:
        return "no deadline given; shipping not checked"
    if offer.shipping_days is None:
        return f"shipping time unknown; deadline {deliver_within_days} day(s): check by hand"
    if offer.shipping_days > deliver_within_days:
        return f"ships in {offer.shipping_days} day(s), deadline {deliver_within_days}: too late"
    return f"ships in {offer.shipping_days} day(s), within deadline {deliver_within_days}"


def _alert(root: Path, wake_id: str, message: str) -> None:
    with (root / "output" / "alerts.log").open("a", encoding="utf-8") as f:
        f.write(f"{wake_id}  {message}\n")


def run_wake(root: Path, input_path: Path, source: Any, guard: Any = None, sleep: Any = None) -> dict[str, Any]:
    ensure_folders(root)
    # Second-level time plus a random suffix, so two wakes in the same second never share an ID.
    wake_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    record: dict[str, Any] = {
        "wake": wake_id, "input": input_path.name, "events_in": 0, "duplicates": 0,
        "quarantined": 0, "proposed": 0, "escalated": 0, "runs": 0,
        "stop_reason": "completed", "credits": 0, "model_cost_usd": 0.0,
    }
    pause = root / "control" / "PAUSE"
    if pause.exists():
        record["stop_reason"] = "paused"
        _alert(root, wake_id, "PAUSED: control/PAUSE is on. Wake did not run.")
        _append_log(root, record)
        return record

    rows, bad = read_rows(input_path)
    record["quarantined"] = len(bad)
    for line_no, why in bad:
        _alert(root, wake_id, f"quarantined row {line_no}: {why}")

    seen: dict[str, dict[str, dict[str, Any]]] = _load(root / "state" / "seen.json", {})
    done: set[str] = set(_load(root / "state" / "events.json", []))
    today = time.strftime("%Y-%m-%d")
    new_events: list[dict[str, Any]] = []

    def add_event(key: str, event: dict[str, Any]) -> None:
        if key in done:
            record["duplicates"] += 1
            return
        done.add(key)
        record["events_in"] += 1
        new_events.append(event)

    for index, (query, cap, deliver_days) in enumerate(rows):
        if pause.exists():
            record["stop_reason"] = "paused"
            _alert(root, wake_id, "PAUSED: kill switch turned on during the wake. Stopped before next run.")
            break
        if index >= MAX_RUNS:
            record["stop_reason"] = "run_limit"
            _alert(root, wake_id, f"run limit {MAX_RUNS} reached; {len(rows) - MAX_RUNS} watch(es) not run")
            break
        try:
            report = asyncio.run(Orchestrator(source, cap=cap, sleep=sleep).run(query))
        except BudgetExceeded as exc:
            record["stop_reason"] = "credit_limit"
            _alert(root, wake_id, f"credit limit: {exc}")
            break
        record["runs"] += 1

        status = {res.agent: res.status for res in report.agent_results}
        for res in report.agent_results:
            if res.status == Status.ERROR:
                record["escalated"] += 1
                add_event(event_id(query, "escalated", res.agent, today),
                          {"kind": "escalated", "query": query, "detail": f"{res.agent} failed: {'; '.join(res.notes)}"})

        if any(res.status == Status.ERROR for res in report.agent_results):
            continue  # data is incomplete this run: keep the last good state, do not report "no longer fits"

        current: dict[str, dict[str, Any]] = {}
        for r in report.reports:
            offer = r.price_best
            if offer is not None:
                current[r.product.id] = {"name": r.product.name, "price": offer.price,
                                         "merchant": offer.merchant, "cap_usd": cap,
                                         "shipping": shipping_flag(offer, deliver_days)}
        previous = seen.get(query, {})

        for pid, now in current.items():
            if pid not in previous:
                kind = "new_fit"
            elif now["price"] <= previous[pid]["price"] * (1 - DROP_FRACTION):
                kind = "price_drop"
            else:
                record["duplicates"] += 1  # already known, nothing changed enough to report
                continue
            add_event(event_id(query, kind, pid, now["price"]),
                      {"kind": kind, "query": query, "product_id": pid, **now,
                       "was_price": previous.get(pid, {}).get("price"),
                       "price_age": "not checked: source gives no price timestamp"})
        for pid, old in previous.items():
            if pid not in current:
                add_event(event_id(query, "no_longer_fits", pid, today),
                          {"kind": "no_longer_fits", "query": query, "product_id": pid,
                           "name": old["name"], "was_price": old["price"]})
        seen[query] = current

    # Shadow mode: every entry is a proposal. Nothing is sent, bought, booked or posted.
    proposals = []
    for event in new_events:
        if event["kind"] in ("new_fit", "price_drop"):
            proposals.append({"level": 1, "status": "proposed", "action": "review_offer", **event})
        elif event["kind"] == "no_longer_fits":
            proposals.append({"level": 1, "status": "proposed", "action": "note_only", **event})
        else:
            proposals.append({"level": 1, "status": "escalated", "action": "check_source", **event})
    record["proposed"] = sum(1 for p in proposals if p["status"] == "proposed")

    if proposals:
        _save(root / "output" / "proposals" / f"{wake_id}.json", proposals)
        _write_digest(root / "output" / "digests" / f"{wake_id}.md", wake_id, input_path.name, proposals)
    if guard is not None:
        record["credits"] = guard.spent
    _save(root / "state" / "seen.json", seen)
    _save(root / "state" / "events.json", sorted(done))
    _append_log(root, record)
    return record


def _write_digest(path: Path, wake_id: str, input_name: str, proposals: list[dict[str, Any]]) -> None:
    lines = [f"# ShopIQ digest {wake_id}", f"Input: {input_name}", "Shadow mode: proposals only, nothing was sent or bought.", ""]
    for p in proposals:
        if p["kind"] in ("new_fit", "price_drop"):
            was = f" (was {p['was_price']:.2f})" if p["kind"] == "price_drop" else ""
            lines.append(f"- [{p['kind']}] {p['name']} at {p['price']:.2f} USD from {p['merchant']}{was}, "
                         f"cap {p['cap_usd']:.0f} USD. Query: {p['query']}")
            lines.append(f"    shipping: {p['shipping']}")
            lines.append(f"    price age: {p['price_age']}")
        elif p["kind"] == "no_longer_fits":
            lines.append(f"- [no_longer_fits] {p['name']} (was {p['was_price']:.2f} USD). Query: {p['query']}")
        else:
            lines.append(f"- [escalated] {p['detail']}. Query: {p['query']}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _append_log(root: Path, record: dict[str, Any]) -> None:
    with (root / "state" / "wakes.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


def main(argv: list[str] | None = None) -> None:
    from shopiq.__main__ import build_source  # reuse the same source and credit guard as the CLI

    parser = argparse.ArgumentParser(prog="shopiq.wake", description="ShopIQ unattended watch wake (shadow mode)")
    parser.add_argument("--input", type=Path, default=None, help="CSV with query,cap_usd (default: newest in inbox/)")
    parser.add_argument("--source", choices=["mock", "live"], default="mock")
    parser.add_argument("--max-credits", type=int, default=30, help="live only: credit limit for this wake")
    parser.add_argument("--root", type=Path, default=ROOT, help="project folder holding inbox/, state/, control/")
    args = parser.parse_args(argv)

    ensure_folders(args.root)
    input_path = args.input
    if input_path is None:
        csvs = sorted((args.root / "inbox").glob("*.csv"), key=lambda p: p.stat().st_mtime)
        if not csvs:
            sys.exit("No CSV in inbox/. Copy a night file there first.")
        input_path = csvs[-1]

    source, guard = build_source(args.source, args.max_credits)
    record = run_wake(args.root, input_path, source, guard)
    print(f"Wake {record['wake']} input={record['input']} runs={record['runs']} "
          f"events_in={record['events_in']} duplicates={record['duplicates']} "
          f"quarantined={record['quarantined']} proposed={record['proposed']} "
          f"escalated={record['escalated']} stop={record['stop_reason']} "
          f"credits={record['credits']} model_cost_usd={record['model_cost_usd']:.2f}")


if __name__ == "__main__":
    main()
