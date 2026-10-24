import random
import sys
import threading
import time
from pathlib import Path

import pytest
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generate_sample_excel import build  # noqa: E402
from src.engine import humanizer  # noqa: E402
from src.engine.selectors import SELECTORS  # noqa: E402
from src.utils import excel_io  # noqa: E402


# ---- spintax / personalisation ----
def test_spin_picks_one_option():
    rng = random.Random(1)
    assert humanizer.spin("{a|b|c}", rng) in {"a", "b", "c"}


def test_spin_nested_and_multiple():
    out = humanizer.spin("{Hi|{Hey|Yo}} there, {x|y}", random.Random(3))
    assert "{" not in out and "|" not in out
    assert out.split(" there, ")[0] in {"Hi", "Hey", "Yo"}


def test_spin_leaves_plain_text_and_single_braces():
    assert humanizer.spin("no groups {Name}") == "no groups {Name}"


def test_personalize_case_insensitive_and_unknown_kept():
    out = humanizer.personalize("Hi {name}, {Unknown}", {"Name": "Ravi"})
    assert out == "Hi Ravi, {Unknown}"


def test_personalize_strips_braces_from_values():
    assert humanizer.personalize("{n}", {"n": "a|b{c}"}) == "abc"


def test_render_message_spintax_may_contain_fields():
    out = humanizer.render_message("{Hi {Name}|Hello {Name}}", {"Name": "Sam"}, random.Random(0))
    assert out in {"Hi Sam", "Hello Sam"}


# ---- humanizer timing ----
def test_key_delay_bounds():
    rng = random.Random(7)
    for _ in range(2000):
        assert 0.025 <= humanizer.key_delay(rng) <= 0.095


def test_punctuation_pause():
    assert humanizer.punctuation_pause("a") == 0.0
    assert humanizer.punctuation_pause(".") > 0.0


def test_responsive_sleep_interrupts():
    ev = threading.Event()
    threading.Timer(0.1, ev.set).start()
    t0 = time.monotonic()
    assert humanizer.responsive_sleep(5, ev, tick=0.05) is False
    assert time.monotonic() - t0 < 1.0


def test_responsive_sleep_completes():
    assert humanizer.responsive_sleep(0.05, threading.Event(), tick=0.02) is True


class FakeKeyboard:
    def __init__(self):
        self.events = []

    def type(self, ch):
        self.events.append(("type", ch))

    def press(self, key):
        self.events.append(("press", key))


class FakePage:
    def __init__(self):
        self.keyboard = FakeKeyboard()


def test_type_like_human_uses_shift_enter_for_newlines(monkeypatch):
    monkeypatch.setattr(humanizer.time, "sleep", lambda s: None)
    page = FakePage()
    assert humanizer.type_like_human(page, "a\nb") is True
    assert page.keyboard.events == [("type", "a"), ("press", "Shift+Enter"), ("type", "b")]


def test_type_like_human_stops(monkeypatch):
    monkeypatch.setattr(humanizer.time, "sleep", lambda s: None)
    ev = threading.Event()
    ev.set()
    page = FakePage()
    assert humanizer.type_like_human(page, "abc", ev) is False
    assert page.keyboard.events == []


# ---- phone sanitiser ----
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("+91 98765-43210", "919876543210"),
        ("9876543210", "919876543210"),
        ("09876543210", "919876543210"),
        ("919876543210", "919876543210"),
        ("9876543210.0", "919876543210"),
        ("0091 98765 43210", "919876543210"),
        ("+1 (415) 555-0132", "14155550132"),
    ],
)
def test_sanitize_phone_valid(raw, expected):
    assert excel_io.sanitize_phone(raw) == expected


@pytest.mark.parametrize("raw", ["", None, "nan", "abc", "123", "+" + "9" * 20])
def test_sanitize_phone_invalid(raw):
    assert excel_io.sanitize_phone(raw) is None


def test_sanitize_phone_custom_country():
    assert excel_io.sanitize_phone("4155550132", "1") == "14155550132"


# ---- path resolution ----
def test_resource_path_source(monkeypatch):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert excel_io.resource_path("requirements.txt").is_file()


def test_resource_path_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert excel_io.resource_path("x/y.txt") == tmp_path / "x" / "y.txt"


def test_resolve_attachment(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"x")
    (tmp_path / "b.exe").write_bytes(b"x")
    assert excel_io.resolve_attachment("a.pdf", tmp_path) == tmp_path / "a.pdf"
    assert excel_io.resolve_attachment(str(tmp_path / "a.pdf"), Path("/nowhere")) == tmp_path / "a.pdf"
    assert excel_io.resolve_attachment("b.exe", tmp_path) is None
    assert excel_io.resolve_attachment("missing.pdf", tmp_path) is None
    assert excel_io.resolve_attachment("", tmp_path) is None


# ---- Excel I/O ----
def test_sample_generator_and_read_leads(tmp_path):
    p = build(tmp_path / "s.xlsx")
    leads, warnings = excel_io.read_leads(p)
    assert len(leads) == 4 and warnings == []
    assert leads[0].phone == "919876543210"
    assert leads[0].excel_row == 2
    assert leads[3].phone == "14155550132"


def test_read_leads_skips_invalid_and_duplicates(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Mobile", "Name"])
    ws.append(["9876543210", "A"])
    ws.append(["bad", "B"])
    ws.append(["+91 98765 43210", "C"])
    ws.append(["", "D"])
    p = tmp_path / "x.xlsx"
    wb.save(p)
    leads, warnings = excel_io.read_leads(p)
    assert [l.phone for l in leads] == ["919876543210"]
    assert len(warnings) == 2


def test_read_leads_requires_phone_column(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["Name"])
    p = tmp_path / "x.xlsx"
    wb.save(p)
    with pytest.raises(ValueError):
        excel_io.read_leads(p)


def test_result_writer_writes_status(tmp_path):
    p = build(tmp_path / "s.xlsx")
    w = excel_io.ResultWriter(p)
    w.write(2, "Sent")
    ws = load_workbook(p).active
    assert ws["D2"].value == "Sent"
    assert ws["E2"].value


def test_result_writer_adds_missing_columns(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["Phone"])
    wb.active.append(["9876543210"])
    p = tmp_path / "x.xlsx"
    wb.save(p)
    excel_io.ResultWriter(p).write(2, "Sent")
    ws = load_workbook(p).active
    assert ws["B1"].value == "Status" and ws["B2"].value == "Sent"


def test_result_writer_lock_fallback(tmp_path, monkeypatch):
    p = build(tmp_path / "s.xlsx")
    real_save = __import__("openpyxl").workbook.workbook.Workbook.save

    def locked_save(self, filename):
        if Path(filename) == p:
            raise PermissionError("locked by Excel")
        return real_save(self, filename)

    monkeypatch.setattr("openpyxl.workbook.workbook.Workbook.save", locked_save)
    w = excel_io.ResultWriter(p, retries=2, delay=0)
    target = w.write(2, "Sent")
    assert w.fallback_used
    assert target.name == "s_results.xlsx"
    assert load_workbook(target).active["D2"].value == "Sent"


# ---- selectors ----
def test_selectors_have_fallbacks():
    for key in ("composer", "attach_button", "send_button", "chat_list", "caption_box"):
        assert len(SELECTORS[key]) >= 2


def test_worker_never_navigates_per_contact():
    src = (Path(__file__).resolve().parents[1] / "src/engine/browser_worker.py").read_text()
    assert src.count("page.goto(") == 1
