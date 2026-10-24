"""Excel lead reader/writer, phone sanitizer, PyInstaller-aware path resolution."""
from __future__ import annotations

import re
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

SUPPORTED_ATTACHMENTS = {".mp4", ".jpg", ".jpeg", ".png", ".pdf"}
VIDEO_IMAGE_EXTS = {".mp4", ".jpg", ".jpeg", ".png"}

_ALIASES = {
    "phone": ("phone", "mobile", "number", "phone number", "whatsapp", "contact"),
    "name": ("name", "first name", "customer", "client"),
    "message": ("message", "msg", "text", "pitch"),
    "status": ("status",),
    "sent_at": ("sent at", "sent_at", "timestamp"),
}


def resource_path(relative: str) -> Path:
    """Resolve a bundled resource both from source and from a PyInstaller bundle."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / relative


def sanitize_phone(raw: object, default_country_code: str = "91") -> Optional[str]:
    """Return digits-only international number, or None if it cannot be valid.

    Handles '+91 98765-43210', '098765 43210', '0091...', floats like 9876543210.0.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() == "nan":
        return None
    if re.fullmatch(r"\d+\.0+", text):  # Excel numeric cell read as float
        text = text.split(".")[0]
    has_plus = text.startswith("+")
    digits = re.sub(r"\D", "", text)
    if not digits:
        return None
    if digits.startswith("00"):
        digits = digits[2:]
        has_plus = True
    cc = re.sub(r"\D", "", default_country_code or "")
    if not has_plus:
        if digits.startswith("0"):
            digits = digits.lstrip("0")
        if cc and len(digits) <= 10:
            digits = cc + digits
    if not 8 <= len(digits) <= 15:
        return None
    return digits


@dataclass
class Lead:
    excel_row: int  # 1-based row in the sheet (header = row 1)
    phone: str
    raw_phone: str
    fields: Dict[str, str]
    message: str
    status: str


def _find_column(columns: List[str], key: str) -> Optional[str]:
    lowered = {c.strip().lower(): c for c in columns}
    for alias in _ALIASES[key]:
        if alias in lowered:
            return lowered[alias]
    return None


def resolve_attachment(value: str, base_dir: Path) -> Optional[Path]:
    """Return an existing, supported attachment path or None."""
    value = (value or "").strip().strip('"')
    if not value:
        return None
    p = Path(value).expanduser()
    if not p.is_absolute():
        p = base_dir / p
    if p.is_file() and p.suffix.lower() in SUPPORTED_ATTACHMENTS:
        return p
    return None


def read_leads(path: str | Path, default_country_code: str = "91") -> tuple[List[Lead], List[str]]:
    """Read leads. Returns (valid_leads, warnings). Invalid phones are reported, not raised."""
    df = pd.read_excel(path, dtype=str, keep_default_na=False, engine="openpyxl")
    cols = list(df.columns)
    phone_col = _find_column(cols, "phone")
    if phone_col is None:
        raise ValueError("The Excel sheet needs a 'Phone' column.")
    msg_col = _find_column(cols, "message")
    status_col = _find_column(cols, "status")

    leads: List[Lead] = []
    warnings: List[str] = []
    seen: set[str] = set()
    for idx, row in df.iterrows():
        excel_row = int(idx) + 2
        raw = str(row[phone_col]).strip()
        if not raw:
            continue
        phone = sanitize_phone(raw, default_country_code)
        if phone is None:
            warnings.append(f"Row {excel_row}: invalid phone '{raw}' - skipped")
            continue
        if phone in seen:
            warnings.append(f"Row {excel_row}: duplicate number {phone} - skipped")
            continue
        seen.add(phone)
        leads.append(
            Lead(
                excel_row=excel_row,
                phone=phone,
                raw_phone=raw,
                fields={str(c): str(row[c]).strip() for c in cols},
                message=str(row[msg_col]).strip() if msg_col else "",
                status=str(row[status_col]).strip() if status_col else "",
            )
        )
    return leads, warnings


class ResultWriter:
    """Writes Status / Sent At back to the workbook, surviving a file open in Excel.

    On PermissionError (Excel holds a lock on Windows) it retries, then falls back to
    '<name>_results.xlsx' next to the original so progress is never lost.
    """

    def __init__(self, path: str | Path, retries: int = 5, delay: float = 1.0) -> None:
        self.path = Path(path)
        self.retries = retries
        self.delay = delay
        self.fallback_used = False

    @property
    def target(self) -> Path:
        if self.fallback_used:
            return self.path.with_name(self.path.stem + "_results.xlsx")
        return self.path

    def write(self, excel_row: int, status: str) -> Path:
        from openpyxl import load_workbook

        for attempt in range(self.retries):
            try:
                wb = load_workbook(self.target)
                ws = wb.active
                headers = {
                    str(c.value).strip().lower(): c.column
                    for c in ws[1]
                    if c.value is not None
                }
                status_col = self._ensure(ws, headers, "Status", _ALIASES["status"])
                sent_col = self._ensure(ws, headers, "Sent At", _ALIASES["sent_at"])
                ws.cell(row=excel_row, column=status_col, value=status)
                ws.cell(
                    row=excel_row,
                    column=sent_col,
                    value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )
                wb.save(self.target)
                return self.target
            except PermissionError:
                if attempt < self.retries - 1:
                    time.sleep(self.delay)
        # Still locked: copy what we can to the fallback and continue there.
        if not self.fallback_used:
            self.fallback_used = True
            try:
                shutil.copyfile(self.path, self.target)
            except OSError:
                pass
            return self.write(excel_row, status)
        raise PermissionError(f"Cannot write results to {self.target}")

    @staticmethod
    def _ensure(ws, headers: Dict[str, int], title: str, aliases) -> int:
        for alias in aliases:
            if alias in headers:
                return headers[alias]
        col = ws.max_column + 1
        ws.cell(row=1, column=col, value=title)
        headers[title.lower()] = col
        return col
