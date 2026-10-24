"""Centralised WhatsApp Web selectors. Each key maps to an ordered list of fallbacks.

WhatsApp changes its DOM often; when something breaks, fix it here only.
"""
from __future__ import annotations

from typing import Dict, List, Optional

SELECTORS: Dict[str, List[str]] = {
    # Visible only once logged in.
    "chat_list": [
        "#pane-side",
        "div[aria-label='Chat list']",
        "[data-testid='chat-list']",
    ],
    "qr_code": [
        "canvas[aria-label*='QR' i]",
        "div[data-ref]",
        "[data-testid='qrcode']",
    ],
    # Message composer in an open chat.
    "composer": [
        "footer div[contenteditable='true'][role='textbox']",
        "div[contenteditable='true'][data-tab='10']",
        "footer div[contenteditable='true']",
    ],
    "attach_button": [
        "button[title='Attach']",
        "button[aria-label='Attach']",
        "[aria-label='Attach']",
        "button:has(span[data-icon='plus-rounded'])",
        "span[data-icon='plus-rounded']",
        "span[data-icon='clip']",
        "[data-testid='clip']",
        "span[data-icon='plus']",
        "span[data-icon='attach-menu-plus']",
        "div[aria-label='Attach']",
    ],
    # Items in the attach menu; clicking one opens the native file chooser.
    "menu_media": [
        "button[aria-label='Photos & videos']",
        "[aria-label='Photos & videos']",
        "button:has-text('Photos & videos')",
        "li:has-text('Photos & videos')",
    ],
    "menu_document": [
        "button[aria-label='Document']",
        "[aria-label='Document']",
        "button:has-text('Document')",
        "li:has-text('Document')",
    ],
    # Hidden <input type=file> nodes behind the attach menu.
    "file_input_media": [
        "input[type='file'][accept*='image']",
        "input[type='file'][accept*='video']",
    ],
    "file_input_document": [
        "input[type='file'][accept='*']",
        "input[type='file']:not([accept*='image'])",
    ],
    "caption_box": [
        "div[contenteditable='true'][aria-label='Type a message']",
        "[aria-label='Type a message']",
        "div[contenteditable='true'][aria-label*='caption' i]",
        "div[aria-placeholder*='caption' i]",
        "[data-testid='media-caption'] div[contenteditable='true']",
        "div[role='dialog'] div[contenteditable='true']",
    ],
    "send_button": [
        "[role='button'][aria-label^='Send']",
        "button[aria-label^='Send']",
        "[aria-label^='Send 1']",
        "div[role='button'][aria-label='Send']",
        "button[aria-label='Send']",
        "span[data-icon='send']",
        "[data-testid='send']",
    ],
    # Shown when the number is not on WhatsApp.
    "invalid_number": [
        "div[data-animate-modal-body='true']",
        "div[role='dialog']:has-text('invalid')",
        "div[role='dialog']:has-text('not on WhatsApp')",
        "div[role='dialog']:has-text('isn\\'t on WhatsApp')",
    ],
    "invalid_ok_button": [
        "div[role='dialog'] button",
        "div[data-animate-modal-popup='true'] button",
    ],
}


def candidates(key: str) -> List[str]:
    return SELECTORS[key]


def first_visible(page, key: str, timeout_ms: int = 5000) -> Optional[object]:
    """Return the first locator for `key` that becomes visible, else None."""
    per = max(250, timeout_ms // max(1, len(SELECTORS[key])))
    for sel in SELECTORS[key]:
        loc = page.locator(sel).first
        try:
            loc.wait_for(state="visible", timeout=per)
            return loc
        except Exception:
            continue
    return None


def first_attached(page, key: str, timeout_ms: int = 3000) -> Optional[object]:
    """Like first_visible but for hidden nodes (e.g. file inputs)."""
    per = max(250, timeout_ms // max(1, len(SELECTORS[key])))
    for sel in SELECTORS[key]:
        loc = page.locator(sel).last
        try:
            loc.wait_for(state="attached", timeout=per)
            return loc
        except Exception:
            continue
    return None
