"""Thread-safe logging: rotating file log + a queue the GUI drains on its own thread."""
from __future__ import annotations

import logging
import queue
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_DIR = Path.home() / ".relive_wa_manager"
LOG_DIR = APP_DIR / "logs"
LOGGER_NAME = "relive"

# Records destined for the GUI. The Tk thread polls this; worker threads only put().
gui_queue: "queue.Queue[tuple[str, str]]" = queue.Queue()


class QueueHandler(logging.Handler):
    """Pushes (level_name, formatted_message) onto a queue; never touches Tk directly."""

    def __init__(self, q: "queue.Queue[tuple[str, str]]") -> None:
        super().__init__()
        self.q = q

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.q.put_nowait((record.levelname, self.format(record)))
        except Exception:  # pragma: no cover - logging must never raise
            self.handleError(record)


def get_logger() -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False

    gui = QueueHandler(gui_queue)
    gui.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    logger.addHandler(gui)

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(
            LOG_DIR / "relive.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
        )
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(fh)
    except OSError:
        logger.warning("Could not open log file; logging to the window only.")
    return logger
