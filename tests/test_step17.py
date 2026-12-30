import inspect
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from culegere import core, webapp
from culegere.db import Database
from culegere.sheetstore import SheetStore
from culegere.webapp import create_app

NOW = "2026-12-30T00:00:00+00:00"
ADMIN_USER = "admin"
ADMIN_PASSWORD = "password"


def _make_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    images = bank / "images" / "1"
    images.mkdir(parents=True)
    (images / "s1-ex-01.png").write_bytes(b"crop-image-bytes")
    with Database(bank) as db:
        source_id = db.create_source(
            filename="examen.pdf",
            sha256="abc",
            page_count=2,
            format="current",
            original_path="originals/abc.pdf",
            imported_at=NOW,
        )
        exercise_id = db.insert_exercise(
            source_id=source_id,
            subject=1,
            exercise_number=1,
            transcription_latex="Calculați $1+1$.",
            answer_kind="letter",
            answer_letter="a",
            created_at=NOW,
            updated_at=NOW,
        )
        db.replace_exercise_images(
            exercise_id,
            [
                {
                    "part": 1,
                    "filename": "images/1/s1-ex-01.png",
                    "page": 1,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 10,
                    "bbox_height": 10,
                }
            ],
        )
    SheetStore(bank).save(
        "sheet-abc",
        [
            {
                "exercise": {
                    "id": exercise_id,
                    "source_id": source_id,
                    "transcription_latex": "Calculați $1+1$.",
                    "images": [{"filename": "images/1/s1-ex-01.png", "part": 1}],
                    "generated": False,
                    "position": 1,
                    "number_label": None,
                    "choices_json": None,
                },
                "source": {"filename": "examen.pdf", "format": "current"},
                "choices": None,
            }
        ],
    )
    core.create_admin(ADMIN_USER, ADMIN_PASSWORD, bank)
    return bank


# --- password hashing --------------------------------------------------------


def test_hash_and_verify_password_roundtrip():
    stored = core.hash_password("parola secretă")
    assert stored.startswith("pbkdf2_sha256$")
    algorithm, iterations, salt_hex, hash_hex = stored.split("$")
    assert algorithm == "pbkdf2_sha256"
    assert int(iterations) >= 100_000
    assert len(bytes.fromhex(salt_hex)) == 16
    assert len(bytes.fromhex(hash_hex)) == 32
    assert core.verify_password("parola secretă", stored)
    assert not core.verify_password("altă parolă", stored)


def test_equal_passwords_get_distinct_hashes():
    first = core.hash_password("aceeași parolă")
    second = core.hash_password("aceeași parolă")
    assert first != second
    assert core.verify_password("aceeași parolă", first)
    assert core.verify_password("aceeași parolă", second)


def test_verify_password_rejects_malformed_stored_values():
    for stored in ("", "no-dollar-sign", "pbkdf2_sha256$bad", "pbkdf2_sha256$10$zz$zz"):
        assert not core.verify_password("parolă", stored)


def test_verify_password_uses_compare_digest():
    source = inspect.getsource(core.verify_password)
    assert "hmac.compare_digest(digest, expected)" in source


def test_create_admin_and_verify_admin(tmp_path):
    bank = tmp_path / "bank"
    core.create_admin("admin", "secret", bank)
    assert core.verify_admin("admin", "secret", bank)
    assert not core.verify_admin("admin", "greșit", bank)
    assert not core.verify_admin("altcineva", "secret", bank)
    with pytest.raises(core.CulegereError):
        core.create_admin("admin", "altă parolă", bank)


def test_create_admin_validates_inputs(tmp_path):
    bank = tmp_path / "bank"
    with pytest.raises(ValueError):
        core.create_admin("", "password", bank)
    with pytest.raises(ValueError):
        core.create_admin("admin", "", bank)


# --- password stored only as a hash, in a table with no plaintext column -----


def test_password_is_never_stored_in_the_clear(tmp_path):
    bank = _make_bank(tmp_path)
    with Database(bank) as db:
        columns = [row["name"] for row in db.conn.execute("PRAGMA table_info(users)")]
        assert "password" not in columns
        assert "password_hash" in columns
        user = db.get_user("admin")
    assert user is not None
    assert user["password_hash"] != ADMIN_PASSWORD
    assert ADMIN_PASSWORD not in user["password_hash"]
    assert user["password_hash"].startswith("pbkdf2_sha256$")


