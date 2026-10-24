"""Application entry point. Default: local browser dashboard. `--desktop`: Tk window."""
from __future__ import annotations

import argparse
import os
import sys

# Allow `python src/main.py` as well as `python -m src.main` and the frozen .exe.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Relive WhatsApp Campaign Manager")
    ap.add_argument("--desktop", action="store_true", help="use the desktop window instead of the browser dashboard")
    ap.add_argument("--port", type=int, default=8765, help="dashboard port (default 8765)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    args = ap.parse_args(argv)

    if args.desktop:
        from src.ui.app_window import AppWindow

        AppWindow().mainloop()
    else:
        from src.web.server import run

        run(port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
