"""Playwright persistent session + zero-reload SPA campaign loop.

Anti-ban rule: web.whatsapp.com is loaded exactly once. Chats are switched by clicking an
injected <a href=".../send?phone=..."> so WhatsApp's own router handles it without a reload.
"""
from __future__ import annotations

import random
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from src.engine import selectors as sel
from src.engine.humanizer import render_message, responsive_sleep, type_like_human
from src.utils.excel_io import (
    VIDEO_IMAGE_EXTS,
    Lead,
    ResultWriter,
    read_leads,
    resolve_attachment,
)
from src.utils.logger import APP_DIR, LOG_DIR, get_logger

WA_URL = "https://web.whatsapp.com"
SEND_URL = WA_URL + "/send?phone={phone}"

# Injected into the live page; clicking it triggers WhatsApp's in-app navigation (no reload).
_SPA_CLICK_JS = """
(url) => {
  const a = document.createElement('a');
  a.href = url;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  setTimeout(() => a.remove(), 500);
}
"""

_INVALID_RE = re.compile(r"invalid|not on whatsapp|isn.t on whatsapp|not registered|not a whatsapp", re.I)

# Marks composers present before a chat switch so we never type into the previous chat.
_MARK_OLD_JS = """
() => document.querySelectorAll("footer div[contenteditable='true']").forEach(e => e.setAttribute('data-relive-old', '1'))
"""
_DIALOG_TEXT_JS = """
() => {
  for (const d of document.querySelectorAll("[role='dialog'], [data-animate-modal-body='true']")) {
    const r = d.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) return (d.innerText || '').trim();
  }
  return '';
}
"""
# Attribute names only (no chat text) so the log can show which controls exist.
_CONTROLS_JS = """
() => [...document.querySelectorAll('[aria-label], [data-icon], [role=button], input[type=file]')]
  .map(e => [e.tagName.toLowerCase(), e.getAttribute('aria-label') || '', e.getAttribute('data-icon') || '', e.getAttribute('accept') || ''].join('|'))
  .filter((v, i, a) => a.indexOf(v) === i).slice(0, 80)
"""

SKIP_STATUSES = {"sent", "sent (media)"}


@dataclass
class CampaignConfig:
    excel_path: str
    default_country_code: str = "91"
    default_message: str = ""
    attachment: str = ""  # one file sent to every lead, chosen in the dashboard
    min_delay: float = 20.0
    max_delay: float = 45.0
    batch_size: int = 20
    batch_break_min: float = 120.0
    batch_break_max: float = 300.0
    max_messages: int = 0  # 0 = unlimited
    login_timeout: float = 180.0
    resume: bool = True


