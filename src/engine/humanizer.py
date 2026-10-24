"""Human emulation: spintax, template personalisation, Gaussian typing, responsive sleep."""
from __future__ import annotations

import random
import re
import threading
import time
from typing import Mapping, Optional

_SPIN_RE = re.compile(r"\{([^{}]*\|[^{}]*)\}")
_FIELD_RE = re.compile(r"\{([^{}|]+)\}")

MIN_KEY_DELAY = 0.025
MAX_KEY_DELAY = 0.095
_PAUSE_CHARS = ".,!?;:"


def spin(text: str, rng: Optional[random.Random] = None) -> str:
    """Resolve '{a|b|c}' groups, innermost first, so nesting works."""
    rng = rng or random
    while True:
        new = _SPIN_RE.sub(lambda m: rng.choice(m.group(1).split("|")), text)
        if new == text:
            return text
        text = new


def personalize(template: str, fields: Mapping[str, str]) -> str:
    """Replace '{Column}' placeholders (case-insensitive) with the row's values."""
    lookup = {k.strip().lower(): v for k, v in fields.items()}

    def repl(m: "re.Match[str]") -> str:
        key = m.group(1).strip().lower()
        if key in lookup:
            return re.sub(r"[{}|]", "", str(lookup[key]))
        return m.group(0)

    return _FIELD_RE.sub(repl, template)


def render_message(template: str, fields: Mapping[str, str], rng: Optional[random.Random] = None) -> str:
    # Personalise first so spintax may contain {Name}; then spin.
    return spin(personalize(template, fields), rng).strip()


def key_delay(rng: Optional[random.Random] = None) -> float:
    """Gaussian keystroke latency in seconds, clamped to 25-95 ms."""
    rng = rng or random
    ms = rng.gauss(60, 17)
    return min(MAX_KEY_DELAY, max(MIN_KEY_DELAY, ms / 1000.0))


def punctuation_pause(ch: str, rng: Optional[random.Random] = None) -> float:
    if ch in _PAUSE_CHARS:
        return (rng or random).uniform(0.12, 0.35)
    return 0.0


def responsive_sleep(seconds: float, stop_event: Optional[threading.Event] = None, tick: float = 0.25) -> bool:
    """Sleep in short slices so Stop reacts quickly. Returns False if interrupted."""
    end = time.monotonic() + max(0.0, seconds)
    while True:
        if stop_event is not None and stop_event.is_set():
            return False
        remaining = end - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(tick, remaining))


def type_like_human(page, text: str, stop_event: Optional[threading.Event] = None) -> bool:
    """Type char-by-char (never clipboard). Newlines become Shift+Enter so nothing sends early."""
    kb = page.keyboard
    for ch in text:
        if stop_event is not None and stop_event.is_set():
            return False
        if ch == "\r":
            continue
        if ch == "\n":
            kb.press("Shift+Enter")
        else:
            kb.type(ch)
        time.sleep(key_delay() + punctuation_pause(ch))
    return True