def test_admin_exists_reports_presence(tmp_path):
    bank = _make_bank(tmp_path)
    assert core.admin_exists(bank)
    empty = tmp_path / "other"
    assert not core.admin_exists(empty)


# --- login and route gating --------------------------------------------------


def _denied(client, path, method="get", data=None):
    if method == "post":
        response = client.post(path, data=data or {}, follow_redirects=False)
    else:
        response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    location = response.headers.get("location")
    assert location is not None
    if path == "/":
        assert location == "/login"
    else:
        parsed = urlsplit(location)
        assert parsed.path == "/login"
        assert parse_qs(parsed.query).get("next") == [path]
    return response


def test_unauthenticated_requests_are_denied_everywhere(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))

    for path in [
        "/",
        "/sources",
        "/sources/1",
        "/sources/1/exercises/1",
        "/sheets/en",
        "/sheets/en?subject=1&number=1",
        "/sheets/personalised",
        "/sheets/personalised/sheet",
        "/sheets/chat/oricare",
        "/sheets/chat/oricare/barem",
        "/sheets/mcp/sheet-abc",
        "/sheets/mcp/sheet-abc/barem",
    ]:
        response = _denied(client, path)
        assert "examen.pdf" not in response.text
        assert "Calculați $1+1$" not in response.text

    for path in ["/chat", "/chat/reset"]:
        _denied(client, path, method="post")

    image = client.get("/images/1/s1-ex-01.png", follow_redirects=False)
    assert image.status_code == 404
    assert image.content != b"crop-image-bytes"


