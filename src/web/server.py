"""Local browser dashboard: a stdlib HTTP server wrapping CampaignWorker.

Binds to 127.0.0.1 only and rejects foreign Host/Origin headers (DNS-rebinding / CSRF guard).
"""
from __future__ import annotations

import json
import os
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from src.engine.browser_worker import CampaignConfig, CampaignWorker
from src.utils.excel_io import SUPPORTED_ATTACHMENTS, read_leads, resource_path
from src.utils.logger import APP_DIR, get_logger, gui_queue

MAX_UPLOAD = 200 * 1024 * 1024
MAX_LOG_LINES = 2000


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class Controller:
    """All dashboard state and actions; HTTP-agnostic so it can be tested directly."""

    def __init__(self, upload_dir: Optional[Path] = None) -> None:
        self.upload_dir = Path(upload_dir or APP_DIR / "uploads")
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.log = get_logger()
        self.worker: Optional[CampaignWorker] = None
        self.sheet: Optional[Path] = None
        self.done = self.total = 0
        self.finished = True
        self.paused = False
        self.summary = ""
        self._lock = threading.Lock()
        self._logs: List[Dict[str, str]] = []
        self._log_offset = 0
        threading.Thread(target=self._drain_logs, name="log-drain", daemon=True).start()

    # ---- logs ----
    def _drain_logs(self) -> None:
        while True:
            try:
                level, msg = gui_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            with self._lock:
                self._logs.append({"level": level, "text": msg})
                if len(self._logs) > MAX_LOG_LINES:
                    drop = len(self._logs) - MAX_LOG_LINES
                    del self._logs[:drop]
                    self._log_offset += drop

    # ---- uploads ----
    def save_upload(self, kind: str, filename: str, data: bytes) -> Dict[str, Any]:
        name = Path(filename or "").name.strip()
        if not name:
            raise ApiError("Missing file name.")
        ext = Path(name).suffix.lower()
        if kind == "sheet":
            if ext != ".xlsx":
                raise ApiError("Lead sheet must be an .xlsx file.")
        elif kind == "attachment":
            if ext not in SUPPORTED_ATTACHMENTS:
                raise ApiError("Attachment must be .mp4, .jpg, .png or .pdf.")
        else:
            raise ApiError("Unknown upload type.")
        if self.is_running():
            raise ApiError("Stop the running campaign before uploading files.", 409)
        dest = self.upload_dir / name
        dest.write_bytes(data)
        if kind == "attachment":
            return {"filename": name, "path": str(dest)}
        try:
            leads, warnings = read_leads(dest)
        except Exception as exc:
            raise ApiError(f"Could not read the sheet: {exc}") from exc
        self.sheet = dest
        return {
            "filename": name,
            "total": len(leads),
            "warnings": warnings,
            "preview": [
                {
                    "row": l.excel_row,
                    "phone": l.phone,
                    "name": l.fields.get("Name", ""),
                    "status": l.status,
                }
                for l in leads[:25]
            ],
        }

    def results_path(self) -> Optional[Path]:
        if not self.sheet:
            return None
        results = self.sheet.with_name(self.sheet.stem + "_results.xlsx")
        return results if results.exists() else self.sheet

    # ---- campaign control ----
    def is_running(self) -> bool:
        return self.worker is not None and not self.finished

    def build_config(self, p: Dict[str, Any]) -> CampaignConfig:
        if not self.sheet:
            raise ApiError("Upload your Excel lead sheet first.")
        attachment = str(p.get("attachment") or "").strip()
        if attachment:
            att = Path(attachment).resolve()
            if att.parent != self.upload_dir.resolve() or not att.is_file():
                raise ApiError("Attachment was not uploaded here. Please attach it again.")
            attachment = str(att)
        try:
            cfg = CampaignConfig(
                excel_path=str(self.sheet),
                default_country_code=str(p.get("country_code") or "91").strip(),
                default_message=str(p.get("message") or "").strip(),
                attachment=attachment,
                min_delay=float(p.get("min_delay", 20)),
                max_delay=float(p.get("max_delay", 45)),
                batch_size=int(p.get("batch_size", 20)),
                batch_break_min=float(p.get("break_min", 120)),
                batch_break_max=float(p.get("break_max", 300)),
                max_messages=int(p.get("max_messages", 0)),
                resume=bool(p.get("resume", True)),
            )
        except (TypeError, ValueError):
            raise ApiError("Timing fields must be plain numbers.")
        if cfg.min_delay < 5:
            raise ApiError("Delays under 5 seconds risk a ban. Raise the minimum delay.")
        if cfg.max_delay < cfg.min_delay or cfg.batch_break_max < cfg.batch_break_min:
            raise ApiError("A maximum value is lower than its minimum.")
        return cfg

    def start(self, payload: Dict[str, Any]) -> None:
        if self.is_running():
            raise ApiError("A campaign is already running.", 409)
        cfg = self.build_config(payload)
        self.done = self.total = 0
        self.summary = ""
        self.paused = False
        self.finished = False
        self.worker = CampaignWorker(cfg, on_progress=self._on_progress, on_finished=self._on_finished)
        self.worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def _on_finished(self, summary: str) -> None:
        self.summary = summary
        self.log.info(summary)
        self.finished = True

    def pause(self) -> None:
        if self.is_running() and not self.paused:
            self.worker.pause()
            self.paused = True

    def resume(self) -> None:
        if self.is_running() and self.paused:
            self.worker.resume()
            self.paused = False

    def stop(self) -> None:
        if self.is_running():
            self.worker.stop()

    def state(self, since: int = 0) -> Dict[str, Any]:
        with self._lock:
            start = max(0, since - self._log_offset)
            lines = self._logs[start:]
            nxt = self._log_offset + len(self._logs)
        return {
            "running": self.is_running(),
            "paused": self.paused,
            "done": self.done,
            "total": self.total,
            "summary": self.summary,
            "sheet": self.sheet.name if self.sheet else "",
            "logs": lines,
            "next": nxt,
        }


