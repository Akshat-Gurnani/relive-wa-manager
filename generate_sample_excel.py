"""Create sample_leads.xlsx so non-technical users can see the expected format.

Usage: python generate_sample_excel.py [output.xlsx]
"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

HEADERS = ["Phone", "Name", "Message", "Status", "Sent At"]
ROWS = [
    ["+91 98765 43210", "Aarav", "{Hi|Hello} {Name}, we have new plots available this week.", "", ""],
    ["9123456780", "Priya", "{Hi|Hello} {Name},\n\nSharing our latest brochure.", "", ""],
    ["09988776655", "Rohan", "Hi {Name}, here is the walkthrough video.", "", ""],
    ["+1 (415) 555-0132", "Emma", "Hello {Name}, a quick hello from Relive.", "", ""],
]


def build(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append(HEADERS)
    for row in ROWS:
        ws.append(row)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for i, width in enumerate([20, 14, 60, 14, 20], 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    wb.save(path)
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "sample_leads.xlsx")
    print(f"Wrote {build(out).resolve()}")
