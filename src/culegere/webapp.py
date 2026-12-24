"""Read-only FastAPI web app for browsing the bank and building Evaluare Națională sheets.

Shows sources and their exercises with crop images and answers, and builds
printable Evaluare Națională sheets (subject + exercise number across all
sources). No login, no editing. Every read goes through the core layer.

Run:
    uv run python -m culegere.webapp [--bank bank] [--host 127.0.0.1] [--port 8000]
"""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from culegere.core import Actor, NotFound, list_exercises, list_sources, read_exercise

ROMAN = {1: "I", 2: "II", 3: "III"}
VIEWER = Actor("teacher")
TEMPLATES_DIR = Path(__file__).parent / "templates"


def _get_source(sources: list[dict], source_id: int) -> dict:
    for source in sources:
        if source["id"] == source_id:
            return source
    raise HTTPException(status_code=404, detail="Sursa nu a fost găsită.")


def create_app(bank_dir: Path) -> FastAPI:
    bank_dir = Path(bank_dir)
    images_root = (bank_dir / "images").resolve()
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    app = FastAPI(title="Culegere")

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
        by_subject: dict[int, list[dict]] = {}
        for exercise in exercises:
            by_subject.setdefault(exercise["subject"], []).append(exercise)
        groups = [
            {"subject": subject, "roman": ROMAN[subject], "exercises": by_subject[subject]}
            for subject in sorted(by_subject)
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
                "roman": ROMAN[exercise["subject"]],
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

    @app.get("/images/{image_path:path}")
    def image_file(image_path: str) -> FileResponse:
        candidate = (images_root / image_path).resolve()
        if not candidate.is_relative_to(images_root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Imaginea nu a fost găsită.")
        return FileResponse(candidate)

    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="culegere-web", description="Culegere: demo de vizualizare a băncii"
    )
    parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    parser.add_argument("--host", default="127.0.0.1", help="adresa de ascultare")
    parser.add_argument("--port", type=int, default=8000, help="portul")
    args = parser.parse_args(argv)
    uvicorn.run(create_app(args.bank), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
