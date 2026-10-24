import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generate_sample_excel import build  # noqa: E402
from src.web.server import ApiError, Controller, make_server  # noqa: E402


@pytest.fixture
def ctl(tmp_path):
    return Controller(upload_dir=tmp_path / "up")


@pytest.fixture
def sheet_bytes(tmp_path):
    return build(tmp_path / "s.xlsx").read_bytes()


def test_upload_sheet_preview(ctl, sheet_bytes):
    d = ctl.save_upload("sheet", "leads.xlsx", sheet_bytes)
    assert d["total"] == 4 and d["preview"][0]["phone"] == "919876543210"
    assert ctl.sheet.name == "leads.xlsx"


def test_upload_rejects_bad_types_and_traversal(ctl, sheet_bytes):
    with pytest.raises(ApiError):
        ctl.save_upload("sheet", "x.csv", b"")
    with pytest.raises(ApiError):
        ctl.save_upload("attachment", "x.exe", b"")
    ctl.save_upload("sheet", "../../evil.xlsx", sheet_bytes)
    assert ctl.sheet.parent == ctl.upload_dir


def test_bad_sheet_reports_error(ctl):
    with pytest.raises(ApiError):
        ctl.save_upload("sheet", "x.xlsx", b"not an excel file")


def test_build_config_validation(ctl, sheet_bytes):
    with pytest.raises(ApiError):
        ctl.build_config({})  # no sheet yet
    ctl.save_upload("sheet", "l.xlsx", sheet_bytes)
    with pytest.raises(ApiError):
        ctl.build_config({"min_delay": 1})
    with pytest.raises(ApiError):
        ctl.build_config({"min_delay": "abc"})
    with pytest.raises(ApiError):
        ctl.build_config({"min_delay": 30, "max_delay": 10})
    cfg = ctl.build_config({"min_delay": 10, "max_delay": 20, "message": " hi "})
    assert cfg.default_message == "hi" and cfg.min_delay == 10 and cfg.attachment == ""


def test_attachment_must_be_an_uploaded_file(ctl, sheet_bytes, tmp_path):
    ctl.save_upload("sheet", "l.xlsx", sheet_bytes)
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"x")
    with pytest.raises(ApiError):
        ctl.build_config({"attachment": str(outside)})
    up = ctl.save_upload("attachment", "brochure.pdf", b"%PDF")
    assert ctl.build_config({"attachment": up["path"]}).attachment == up["path"]


@pytest.fixture
def server(ctl):
    srv = make_server(ctl, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", ctl
    srv.shutdown()
    srv.server_close()


def _req(url, data=None, headers=None, method=None):
    r = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(r) as resp:
        return resp.status, resp.read()


def test_http_index_state_upload_and_download(server, sheet_bytes):
    base, ctl = server
    status, body = _req(base + "/")
    assert status == 200 and b"Campaign Manager" in body
    assert json.loads(_req(base + "/api/state")[1])["running"] is False
    _, body = _req(base + "/api/upload/sheet?filename=a.xlsx", sheet_bytes, method="POST")
    assert json.loads(body)["total"] == 4
    status, body = _req(base + "/api/results")
    assert status == 200 and body[:2] == b"PK"


def test_http_error_and_foreign_origin_blocked(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(base + "/api/start", b"{}", {"Content-Type": "application/json"}, "POST")
    assert e.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(base + "/api/stop", b"", {"Origin": "http://evil.example"}, "POST")
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(base + "/api/state", headers={"Host": "evil.example"})
    assert e.value.code == 403


def test_http_serves_logo(server):
    base, _ = server
    status, body = _req(base + "/static/logo-white.png")
    assert status == 200 and body[:4] == b"\x89PNG"
