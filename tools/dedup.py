"""Cross-run deduplication against the delivery history in the run log.

Shared by the briefing node (which filters previously sent items out
before composing the briefing body) and the delivery node (whose final
check stays as a backstop), so both compare items against the same
aggregated history under the same per-item log key.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .item_identity import normalize_url
from .run_log import read_recent_delivery_urls

logger = logging.getLogger(__name__)


def item_log_key(item: dict[str, Any]) -> str:
    """The identity under which an item is recorded in the run log,
    normalized so tracking parameters or a trailing slash added by one
    run do not defeat the cross-run comparison."""
    return normalize_url(str(item.get("url") or item.get("link") or item.get("id") or ""))


def delivered_url_set(config: dict[str, Any]) -> set[str]:
    """Normalized ``item_urls`` aggregated from recent successful deliveries.

    Fail-open: a missing or unreadable log yields an empty set, which
    callers treat as "no delivery history" — cross-run dedup must never
    take down briefing generation or delivery.
    """
    log_path = config.get("log_path")
    if not log_path:
        return set()
    try:
        return {normalize_url(url) for url in read_recent_delivery_urls(Path(log_path))}
    except (OSError, ValueError) as exc:
        logger.warning("cross-run dedup history unreadable (%s); keeping all items", exc)
        return set()


def filter_previously_delivered(
    items: list[dict[str, Any]], config: dict[str, Any], mode: str
) -> tuple[list[dict[str, Any]], int]:
    """Split off items that a recent successful delivery already sent.

    Returns ``(kept_items, removed_count)`` using the same aggregated
    delivery history and the same per-item log key as the delivery node's
    final check. The briefing node applies this before composing the
    briefing body so previously sent items never enter the report at all.

    Fail-open: a missing or unreadable log keeps every item — cross-run
    dedup must never take down briefing generation.
    """
    if not items or mode in {"trend", "fetch", "analyze"}:
        return list(items), 0
    prev_urls = delivered_url_set(config)
    if not prev_urls:
        return list(items), 0
    kept = [item for item in items if item_log_key(item) not in prev_urls]
    return kept, len(items) - len(kept)
