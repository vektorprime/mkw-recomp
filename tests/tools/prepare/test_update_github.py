"""The launcher's optional GitHub authentication and the retry time shared by update checks, downloads and release notes.
Stub urlopen so the real requests and event lines can be checked without contacting GitHub or needing an account.
Usage: uv run pytest tests/tools/prepare/test_update_github.py
"""

import hashlib
import io
import json
import sys
import time
import urllib.error
import urllib.request
from email.message import Message
from email.utils import formatdate
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/prepare"))
import update  # noqa: E402

NOW = 1800000000
TOKEN = "fixture-only"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.delenv("MKW_UPDATE_API", raising=False)
    monkeypatch.delenv("MKW_UPDATE_AS", raising=False)
    monkeypatch.delenv("MKWRECOMP_GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(update, "ssl_context", lambda: None)
    monkeypatch.setattr(update.time, "time", lambda: NOW)


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["update.py", *map(str, args)])
    update.main()


def failure(code, headers, body=b""):
    fields = Message()
    for key, value in headers.items():
        fields[key] = value
    return urllib.error.HTTPError("https://api.github.com/", code, "Forbidden", fields, io.BytesIO(body))


def test_token_only_on_github_metadata(tmp_path, monkeypatch, capsys):
    payload = b"synthetic AppImage"
    asset = {
        "name": "mkw-x86_64.AppImage", "size": len(payload), "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
        "browser_download_url": "https://downloads.example.invalid/package",
    }
    release = json.dumps({"tag_name": "v1.0.0", "assets": [asset]}).encode()
    seen = []

    def open_request(req, **kwargs):
        seen.append(req)
        if req.full_url == asset["browser_download_url"]:
            return io.BytesIO(payload)
        return io.BytesIO(release if req.full_url.endswith("/latest") else b"[]")

    monkeypatch.setattr(urllib.request, "urlopen", open_request)
    monkeypatch.setenv("GH_TOKEN", "unrelated")
    monkeypatch.setenv("GITHUB_TOKEN", "unrelated")
    run(monkeypatch, "check", "--version", "0.1.0", "--os", "linux")
    assert not seen.pop().has_header("Authorization")
    monkeypatch.setenv("MKWRECOMP_GITHUB_TOKEN", TOKEN)
    run(monkeypatch, "check", "--version", "0.1.0", "--os", "linux")
    run(monkeypatch, "releases", "--out", tmp_path / "notes")
    run(monkeypatch, "fetch", "--tag", "v1.0.0", "--os", "linux", "--dest", tmp_path)
    assert len(seen) == 4
    assert not seen.pop().has_header("Authorization")
    for req in seen:
        assert req.host == "api.github.com" and req.type == "https"
        assert req.get_header("Authorization") == f"Bearer {TOKEN}"
        redirected = urllib.request.HTTPRedirectHandler().redirect_request(
            req, None, 302, "Found", {}, "https://other.example.invalid/"
        )
        assert not redirected.has_header("Authorization")
    monkeypatch.setenv("MKW_UPDATE_API", "https://api.github.com.example.invalid")
    run(monkeypatch, "check", "--version", "0.1.0", "--os", "linux")
    assert not seen.pop().has_header("Authorization")
    assert TOKEN not in capsys.readouterr().out


@pytest.mark.parametrize(("code", "headers", "body", "wait"), [
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(NOW + 900)}, b"", 900),
    (403, {"Retry-After": "30", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(NOW + 900)}, b"", 30),
    (403, {}, b'{"message":"You have exceeded a secondary rate limit."}', 60),
    (429, {"Retry-After": formatdate(NOW + 120, usegmt=True)}, b"", 120),
    (429, {"Retry-After": "broken", "X-RateLimit-Reset": "oops"}, b"", 60),
    (429, {}, b"", 60),
    (403, {"X-RateLimit-Remaining": "5", "X-RateLimit-Reset": str(NOW + 900)}, b"Access denied", None),
    (500, {"Retry-After": "90"}, b"", None),
])
def test_retry_time(code, headers, body, wait):
    with failure(code, headers, body) as error:
        assert update.retry_at(error, NOW) == (NOW + wait if wait else None)


def test_limit_shared_across_commands_until_reset(tmp_path, monkeypatch, capsys):
    calls = []

    def open_request(req, **kwargs):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise failure(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(NOW + 90)})
        return io.BytesIO(b"[]")

    monkeypatch.setattr(urllib.request, "urlopen", open_request)
    notes = tmp_path / "notes"
    notes.write_bytes(b"old")
    local = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW + 90))
    for args in (("check", "--version", "0.1.0", "--game", tmp_path),
                 ("fetch", "--tag", "v1.0.0", "--dest", tmp_path / "update", "--game", tmp_path),
                 ("releases", "--out", notes)):
        with pytest.raises(SystemExit) as stopped:
            run(monkeypatch, *args)
        assert stopped.value.code == 1
        out = capsys.readouterr().out
        assert out.startswith(f"error {args[0]} GitHub rate limit") and local in out
    assert len(calls) == 1 and notes.read_bytes() == b"old"
    monkeypatch.setenv("MKWRECOMP_GITHUB_TOKEN", TOKEN)
    run(monkeypatch, "releases", "--out", notes)
    monkeypatch.delenv("MKWRECOMP_GITHUB_TOKEN")
    monkeypatch.setattr(update.time, "time", lambda: NOW + 90)
    run(monkeypatch, "releases", "--out", notes)
    assert len(calls) == 3


def test_rejected_token_and_ordinary_forbidden(tmp_path, monkeypatch, capsys):
    def open_request(req, **kwargs):
        raise failure(401 if req.has_header("Authorization") else 403, {}, TOKEN.encode())

    monkeypatch.setattr(urllib.request, "urlopen", open_request)
    monkeypatch.setenv("MKWRECOMP_GITHUB_TOKEN", TOKEN)
    with pytest.raises(SystemExit):
        run(monkeypatch, "check", "--version", "0.1.0", "--game", tmp_path)
    out = capsys.readouterr().out
    assert "GitHub rejected MKWRECOMP_GITHUB_TOKEN" in out and TOKEN not in out
    monkeypatch.setenv("MKWRECOMP_GITHUB_TOKEN", TOKEN + "\ninvalid")
    with pytest.raises(SystemExit):
        run(monkeypatch, "check", "--version", "0.1.0", "--game", tmp_path)
    out = capsys.readouterr().out
    assert "Checking anonymously" in out and "HTTP Error 403" in out and TOKEN not in out
    assert not (tmp_path / "cache").exists()


def test_authenticated_limit_with_damaged_or_unwritable_cache(tmp_path, monkeypatch, capsys):
    def limited(req, **kwargs):
        raise failure(429, {"Retry-After": "45"})

    monkeypatch.setattr(urllib.request, "urlopen", limited)
    monkeypatch.setenv("MKWRECOMP_GITHUB_TOKEN", TOKEN)
    cache = tmp_path / "cache"
    cache.mkdir()
    retry = cache / "github-retry-auth"
    retry.write_bytes(b"bad")
    with pytest.raises(SystemExit):
        run(monkeypatch, "check", "--version", "0.1.0", "--game", tmp_path)
    assert retry.read_bytes() == str(NOW + 45).encode()
    retry.unlink()
    cache.rmdir()
    cache.touch()  # cannot create a directory here
    with pytest.raises(SystemExit):
        run(monkeypatch, "check", "--version", "0.1.0", "--game", tmp_path)
    out = capsys.readouterr().out
    assert out.count("error check GitHub rate limit") == 2 and TOKEN not in out
