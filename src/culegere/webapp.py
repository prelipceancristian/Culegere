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
import socket
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from culegere.core import (
    Actor,
    NotFound,
    list_exercises,
    list_exercises_by_topics,
    list_sources,
    list_taxonomy,
    read_exercise,
)

ROMAN = {1: "I", 2: "II", 3: "III"}
VIEWER = Actor("teacher")
TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"


def _get_source(sources: list[dict], source_id: int) -> dict:
    for source in sources:
        if source["id"] == source_id:
            return source
    raise HTTPException(status_code=404, detail="Sursa nu a fost găsită.")


GRADE_ROMAN = {5: "V", 6: "VI", 7: "VII", 8: "VIII"}


def _topic_groups(taxonomy: list[dict]) -> list[dict]:
    grades: dict[int, dict[int, dict]] = {}
    for topic in taxonomy:
        grade_units = grades.setdefault(topic["grade"], {})
        unit = grade_units.setdefault(
            topic["unit_id"],
            {"unit_id": topic["unit_id"], "name": topic["unit_name"], "topics": []},
        )
        unit["topics"].append({"id": topic["id"], "name": topic["name"]})
    return [
        {
            "grade": grade,
            "label": f"Clasa a {GRADE_ROMAN[grade]}-a",
            "units": [units[unit_id] for unit_id in sorted(units)],
        }
        for grade, units in sorted(grades.items())
    ]


def create_app(bank_dir: Path) -> FastAPI:
    bank_dir = Path(bank_dir)
    images_root = (bank_dir / "images").resolve()
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    app = FastAPI(title="Culegere")
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    def index() -> RedirectResponse:
        return RedirectResponse("/sources")

    @app.get("/sources")
    def sources_page(request: Request):
        sources = list_sources(VIEWER, bank_dir)
        return templates.TemplateResponse(request, "sources.html", {"sources": sources})

    @app.get("/sources/{source_id}")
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

    @app.get("/sources/{source_id}/exercises/{exercise_id}")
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

    @app.get("/sheets/en")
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
            {"exercise": exercise, "source": sources[exercise["source_id"]]}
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

    @app.get("/sheets/personalised")
    def personalised_page(request: Request):
        taxonomy = list_taxonomy(VIEWER, bank_dir)
        groups = _topic_groups(taxonomy)
        selected_topics: list[str] = []
        for value in request.query_params.getlist("topics"):
            if value and value not in selected_topics:
                selected_topics.append(value)
        entries: list[dict] = []
        if selected_topics:
            known = {topic["id"] for topic in taxonomy}
            for topic_id in selected_topics:
                if topic_id not in known:
                    raise HTTPException(status_code=400, detail="Temă necunoscută.")
            exercises = list_exercises_by_topics(
                VIEWER, bank_dir, selected_topics, include_hidden=False
            )
            sources = {source["id"]: source for source in list_sources(VIEWER, bank_dir)}
            entries = [
                {"exercise": exercise, "source": sources[exercise["source_id"]]}
                for exercise in exercises
            ]
        return templates.TemplateResponse(
            request,
            "personalised_form.html",
            {
                "groups": groups,
                "selected_topics": selected_topics,
                "entries": entries,
            },
        )

    @app.get("/sheets/personalised/sheet")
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
            entries.append({"exercise": exercise, "source": sources[exercise["source_id"]]})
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
    def image_file(image_path: str) -> FileResponse:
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
    args = parser.parse_args(argv)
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
