"""Regressionstests: transiente HTTP-Fehler dürfen den URL-Check nicht rot färben."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from unittest import mock

import pytest

from scripts import check_store_readiness as csr

URL = "https://example.invalid/privacy"


class _Resp:
    def __init__(self, status: int):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(URL, code, "err", {}, io.BytesIO())


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "store_package.json").write_text(json.dumps({"privacy_url": URL}), encoding="utf-8")
    return tmp_path


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(csr.time, "sleep", lambda _s: None)


def test_transient_503_is_retried_and_then_passes(project: Path):
    with mock.patch("urllib.request.urlopen", side_effect=[_http_error(503), _Resp(200)]) as m:
        assert csr.check_url_reachability(project) == []
    assert m.call_count == 2


def test_persistent_503_is_no_finding_but_reported_unverified(project: Path, capsys):
    with mock.patch("urllib.request.urlopen", side_effect=_http_error(503)) as m:
        errors, unverified = csr.probe_url_reachability(project)
    assert m.call_count == csr._URL_CHECK_ATTEMPTS
    assert errors == []
    assert len(unverified) == 1 and "HTTP 503" in unverified[0] and URL in unverified[0]
    err = capsys.readouterr().err
    assert "WARN" in err and "HTTP 503" in err and URL in err


def test_offline_is_tolerated_silently(project: Path, capsys):
    with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")) as m:
        assert csr.check_url_reachability(project) == []
    assert m.call_count == 1
    assert capsys.readouterr().err == ""


def test_404_is_still_reported_without_retry(project: Path):
    with mock.patch("urllib.request.urlopen", side_effect=_http_error(404)) as m:
        errors = csr.check_url_reachability(project)
    assert m.call_count == 1
    assert len(errors) == 1 and "HTTP 404" in errors[0]


def _run_cli(monkeypatch, project: Path) -> int:
    """Runs main() against a project that only exercises the URL check."""
    monkeypatch.setattr(csr, "PROJECT_ROOT", project)
    for name in (
        "check_store_package_json",
        "check_documentation_files",
        "check_store_icon_assets",
        "check_store_listing_keywords",
        "check_staging_files",
    ):
        monkeypatch.setattr(csr, name, lambda _root: [])
    with pytest.raises(SystemExit) as exit_info:
        csr.main()
    return exit_info.value.code


def test_cli_persistent_503_does_not_declare_readiness(project: Path, monkeypatch, capsys):
    with mock.patch("urllib.request.urlopen", side_effect=_http_error(503)):
        code = _run_cli(monkeypatch, project)
    out = capsys.readouterr().out
    assert code == 2
    assert "STORE READINESS: UNVERIFIED" in out
    assert "[UNVERIFIED]" in out and "HTTP 503" in out and URL in out
    assert "Ready for packaging and Store submission" not in out


def test_cli_recovered_503_declares_readiness(project: Path, monkeypatch, capsys):
    with mock.patch("urllib.request.urlopen", side_effect=[_http_error(503), _Resp(200)]):
        code = _run_cli(monkeypatch, project)
    out = capsys.readouterr().out
    assert code == 0
    assert "STORE READINESS: OK" in out and "UNVERIFIED" not in out


def test_cli_404_fails_with_finding(project: Path, monkeypatch, capsys):
    with mock.patch("urllib.request.urlopen", side_effect=_http_error(404)):
        code = _run_cli(monkeypatch, project)
    out = capsys.readouterr().out
    assert code == 1
    assert "STORE READINESS: FAILED (1 findings)" in out and "HTTP 404" in out
