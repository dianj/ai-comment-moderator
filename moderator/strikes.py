"""Repeat offenders: a rejected comment is not stored, it counts as a strike for the visitor.

A visitor is a keyed hash of the client IP (no login exists). Within STRIKE_WINDOW_H hours:
  1st rejection   the reason, as before
  2nd             "already rejected" (the same text, answered without calling the model) or "still not acceptable"
  3rd             the same, plus a warning that one more means a block
  4th             blocked for BLOCK_HOURS; further comments are refused before any check
Only REJECTED counts: a comment sent to review is stored for a moderator and is not a strike. A moderator can lift a
block (with a reason); that also starts the count again.
"""
import re
import time
import unicodedata
from datetime import UTC, datetime

from . import config

MESSAGES = {
    "en": {
        "repeat": "This comment was already rejected and will not be accepted.",
        "still": "Despite the changes, the comment is still not acceptable. {reason}",
        "warn": "One more rejected comment and you will be blocked from commenting for {hours} hours.",
        "blocked": "You are now blocked from commenting for {hours} hours.",
        "is_blocked": "You are blocked from commenting until {until}.",
    },
    "bg": {
        "repeat": "Този коментар вече беше отхвърлен и няма да бъде приет.",
        "still": "Въпреки промените коментарът все още е неприемлив. {reason}",
        "warn": "Още един отхвърлен коментар и ще бъдете блокирани за {hours} часа.",
        "blocked": "Блокирани сте и не можете да коментирате {hours} часа.",
        "is_blocked": "Блокирани сте и не можете да коментирате до {until}.",
    },
}


def now() -> int:
    """Seconds since the epoch; tests replace it to move time forward."""
    return int(time.time())


def window_start(at: int) -> int:
    return at - config.STRIKE_WINDOW_H * 3600


def format_time(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M UTC")


def text_key_source(content: str) -> str:
    """What makes two comments "the same": case, spacing and full-width forms do not count."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", content)).strip().casefold()


def message(strike: int, repeat: bool, reason: str, lang: str) -> str:
    m = MESSAGES[lang]
    if strike == 1:
        text = reason
    else:
        text = m["repeat"] if repeat else m["still"].format(reason=reason)
    if strike == config.BLOCK_AFTER_REJECTIONS - 1:
        text += " " + m["warn"].format(hours=config.BLOCK_HOURS)
    elif strike >= config.BLOCK_AFTER_REJECTIONS:
        text += " " + m["blocked"].format(hours=config.BLOCK_HOURS)
    return text


def blocked_message(until: int, lang: str) -> str:
    return MESSAGES[lang]["is_blocked"].format(until=format_time(until))
