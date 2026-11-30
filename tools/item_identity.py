"""Canonical item identity: URL normalization, title cleaning, item ids.

One algorithm is used everywhere an item id is generated (feed fetcher,
normalizer fallback, post-resolution dedup) so the same article keeps the
same id no matter which path it arrived by. Previously the fetcher used
``md5(title + link)[:12]`` while the normalizer fell back to
``sha256(f"{title}\\n{link}")[:16]``, and neither side normalized the URL
or title, so tracking parameters, trailing slashes and publisher
suffixes all produced spurious distinct ids.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Query parameters that identify the click, not the article.
TRACKING_PARAMETERS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "ref_src",
        "spm",
        "igshid",
    }
)
TRACKING_PREFIXES = ("utm_",)

# Publisher suffix Google News and aggregators append to headlines, e.g.
# "Fed holds rates - Reuters". Stripped for identity purposes only; the
# displayed title is unchanged.
_TITLE_SUFFIX_RE = re.compile(r"\s+[-–—]\s+[^\-–—|]{1,40}$")
_SENTENCE_PUNCTUATION = "。，．！？!?；;：:、,."


def normalize_url(url: str) -> str:
    """Canonical form of ``url`` for identity comparisons.

    Lowercases scheme/host, drops tracking query parameters and the
    fragment, and removes a trailing slash from the path. Non-URL values
    (ids, empty strings) pass through with only whitespace/slash cleanup
    so log keys recorded before this normalization still compare equal.
    """
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text.rstrip("/") if text != "/" else text
    if not parts.netloc:
        return text.rstrip("/") if text != "/" else text
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() not in TRACKING_PARAMETERS
            and not key.lower().startswith(TRACKING_PREFIXES)
        ]
    )
    path = parts.path
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def clean_title(title: str) -> str:
    """Title reduced for identity comparisons: whitespace collapsed and a
    trailing publisher suffix (``" - Reuters"``) removed when the remaining
    headline is still substantial."""
    text = re.sub(r"\s+", " ", str(title or "")).strip()
    match = _TITLE_SUFFIX_RE.search(text)
    if match:
        remainder = text[: match.start()].strip()
        candidate = text[match.start() :].lstrip(" -–—").strip()
        if (
            len(remainder) >= 10
            and candidate
            and len(candidate.split()) <= 5
            and not any(mark in candidate for mark in _SENTENCE_PUNCTUATION)
        ):
            text = remainder
    return text


def make_item_id(title: str, url: str) -> str:
    """The single item-id algorithm: sha256 over the cleaned title and the
    normalized URL, truncated to 16 hex chars (the normalizer's previous
    fallback format, so ids already stored in run logs keep their shape)."""
    basis = f"{clean_title(title).casefold()}\n{normalize_url(url)}"
    return hashlib.sha256(basis.encode()).hexdigest()[:16]
