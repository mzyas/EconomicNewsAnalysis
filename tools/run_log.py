"""Runtime JSONL logging and fetch-window checks."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Record types that share the run-log file but are not run entries. Readers
# that look for "the last run" must skip them: a checkpoint summary carries
# neither ``item_urls`` nor ``fetched_at``/``started_at``, so treating it as
# the last entry silently disables cross-run dedup and the fetch window.
AUXILIARY_RECORD_TYPES = frozenset({"stage_checkpoint_summary"})

# How many past successful deliveries contribute their ``item_urls`` to the
# cross-run dedup set. Aggregating several runs keeps dedup working even
# when an individual briefing sent only a subset of the fetched items.
DELIVERY_URL_HISTORY = 5


def append_log(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_entries(path: Path) -> list[dict[str, Any]]:
    """All run entries in file order, with auxiliary and corrupt lines filtered out."""
    if not path.exists():
        return []
    entries: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                logger.warning("skipping corrupt run-log line %d in %s: %s", lineno, path, exc)
                continue
            if not isinstance(entry, dict):
                logger.warning("skipping non-object run-log line %d in %s", lineno, path)
                continue
            if entry.get("record_type") in AUXILIARY_RECORD_TYPES:
                continue
            entries.append(entry)
    return entries


def read_last_entry(path: Path) -> dict[str, Any] | None:
    """The most recent run entry, skipping auxiliary records such as
    ``stage_checkpoint_summary`` lines appended after the main entry."""
    entries = read_entries(path)
    return entries[-1] if entries else None


def read_recent_delivery_urls(path: Path, limit: int = DELIVERY_URL_HISTORY) -> set[str]:
    """Aggregate ``item_urls`` from the most recent successful item deliveries.

    Only entries that actually emailed non-empty briefing items count: a
    ``trend`` run, a failed run, a ``failure_notification``, or an empty-news
    delivery must not overwrite or evict the record of what subscribers received.
    """
    urls: set[str] = set()
    deliveries = 0
    for entry in reversed(read_entries(path)):
        if deliveries >= limit:
            break
        if not entry.get("email_sent") or entry.get("mode") == "trend":
            continue
        if entry.get("delivery_kind") == "failure_notification":
            continue
        entry_urls = [str(url).strip() for url in entry.get("item_urls") or [] if str(url).strip()]
        if not entry_urls:
            continue
        deliveries += 1
        urls.update(entry_urls)
    return urls


def evaluate_fetch_window(
    path: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    last = read_last_entry(path)
    if last is None:
        return {
            "action": "fetch",
            "reason": "no fetch log found",
            "last_fetch": None,
        }
    value = last.get("fetched_at") or last.get("started_at")
    try:
        last_fetch = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return {
            "action": "fetch",
            "reason": "invalid date in log",
            "last_fetch": value,
        }
    if last_fetch.tzinfo is None:
        last_fetch = last_fetch.replace(tzinfo=timezone.utc)
    same_day = last_fetch.astimezone(now.tzinfo).date() == now.date()
    return {
        "action": "skip" if same_day else "fetch",
        "reason": "already fetched today" if same_day else "new calendar day",
        "last_fetch": last_fetch.isoformat(),
        "gap_hours": round((now - last_fetch).total_seconds() / 3600, 1),
    }
