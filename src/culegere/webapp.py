"""Read-only FastAPI web app for browsing the bank and building worksheets.

Shows sources and their exercises with crop images and answers, and builds
printable Evaluare Națională sheets (subject + exercise number across all
sources) and personalised sheets (topics). No login, no editing. Every read
goes through the core layer.

Run:
    uv run python -m culegere.webapp [--bank bank] [--host 127.0.0.1] [--port 8000]
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from culegere import ai, chat, core, transcription
from culegere.core import (
    ITEM_TYPE_LABELS,
    Actor,
    NotFound,
    answer_key_text,
    list_exercises,
    list_sources,
    list_taxonomy,
    read_exercise,
)
from culegere.sheetstore import SheetStore

ROMAN = {1: "I", 2: "II", 3: "III"}
VIEWER = Actor("teacher")
TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "culegere_chat"
LOGIN_COOKIE = "culegere_session"
SESSION_LIFETIME_SECONDS = 7 * 24 * 60 * 60
SESSION_SECRET_ENV = "CULEGERE_SESSION_SECRET"
SESSION_SECRET_FILENAME = "session_secret.txt"


def _resolve_session_secret(secrets_dir: Path = Path("secrets")) -> str:
    """Resolve the session-signing secret: env var, then ``secrets/``, else generate."""
    value = os.environ.get(SESSION_SECRET_ENV)
    if value and value.strip():
        return value.strip()
    path = Path(secrets_dir) / SESSION_SECRET_FILENAME
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    return secrets.token_urlsafe(32)


def _session_signature(payload: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()


def _verify_session_cookie(cookie: str | None, secret: str) -> bool:
    """Return True when the signed session cookie is valid and not expired."""
    if not cookie or "." not in cookie:
        return False
    payload, signature = cookie.rsplit(".", 1)
    expected = _session_signature(payload, secret)
    if not hmac.compare_digest(signature, expected):
        return False
    try:
        expiry = int(payload)
    except ValueError:
        return False
    return expiry > int(time.time())


class _LoginRequired(Exception):
    """Raised by the login dependency for unauthenticated page requests."""


def _safe_next(raw: str | None) -> str:
    """Return a local path to redirect to after login, or "/" when unsafe/missing."""
    if not raw:
        return "/"
    candidate = raw.strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return "/"
    if any(ord(ch) < 32 for ch in candidate):
        return "/"
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc:
        return "/"
    return candidate


def _get_source(sources: list[dict], source_id: int) -> dict:
    for source in sources:
        if source["id"] == source_id:
            return source
    raise HTTPException(status_code=404, detail="Sursa nu a fost găsită.")


GRADE_ROMAN = {5: "V", 6: "VI", 7: "VII", 8: "VIII"}


def _topic_tree(nodes: list[dict]) -> list[dict]:
    """Build the selectable hierarchy (area -> ... -> detail) from taxonomy nodes."""
    by_parent: dict[str | None, list[dict]] = {}
    for node in nodes:
        by_parent.setdefault(node["parent_id"], []).append(node)

    def build(node: dict) -> dict:
        return {
            "id": node["id"],
            "name": node["name"],
            "level": node["level"],
            "is_leaf": node["is_leaf"],
            "grade": node["grade"],
            "grades": node["grades"],
            "children": [build(child) for child in by_parent.get(node["id"], [])],
        }

    return [build(node) for node in by_parent.get(None, [])]


def create_app(
    bank_dir: Path,
    chat_client=None,
    chat_models: list[str] | None = None,
) -> FastAPI:
    bank_dir = Path(bank_dir)
    images_root = (bank_dir / "images").resolve()
    mcp_sheets = SheetStore(bank_dir)
    session_secret = _resolve_session_secret()

    def _authenticated(request: Request) -> bool:
        return _verify_session_cookie(request.cookies.get(LOGIN_COOKIE), session_secret)

    def _template_context(request: Request) -> dict:
        return {"authenticated": _authenticated(request)}

    templates = Jinja2Templates(
        directory=str(TEMPLATES_DIR), context_processors=[_template_context]
    )
    templates.env.filters["format_generated_text"] = chat.format_generated_text
    templates.env.filters["render_transcription"] = transcription.render_transcription
    templates.env.filters["visible_choices"] = transcription.visible_choices
    templates.env.filters["parse_choices"] = chat.parse_choices
    templates.env.filters["answer_key_text"] = answer_key_text
    templates.env.globals["ITEM_TYPE_LABELS"] = ITEM_TYPE_LABELS
    templates.env.globals["GRADE_ROMAN"] = GRADE_ROMAN
    templates.env.globals["topic_names"] = core.topic_names
    models = chat.get_chat_models() if chat_models is None else list(chat_models)
    if not models:
        raise ValueError("at least one chat model is required")
    sessions: dict[str, chat.ChatSession] = {}
    sessions_lock = threading.Lock()

    app = FastAPI(title="Culegere")
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def _require_login(request: Request) -> None:
        if not _authenticated(request):
            raise _LoginRequired()

    @app.exception_handler(_LoginRequired)
    def _login_required_handler(request: Request, exc: _LoginRequired) -> RedirectResponse:
        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query}"
        if target == "/":
            return RedirectResponse("/login", status_code=303)
        return RedirectResponse(f"/login?{urlencode({'next': target})}", status_code=303)

    @app.get("/login")
    def login_page(request: Request):
        next_url = _safe_next(request.query_params.get("next"))
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": None, "username": "", "next": next_url if next_url != "/" else ""},
        )

    @app.post("/login")
    async def login_submit(request: Request):
        body = (await request.body()).decode("utf-8")
        form = parse_qs(body, keep_blank_values=True)
        username = (form.get("username") or [""])[0].strip()
        password = (form.get("password") or [""])[0]
        next_url = _safe_next((form.get("next") or [""])[0])
        if core.verify_admin(username, password, bank_dir):
            response = RedirectResponse(next_url, status_code=303)
            payload = str(int(time.time()) + SESSION_LIFETIME_SECONDS)
            response.set_cookie(
                LOGIN_COOKIE,
                f"{payload}.{_session_signature(payload, session_secret)}",
                httponly=True,
                samesite="lax",
                path="/",
            )
            return response
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "error": "Nume de utilizator sau parolă incorecte.",
                "username": username,
                "next": next_url if next_url != "/" else "",
            },
        )

    @app.get("/logout")
    @app.post("/logout")
    def logout():
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(LOGIN_COOKIE, path="/", httponly=True, samesite="lax")
        return response

    def _get_or_create_session(request: Request) -> tuple[str, chat.ChatSession]:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            with sessions_lock:
                existing = sessions.get(token)
            if existing is not None:
                return token, existing
        new_token = secrets.token_urlsafe(24)
        session = chat.ChatSession()
        with sessions_lock:
            sessions[new_token] = session
        return new_token, session

    def _existing_session(request: Request) -> chat.ChatSession | None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        with sessions_lock:
            return sessions.get(token)

    def _set_session_cookie(response, token: str):
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", path="/")
        return response

    def _redirect_home(token: str) -> RedirectResponse:
        response = RedirectResponse("/", status_code=303)
        return _set_session_cookie(response, token)

    def _friendly_ai_error(exc: Exception) -> str:
        if isinstance(exc, ai.MissingAPIKey):
            return (
                "Chatul nu este configurat: lipsește cheia API separată pentru chat "
                "(CULEGERE_CHAT_API_KEY sau secrets/chat_openrouter_api_key.txt)."
            )
        return "A apărut o problemă la comunicarea cu modelul AI. Încearcă din nou."

    def _make_chat_client(model: str):
        if chat_client is not None:
            return chat_client
        key = ai.get_chat_api_key()
        if not key:
            raise ai.MissingAPIKey("Cheia API separată pentru chat nu este configurată.")
        return ai.OpenRouterClient(api_key=key, model=model)

    def _display_messages(session: chat.ChatSession) -> list[dict]:
        result: list[dict] = []
        for message in session.messages:
            item = dict(message)
            sheet_id = item.get("sheet_id")
            snapshot = session.state.snapshots.get(sheet_id) if sheet_id else None
            item["entries"] = snapshot.entries if snapshot is not None else None
            item["is_current_sheet"] = False
            if message.get("role") == "assistant":
                item["content_html"] = chat.render_message_content(message.get("content") or "")
            result.append(item)
        current_sheet_id = session.state.current_sheet_id
        if current_sheet_id:
            for item in reversed(result):
                if item.get("sheet_id") == current_sheet_id:
                    item["is_current_sheet"] = True
                    break
        return result

    def _render_chat(
        request: Request,
        token: str,
        session: chat.ChatSession,
        error: str | None = None,
        status_code: int = 200,
    ):
        with session.lock:
            selected = session.selected_model
            if selected not in models:
                selected = models[0]
            messages = _display_messages(session)
            current_sheet_id = session.state.current_sheet_id
        response = templates.TemplateResponse(
            request,
            "chat.html",
            {
                "messages": messages,
                "models": models,
                "selected_model": selected,
                "current_sheet_id": current_sheet_id,
                "error": error,
            },
            status_code=status_code,
        )
        return _set_session_cookie(response, token)

    @app.get("/", dependencies=[Depends(_require_login)])
    def chat_home(request: Request):
        token, session = _get_or_create_session(request)
        return _render_chat(request, token, session)

    @app.post("/chat", dependencies=[Depends(_require_login)])
    async def chat_send(request: Request):
        raw_body = (await request.body()).decode("utf-8")
        form = parse_qs(raw_body, keep_blank_values=True)
        message = (form.get("message") or [""])[0].strip()
        submitted_model = (form.get("model") or [""])[0].strip()
        token, session = _get_or_create_session(request)
        with session.lock:
            selected_model = session.selected_model
        model = submitted_model or selected_model or models[0]
        if model not in models:
            return _render_chat(
                request,
                token,
                session,
                error="Modelul selectat nu este disponibil.",
                status_code=400,
            )
        if not message:
            return _redirect_home(token)
        with session.lock:
            session.selected_model = model

        def _process_message() -> None:
            with session.turn_lock:
                try:
                    client = _make_chat_client(model)
                    chat.run_chat_turn(bank_dir, session, message, model, client)
                except ai.AIError as exc:
                    chat.record_error(session, message, model, _friendly_ai_error(exc))

        await run_in_threadpool(_process_message)
        return _redirect_home(token)

    @app.post("/chat/reset", dependencies=[Depends(_require_login)])
    def chat_reset(request: Request):
        token, session = _get_or_create_session(request)
        with session.turn_lock:
            with session.lock:
                session.reset()
        return _redirect_home(token)

    def _answer_key_response(request: Request, entries: list[dict], back_url: str):
        return templates.TemplateResponse(
            request,
            "answer_key.html",
            {
                "entries": entries,
                "back_url": back_url,
            },
        )

    @app.get("/sheets/chat/{sheet_id}", dependencies=[Depends(_require_login)])
    def chat_sheet_page(request: Request, sheet_id: str):
        session = _existing_session(request)
        if session is None:
            raise HTTPException(status_code=404, detail="Fișa nu a fost găsită.")
        with session.lock:
            snapshot = session.state.snapshots.get(sheet_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="Fișa nu a fost găsită.")
        if request.query_params.get("answer_key") == "true":
            return _answer_key_response(request, snapshot.entries, f"/sheets/chat/{sheet_id}")
        return templates.TemplateResponse(
            request,
            "chat_sheet.html",
            {"entries": snapshot.entries},
        )

    @app.get("/sheets/chat/{sheet_id}/barem", dependencies=[Depends(_require_login)])
    def chat_answer_key_page(request: Request, sheet_id: str):
        session = _existing_session(request)
        if session is None:
            raise HTTPException(status_code=404, detail="Fișa nu a fost găsită.")
        with session.lock:
            snapshot = session.state.snapshots.get(sheet_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="Fișa nu a fost găsită.")
        return _answer_key_response(request, snapshot.entries, f"/sheets/chat/{sheet_id}")

    @app.get("/sheets/mcp/{sheet_id}", dependencies=[Depends(_require_login)])
    def mcp_sheet_page(request: Request, sheet_id: str):
        entries = mcp_sheets.load(sheet_id)
        if entries is None:
            raise HTTPException(status_code=404, detail="Fișa nu a fost găsită.")
        if request.query_params.get("answer_key") == "true":
            return _answer_key_response(request, entries, f"/sheets/mcp/{sheet_id}")
        return templates.TemplateResponse(
            request,
            "mcp_sheet.html",
            {"entries": entries},
        )

    @app.get("/sheets/mcp/{sheet_id}/barem", dependencies=[Depends(_require_login)])
    def mcp_answer_key_page(request: Request, sheet_id: str):
        entries = mcp_sheets.load(sheet_id)
        if entries is None:
            raise HTTPException(status_code=404, detail="Fișa nu a fost găsită.")
        return _answer_key_response(request, entries, f"/sheets/mcp/{sheet_id}")

    @app.get("/sources", dependencies=[Depends(_require_login)])
    def sources_page(request: Request):
        sources = list_sources(VIEWER, bank_dir)
        return templates.TemplateResponse(request, "sources.html", {"sources": sources})

    @app.get("/sources/{source_id}", dependencies=[Depends(_require_login)])
    def source_page(request: Request, source_id: int):
        sources = list_sources(VIEWER, bank_dir)
        source = _get_source(sources, source_id)
        exercises = list_exercises(VIEWER, bank_dir, source_id=source_id)
        by_subject: dict[int | None, list[dict]] = {}
        for exercise in exercises:
            by_subject.setdefault(exercise["subject"], []).append(exercise)
        groups = [
            {
                "subject": subject,
                "roman": ROMAN.get(subject) if subject is not None else None,
                "exercises": by_subject[subject],
            }
            for subject in sorted(by_subject, key=lambda value: (value is None, value or 0))
        ]
        return templates.TemplateResponse(
            request,
            "source.html",
            {"source": source, "groups": groups},
        )

    @app.get("/sources/{source_id}/exercises/{exercise_id}", dependencies=[Depends(_require_login)])
    def exercise_page(request: Request, source_id: int, exercise_id: int):
        sources = list_sources(VIEWER, bank_dir)
        source = _get_source(sources, source_id)
        try:
            exercise = read_exercise(VIEWER, bank_dir, exercise_id)
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if exercise["source_id"] != source_id:
            raise HTTPException(status_code=404, detail="Exercițiul nu a fost găsit.")
        return templates.TemplateResponse(
            request,
            "exercise.html",
            {
                "source": source,
                "exercise": exercise,
                "roman": ROMAN.get(exercise["subject"])
                if exercise["subject"] is not None
                else None,
            },
        )

    @app.get("/sheets/en", dependencies=[Depends(_require_login)])
    def en_sheet_page(
        request: Request,
        subject: str | None = None,
        number: str | None = None,
    ):
        if subject is None or number is None:
            return templates.TemplateResponse(
                request,
                "en_sheet_form.html",
                {
                    "roman": ROMAN,
                    "subjects": sorted(ROMAN),
                    "numbers": list(range(1, 7)),
                    "subject": None,
                    "number": None,
                },
            )
        try:
            subject_id = int(subject)
            number_id = int(number)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Subiect sau număr de exercițiu invalid."
            ) from exc
        if subject_id not in ROMAN or number_id not in range(1, 7):
            raise HTTPException(status_code=400, detail="Subiect sau număr de exercițiu invalid.")
        sources = {source["id"]: source for source in list_sources(VIEWER, bank_dir)}
        exercises = list_exercises(
            VIEWER,
            bank_dir,
            include_hidden=False,
            subject=subject_id,
            exercise_number=number_id,
        )
        entries = [
            {
                "exercise": exercise,
                "source": sources[exercise["source_id"]],
                "choices": chat.parse_choices(exercise.get("choices_json")),
            }
            for exercise in exercises
        ]
        return templates.TemplateResponse(
            request,
            "en_sheet.html",
            {
                "roman": ROMAN,
                "subjects": sorted(ROMAN),
                "numbers": list(range(1, 7)),
                "subject": subject_id,
                "number": number_id,
                "entries": entries,
            },
        )

    @app.get("/sheets/personalised", dependencies=[Depends(_require_login)])
    def personalised_page(request: Request):
        nodes = list_taxonomy(VIEWER, bank_dir)
        groups = _topic_tree(nodes)
        known = {node["id"] for node in nodes}
        selected_topics: list[str] = []
        for value in request.query_params.getlist("topics"):
            if value and value not in selected_topics:
                selected_topics.append(value)
        raw_grade = request.query_params.get("grade")
        grade: int | None = None
        if raw_grade:
            try:
                grade = int(raw_grade)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Clasă invalidă.") from exc
            if grade not in GRADE_ROMAN:
                raise HTTPException(status_code=400, detail="Clasă invalidă.")
        searched = bool(selected_topics) or grade is not None
        entries: list[dict] = []
        if searched:
            for topic_id in selected_topics:
                if topic_id not in known:
                    raise HTTPException(status_code=400, detail="Temă necunoscută.")
            exercises = core.search_sheet_exercises(
                VIEWER,
                bank_dir,
                topic_ids=selected_topics,
                grade=grade,
                include_hidden=False,
            )
            sources = {source["id"]: source for source in list_sources(VIEWER, bank_dir)}
            entries = [
                {
                    "exercise": exercise,
                    "source": sources[exercise["source_id"]],
                    "choices": chat.parse_choices(exercise.get("choices_json")),
                }
                for exercise in exercises
            ]
        return templates.TemplateResponse(
            request,
            "personalised_form.html",
            {
                "groups": groups,
                "selected_topics": selected_topics,
                "grade": grade,
                "grades": sorted(GRADE_ROMAN),
                "searched": searched,
                "entries": entries,
            },
        )

    @app.get("/sheets/personalised/sheet", dependencies=[Depends(_require_login)])
    def personalised_sheet(request: Request):
        ids: list[int] = []
        for value in request.query_params.getlist("exercises"):
            try:
                exercise_id = int(value)
            except ValueError:
                continue
            if exercise_id not in ids:
                ids.append(exercise_id)
        sources = {source["id"]: source for source in list_sources(VIEWER, bank_dir)}
        entries: list[dict] = []
        for exercise_id in ids:
            try:
                exercise = read_exercise(VIEWER, bank_dir, exercise_id)
            except NotFound:
                continue
            if exercise["hidden"]:
                continue
            entries.append(
                {
                    "exercise": exercise,
                    "source": sources[exercise["source_id"]],
                    "choices": chat.parse_choices(exercise.get("choices_json")),
                }
            )
        entries.sort(
            key=lambda entry: (
                entry["exercise"]["source_id"],
                entry["exercise"].get("position") or 0,
                entry["exercise"]["id"],
            )
        )
        return templates.TemplateResponse(
            request,
            "personalised_sheet.html",
            {"entries": entries},
        )

    @app.get("/images/{image_path:path}")
    def image_file(request: Request, image_path: str) -> FileResponse:
        if not _authenticated(request):
            raise HTTPException(status_code=404, detail="Imaginea nu a fost găsită.")
        candidate = (images_root / image_path).resolve()
        if not candidate.is_relative_to(images_root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Imaginea nu a fost găsită.")
        return FileResponse(candidate)

    return app


def _lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return str(sock.getsockname()[0])
    except OSError:
        return None


def _create_admin_cli(args: argparse.Namespace) -> None:
    password = os.environ.get("CULEGERE_ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Parola administratorului: ")
    try:
        core.create_admin(args.admin_user, password, args.bank)
    except (core.CulegereError, ValueError) as exc:
        print(f"Eroare: {exc}", flush=True)
        raise SystemExit(1) from None
    print(f"Administratorul {args.admin_user!r} a fost creat.", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="culegere-web", description="Culegere: aplicație web (bancă și fișe)"
    )
    parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    parser.add_argument("--host", default="127.0.0.1", help="adresa de ascultare")
    parser.add_argument("--port", type=int, default=8000, help="portul")
    parser.add_argument(
        "--lan",
        action="store_true",
        help="ascultă pe rețeaua locală și afișează un link partajabil",
    )
    parser.add_argument(
        "--create-admin",
        action="store_true",
        help="creează contul de administrator, apoi iese",
    )
    parser.add_argument(
        "--admin-user",
        default="admin",
        help="numele contului de administrator (implicit „admin”)",
    )
    args = parser.parse_args(argv)
    if args.create_admin:
        _create_admin_cli(args)
        return
    if not core.admin_exists(args.bank):
        print(
            "Banca nu are niciun cont de administrator. Creează unul cu: "
            "`uv run python -m culegere.webapp --bank bank --create-admin`.",
            flush=True,
        )
        raise SystemExit(1)
    if args.lan:
        args.host = "0.0.0.0"
        ip = _lan_ip()
        if ip:
            print(f"Link rețea locală: http://{ip}:{args.port}/", flush=True)
        else:
            print("Nu am putut determina adresa IP locală.", flush=True)
    uvicorn.run(create_app(args.bank), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