def test_login_page_is_public_and_serves_the_form(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    response = client.get("/login")
    assert response.status_code == 200
    assert "Autentificare" in response.text
    assert 'action="/login"' in response.text


def test_login_succeeds_sets_cookie_and_unlocks_bank(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    response = client.post(
        "/login",
        data={"username": ADMIN_USER, "password": ADMIN_PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers.get("location") == "/"
    set_cookie = response.headers.get("set-cookie")
    assert set_cookie and "culegere_session=" in set_cookie
    assert "HttpOnly" in set_cookie

    sources = client.get("/sources")
    assert sources.status_code == 200
    assert "examen.pdf" in sources.text

    exercise = client.get("/sources/1/exercises/1")
    assert exercise.status_code == 200
    assert "Calculați $1+1$" in exercise.text
    assert "/images/1/s1-ex-01.png" in exercise.text


def test_login_redirects_back_to_the_requested_page(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    response = client.get("/sheets/mcp/sheet-abc", follow_redirects=False)
    assert response.status_code == 303
    location = response.headers.get("location")
    assert location == "/login?next=%2Fsheets%2Fmcp%2Fsheet-abc"

    page = client.get(location)
    assert page.status_code == 200
    assert 'name="next" value="/sheets/mcp/sheet-abc"' in page.text

    login_response = client.post(
        "/login",
        data={
            "username": ADMIN_USER,
            "password": ADMIN_PASSWORD,
            "next": "/sheets/mcp/sheet-abc",
        },
        follow_redirects=False,
    )
    assert login_response.status_code == 303
    assert login_response.headers.get("location") == "/sheets/mcp/sheet-abc"
    set_cookie = login_response.headers.get("set-cookie")
    assert set_cookie and "culegere_session=" in set_cookie

    sheet = client.get("/sheets/mcp/sheet-abc")
    assert sheet.status_code == 200
    assert "Calculați $1+1$" in sheet.text


def test_login_next_rejects_external_and_protocol_relative_targets(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    bad_targets = [
        "https://evil.example/",
        "//evil.example/",
        "/\\evil.example",
        "javascript:alert(1)",
    ]
    for bad in bad_targets:
        response = client.post(
            "/login",
            data={"username": ADMIN_USER, "password": ADMIN_PASSWORD, "next": bad},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers.get("location") == "/"

    page = client.get("/login?next=//evil.example/")
    assert page.status_code == 200
    assert 'name="next"' not in page.text


def test_failed_login_preserves_the_next_target(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    response = client.post(
        "/login",
        data={
            "username": ADMIN_USER,
            "password": "greșit",
            "next": "/sheets/mcp/sheet-abc",
        },
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert "Nume de utilizator sau parolă incorecte." in response.text
    assert 'name="next" value="/sheets/mcp/sheet-abc"' in response.text
    assert response.headers.get("set-cookie") is None


def test_login_failure_rerenders_form_without_cookie(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    for username, password in [(ADMIN_USER, "greșit"), ("necunoscut", ADMIN_PASSWORD)]:
        response = client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=False,
        )
        assert response.status_code == 200
        assert "Nume de utilizator sau parolă incorecte." in response.text
        assert response.headers.get("set-cookie") is None
        denied = client.get("/sources", follow_redirects=False)
        assert denied.status_code == 303


def test_forged_tampered_and_expired_cookies_are_rejected(tmp_path, monkeypatch):
    bank = _make_bank(tmp_path)
    monkeypatch.setenv("CULEGERE_SESSION_SECRET", "test-secret")
    app = create_app(bank)

    future_payload = str(int(time.time()) + 3600)
    future_signature = webapp._session_signature(future_payload, "test-secret")

    # A tampered signature is not a session.
    client = TestClient(app)
    tampered = (
        f"{future_payload}.{future_signature[:-1]}{'0' if future_signature[-1] != '0' else '1'}"
    )
    client.cookies.set("culegere_session", tampered)
    assert client.get("/sources", follow_redirects=False).status_code == 303

    # A cookie that is not signed at all is rejected.
    client = TestClient(app)
    client.cookies.set("culegere_session", "forged.nope")
    assert client.get("/sources", follow_redirects=False).status_code == 303

    # A correctly signed but expired cookie is rejected.
    client = TestClient(app)
    expired_payload = str(int(time.time()) - 3600)
    expired = f"{expired_payload}.{webapp._session_signature(expired_payload, 'test-secret')}"
    client.cookies.set("culegere_session", expired)
    assert client.get("/sources", follow_redirects=False).status_code == 303

    # Sanity: a correctly signed future cookie is accepted.
    client = TestClient(app)
    client.cookies.set("culegere_session", f"{future_payload}.{future_signature}")
    assert client.get("/sources", follow_redirects=False).status_code == 200


def test_logout_clears_cookie_and_reverts_to_login(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    assert client.get("/sources").status_code == 200

    logout = client.get("/logout", follow_redirects=False)
    assert logout.status_code == 303
    assert logout.headers.get("location") == "/login"
    assert client.get("/sources", follow_redirects=False).status_code == 303


# --- fail-closed bootstrap ---------------------------------------------------


def test_start_fails_closed_when_no_admin_exists(tmp_path, monkeypatch, capsys):
    bank = tmp_path / "bank"

    def _run(app, host, port):  # pragma: no cover - must never be reached
        raise AssertionError("web app must not start without an admin")

    monkeypatch.setattr(webapp.uvicorn, "run", _run)
    with pytest.raises(SystemExit) as exc:
        webapp.main(["--bank", str(bank)])
    assert exc.value.code == 1
    out = capsys.readouterr().out
    assert "administrator" in out.lower()
    assert "--create-admin" in out


def test_create_admin_command_writes_only_hash(tmp_path, monkeypatch):
    bank = tmp_path / "bank"
    monkeypatch.setenv("CULEGERE_ADMIN_PASSWORD", "parola-mea")
    webapp.main(["--create-admin", "--bank", str(bank), "--admin-user", "admin"])
    assert core.verify_admin("admin", "parola-mea", bank)
    with Database(bank) as db:
        user = db.get_user("admin")
        assert user["password_hash"] != "parola-mea"
        assert "parola-mea" not in user["password_hash"]

    # Re-running for the same username is an error and does not overwrite.
    monkeypatch.setenv("CULEGERE_ADMIN_PASSWORD", "altă-parolă")
    with pytest.raises(SystemExit) as exc:
        webapp.main(["--create-admin", "--bank", str(bank)])
    assert exc.value.code == 1
    assert core.verify_admin("admin", "parola-mea", bank)


def test_start_serves_once_admin_exists(tmp_path, monkeypatch):
    bank = tmp_path / "bank"
    core.create_admin("admin", "password", bank)
    calls = {}

    def fake_run(app, host, port):
        calls["host"] = host
        calls["port"] = port

    monkeypatch.setattr(webapp.uvicorn, "run", fake_run)
    webapp.main(["--bank", str(bank), "--port", "8123"])
    assert calls == {"host": "127.0.0.1", "port": 8123}