def make_server(controller: Controller, port: int = 8765, on_quit=None) -> ThreadingHTTPServer:
    index_path = resource_path("src/web/static/index.html")

    class Handler(BaseHTTPRequestHandler):
        server_version = "ReliveWA"

        def log_message(self, *args) -> None:  # also avoids stderr=None in windowed exe
            pass

        # -- helpers --
        def _allowed_origins(self) -> set:
            p = self.server.server_address[1]
            return {f"127.0.0.1:{p}", f"localhost:{p}"}

        def _guard(self) -> bool:
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            ok = host in self._allowed_origins()
            if origin is not None:
                ok = ok and origin.split("://", 1)[-1] in self._allowed_origins()
            if not ok:
                self._send(403, {"error": "Forbidden"})
            return ok

        def _send(self, status: int, body: Any, ctype: str = "application/json", headers=None) -> None:
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                raise ApiError("File too large.", 413)
            return self.rfile.read(n) if n else b""

        def _run(self, fn) -> None:
            try:
                self._send(200, fn() or {"ok": True})
            except ApiError as exc:
                self._send(exc.status, {"error": str(exc)})
            except Exception as exc:  # keep the server alive
                controller.log.exception("API error: %s", exc)
                self._send(500, {"error": "Internal error"})

        # -- routes --
        def do_GET(self) -> None:
            if not self._guard():
                return
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                self._send(200, index_path.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/static/logo-white.png":
                self._send(200, resource_path("src/web/static/logo-white.png").read_bytes(), "image/png")
            elif url.path == "/api/state":
                since = int((parse_qs(url.query).get("since") or ["0"])[0] or 0)
                self._run(lambda: controller.state(since))
            elif url.path == "/api/results":
                path = controller.results_path()
                if not path:
                    self._send(404, {"error": "No sheet uploaded yet."})
                    return
                self._send(
                    200,
                    path.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    {"Content-Disposition": f'attachment; filename="{path.name}"'},
                )
            else:
                self._send(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if not self._guard():
                return
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path in ("/api/upload/sheet", "/api/upload/attachment"):
                kind = url.path.rsplit("/", 1)[1]
                name = (q.get("filename") or [""])[0]
                self._run(lambda: controller.save_upload(kind, name, self._body()))
            elif url.path == "/api/start":
                def go():
                    try:
                        payload = json.loads(self._body() or b"{}")
                    except json.JSONDecodeError:
                        raise ApiError("Bad request.")
                    controller.start(payload)
                self._run(go)
            elif url.path == "/api/pause":
                self._run(controller.pause)
            elif url.path == "/api/resume":
                self._run(controller.resume)
            elif url.path == "/api/stop":
                self._run(controller.stop)
            elif url.path == "/api/quit":
                self._run(lambda: None)
                controller.stop()
                if on_quit:
                    threading.Thread(target=on_quit, daemon=True).start()
            else:
                self._send(404, {"error": "Not found"})

    ThreadingHTTPServer.daemon_threads = True
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def run(port: int = 8765, open_browser: bool = True) -> None:
    import webbrowser

    controller = Controller()
    server = None
    for p in (port, 0):  # fall back to any free port
        try:
            server = make_server(controller, p, on_quit=lambda: (server.shutdown(), os._exit(0)))
            break
        except OSError:
            continue
    if server is None:
        raise RuntimeError("Could not start the local dashboard server.")
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    controller.log.info("Dashboard running at %s", url)
    print(f"Relive dashboard: {url}  (Ctrl+C to quit)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        controller.stop()