class CampaignWorker:
    """Runs a campaign on a background thread. All state changes are thread-safe events."""

    def __init__(
        self,
        config: CampaignConfig,
        on_progress: Optional[Callable[[int, int], None]] = None,
        on_finished: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.on_progress = on_progress or (lambda done, total: None)
        self.on_finished = on_finished or (lambda summary: None)
        self.log = get_logger()
        self.stop_event = threading.Event()
        self._run_event = threading.Event()
        self._run_event.set()
        self._thread: Optional[threading.Thread] = None

    # ---- controls (called from the GUI thread) ----
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="campaign", daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self._run_event.clear()
        self.log.info("Paused.")

    def resume(self) -> None:
        self._run_event.set()
        self.log.info("Resumed.")

    def stop(self) -> None:
        self.stop_event.set()
        self._run_event.set()  # release a paused loop so it can exit
        self.log.info("Stopping after the current step...")

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ---- internals ----
    def _run(self) -> None:
        summary = "Finished."
        try:
            summary = self._campaign()
        except Exception as exc:  # surface everything to the log, never crash the GUI
            self.log.exception("Campaign crashed: %s", exc)
            summary = f"Stopped on error: {exc}"
        finally:
            self.on_finished(summary)

    def _launch(self, pw):
        profile = APP_DIR / "browser_profile"
        profile.mkdir(parents=True, exist_ok=True)
        last_err: Optional[Exception] = None
        for channel in ("chrome", "msedge"):
            try:
                ctx = pw.chromium.launch_persistent_context(
                    str(profile),
                    channel=channel,
                    headless=False,
                    no_viewport=True,
                    args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                )
                self.log.info("Opened %s.", "Google Chrome" if channel == "chrome" else "Microsoft Edge")
                return ctx
            except Exception as exc:
                last_err = exc
                self.log.warning("Could not open %s (%s).", channel, str(exc).splitlines()[0])
        raise RuntimeError(
            "Neither Google Chrome nor Microsoft Edge could be opened. Please install Chrome."
        ) from last_err

    def _campaign(self) -> str:
        from playwright.sync_api import sync_playwright

        cfg = self.config
        leads, warnings = read_leads(cfg.excel_path, cfg.default_country_code)
        for w in warnings:
            self.log.warning(w)
        if cfg.resume:
            leads = [l for l in leads if l.status.lower() not in SKIP_STATUSES]
        if cfg.max_messages > 0:
            leads = leads[: cfg.max_messages]
        if not leads:
            return "No leads to process."
        self.log.info("%d lead(s) queued.", len(leads))

        base_dir = Path(cfg.excel_path).resolve().parent
        writer = ResultWriter(cfg.excel_path)
        sent = failed = 0

        with sync_playwright() as pw:
            ctx = self._launch(pw)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(WA_URL)  # the ONLY navigation of the whole run
                if not self._wait_for_login(page):
                    return "Login not completed."

                since_break = 0
                for i, lead in enumerate(leads, 1):
                    if not self._checkpoint():
                        break
                    status = self._process_lead(page, lead, base_dir)
                    ok = status.startswith("Sent")
                    sent += ok
                    failed += not ok
                    try:
                        writer.write(lead.excel_row, status)
                    except PermissionError as exc:
                        self.log.error("Could not save result: %s", exc)
                    if writer.fallback_used:
                        self.log.warning("Excel is locked; saving progress to %s", writer.target.name)
                    self.on_progress(i, len(leads))
                    since_break += 1

                    if i == len(leads) or self.stop_event.is_set():
                        continue
                    if cfg.batch_size > 0 and since_break >= cfg.batch_size:
                        since_break = 0
                        pause = random.uniform(cfg.batch_break_min, cfg.batch_break_max)
                        self.log.info("Batch break: resting %.0f s.", pause)
                    else:
                        pause = random.uniform(cfg.min_delay, max(cfg.min_delay, cfg.max_delay))
                        self.log.info("Waiting %.0f s before next contact.", pause)
                    if not self._interruptible_sleep(pause):
                        break
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
        state = "Stopped" if self.stop_event.is_set() else "Done"
        return f"{state}. Sent: {sent}, Failed/skipped: {failed}."

    def _checkpoint(self) -> bool:
        """Block while paused; return False if Stop was requested."""
        while not self._run_event.wait(0.25):
            if self.stop_event.is_set():
                return False
        return not self.stop_event.is_set()

    def _interruptible_sleep(self, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not self._checkpoint():
                return False
            if not responsive_sleep(min(1.0, end - time.monotonic()), self.stop_event):
                return False
        return True

    def _wait_for_login(self, page) -> bool:
        self.log.info("Waiting for WhatsApp Web. Scan the QR code with your phone if shown...")
        deadline = time.monotonic() + self.config.login_timeout
        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                return False
            if sel.first_visible(page, "chat_list", timeout_ms=1500):
                self.log.info("Logged in.")
                responsive_sleep(random.uniform(2, 4), self.stop_event)
                return True
        self.log.error("Login timed out.")
        return False

    # ---- per-contact ----
    def _open_chat(self, page, phone: str) -> str:
        """Switch chats without reloading. Returns 'ok', 'invalid' or 'timeout'."""
        page.evaluate(_MARK_OLD_JS)
        page.evaluate(_SPA_CLICK_JS, SEND_URL.format(phone=phone))
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                return "timeout"
            text = page.evaluate(_DIALOG_TEXT_JS)
            if text:
                if _INVALID_RE.search(text):
                    self._dismiss_dialog(page)
                    return "invalid"
                if "starting chat" not in text.lower():
                    self.log.warning("WhatsApp popup: %s", " ".join(text.split())[:160])
                    self._dismiss_dialog(page)
            # Only a composer that was NOT there before the click means the new chat is open.
            fresh = page.locator("footer div[contenteditable='true']:not([data-relive-old])").first
            try:
                if fresh.is_visible():
                    return "ok"
            except Exception:
                pass
            time.sleep(0.4)
        return "timeout"

    def _dismiss_dialog(self, page) -> None:
        btn = sel.first_visible(page, "invalid_ok_button", timeout_ms=1500)
        try:
            if btn:
                btn.click()
            else:
                page.keyboard.press("Escape")
        except Exception:
            pass

    def _fail(self, page, reason: str) -> bool:
        """Log why a step failed and save a screenshot + control list for debugging."""
        self.log.error("Step failed: %s", reason)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            shot = LOG_DIR / f"fail_{int(time.time())}.png"
            page.screenshot(path=str(shot))
            self.log.error("Screenshot saved: %s", shot)
            self.log.info("Controls on page: %s", "; ".join(page.evaluate(_CONTROLS_JS)))
        except Exception:
            pass
        self._reset_ui(page)
        return False

    def _reset_ui(self, page) -> None:
        """Close any leftover menu or preview so the next contact starts clean."""
        try:
            for _ in range(2):
                page.keyboard.press("Escape")
                time.sleep(0.5)
        except Exception:
            pass

    def _process_lead(self, page, lead: Lead, base_dir: Path) -> str:
        cfg = self.config
        label = f"{lead.phone} (row {lead.excel_row})"
        template = lead.message or cfg.default_message
        text = render_message(template, lead.fields)
        att_value = cfg.attachment
        attachment = resolve_attachment(att_value, base_dir)
        if att_value and attachment is None:
            self.log.error("%s: attachment not found or unsupported: %s", label, att_value)
            return "Failed: attachment missing"
        if not text and attachment is None:
            return "Skipped: no message"

        self.log.info("Opening chat %s", label)
        try:
            result = self._open_chat(page, lead.phone)
            if result == "invalid":
                self.log.warning("%s: number is not on WhatsApp.", label)
                return "Failed: not on WhatsApp"
            if result != "ok":
                return "Failed: chat did not open"
            responsive_sleep(random.uniform(1.0, 2.5), self.stop_event)

            if attachment is not None:
                ok = self._send_attachment(page, attachment, text)
            else:
                ok = self._send_text(page, text)
        except Exception as exc:
            self.log.error("%s: %s", label, str(exc).splitlines()[0] if str(exc) else exc)
            return f"Failed: {type(exc).__name__}"
        if self.stop_event.is_set() and not ok:
            return "Skipped: stopped"
        if not ok:
            return "Failed: send not confirmed"
        self.log.info("%s: sent.", label)
        return "Sent (media)" if attachment is not None else "Sent"

    def _send_text(self, page, text: str) -> bool:
        box = sel.first_visible(page, "composer", timeout_ms=5000)
        if not box:
            return self._fail(page, "message box not found")
        box.click()
        if not type_like_human(page, text, self.stop_event):
            return False
        responsive_sleep(random.uniform(0.4, 1.0), self.stop_event)
        page.keyboard.press("Enter")
        return self._wait_composer_empty(page) or self._fail(page, "message did not leave the box")

    def _wait_composer_empty(self, page, timeout: float = 10.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            box = sel.first_visible(page, "composer", timeout_ms=500)
            if box:
                try:
                    if not (box.inner_text() or "").strip():
                        responsive_sleep(1.0, self.stop_event)
                        return True
                except Exception:
                    pass
            time.sleep(0.3)
        return False

    def _send_attachment(self, page, path: Path, caption: str) -> bool:
        media = path.suffix.lower() in VIDEO_IMAGE_EXTS
        menu_key = "menu_media" if media else "menu_document"
        item = None
        for attempt in range(3):
            attach = sel.first_visible(page, "attach_button", timeout_ms=5000)
            if not attach:
                return self._fail(page, "Attach (+) button not found")
            attach.click()
            item = sel.first_visible(page, menu_key, timeout_ms=3500)
            if item:
                break
            self.log.warning("Attach menu did not open (try %d/3); retrying.", attempt + 1)
            page.keyboard.press("Escape")
            responsive_sleep(1.0, self.stop_event)
        if not item:
            return self._fail(page, "attach menu item not found")
        try:
            # The menu item triggers a native file chooser; hand it the file directly.
            with page.expect_file_chooser(timeout=8000) as chooser:
                item.click()
            chooser.value.set_files(str(path))
        except Exception as exc:
            return self._fail(page, f"file chooser did not open ({type(exc).__name__})")

        # Video previews take a while to process before Send enables.
        send = sel.first_visible(page, "send_button", timeout_ms=30000)
        if not send:
            return self._fail(page, "Send button never appeared in the file preview")
        if caption:
            cap = sel.first_visible(page, "caption_box", timeout_ms=5000)
            if not cap:
                return self._fail(page, "caption box not found (file not sent)")
            cap.click()
            if not type_like_human(page, caption, self.stop_event):
                self._reset_ui(page)
                return False
        responsive_sleep(random.uniform(0.6, 1.4), self.stop_event)
        send.click()
        # Preview closes once the upload is handed off.
        end = time.monotonic() + 90
        while time.monotonic() < end:
            if self.stop_event.is_set():
                return False
            if not send.is_visible():
                responsive_sleep(1.5, self.stop_event)
                return True
            time.sleep(0.5)
        return self._fail(page, "preview did not close after Send")
