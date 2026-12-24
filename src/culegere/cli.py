"""Small command line interface for the core, before the web app exists.

Run:
    uv run python -m culegere.cli import samples/Model_EN_2021.pdf [--bank bank]
    uv run python -m culegere.cli list [--bank bank]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from culegere.core import ADMIN, CulegereError, import_pdf, list_exercises, list_sources

ROMAN = {1: "I", 2: "II", 3: "III"}


def _cmd_import(args: argparse.Namespace) -> int:
    try:
        summary = import_pdf(ADMIN, args.bank, args.pdf)
    except CulegereError as exc:
        print(f"Eroare: {exc}")
        return 1
    verb = "Reimportat" if summary.already_imported else "Importat"
    print(f"{verb}: {summary.filename} (sursa {summary.source_id})")
    print(f"Exerciții: {summary.exercise_count}")
    print(
        "Răspunsuri: "
        f"{summary.letter_answers} litere, "
        f"{summary.image_answers} imagini, "
        f"{summary.no_answer} lipsă"
    )
    if summary.already_imported:
        print(
            "Actualizare: "
            f"{summary.exercises_created} create, "
            f"{summary.exercises_updated} actualizate, "
            f"{summary.exercises_kept_edited} păstrate (editate), "
            f"{summary.exercises_kept_orphaned} păstrate (orfane)"
        )
    return 0


def _describe_answer(exercise: dict) -> str:
    kind = exercise["answer_kind"]
    if kind == "letter":
        return f"litera {exercise['answer_letter']}"
    if kind == "image":
        return "imagine"
    return "—"


def _cmd_list(args: argparse.Namespace) -> int:
    try:
        sources = list_sources(ADMIN, args.bank)
    except CulegereError as exc:
        print(f"Eroare: {exc}")
        return 1
    print(f"Bancă: {args.bank}")
    if not sources:
        print("Nicio sursă importată.")
        return 0
    print(f"Surse: {len(sources)}")
    for source in sources:
        print(
            f"[{source['id']}] {source['filename']} — "
            f"{source['page_count']} pagini, {source['exercise_count']} exerciții, "
            f"importat {source['imported_at']}"
        )
        if args.source is not None and source["id"] != args.source:
            continue
        exercises = list_exercises(ADMIN, args.bank, source_id=source["id"])
        by_subject: dict[int, list[dict]] = {}
        for exercise in exercises:
            by_subject.setdefault(exercise["subject"], []).append(exercise)
        for subject in sorted(by_subject):
            print(f"  Subiectul {ROMAN[subject]}")
            for exercise in by_subject[subject]:
                images = ", ".join(
                    f"{Path(image['filename']).name} (p. {image['page']})"
                    for image in exercise["images"]
                )
                hidden = " [ascuns]" if exercise["hidden"] else ""
                edited = " [editat]" if exercise["edited_by_user"] else ""
                print(
                    f"    {exercise['exercise_number']}. "
                    f"răspuns: {_describe_answer(exercise)}; imagini: {images}"
                    f"{hidden}{edited}"
                )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="culegere", description="Culegere: bancă de exerciții de matematică"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_parser = subparsers.add_parser("import", help="importă un examen PDF în bancă")
    import_parser.add_argument("pdf", type=Path, help="fișierul PDF de importat")
    import_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    import_parser.set_defaults(func=_cmd_import)

    list_parser = subparsers.add_parser("list", help="afișează conținutul băncii")
    list_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    list_parser.add_argument("--source", type=int, default=None, help="doar sursa cu acest id")
    list_parser.set_defaults(func=_cmd_list)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
