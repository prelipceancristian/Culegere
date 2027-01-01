"""Command line interface for the core.

Run examples:
    uv run python -m culegere.cli import samples/Model_EN_2021.pdf --bank bank
    uv run python -m culegere.cli import samples/Iasi_EN_2013.pdf --bank bank --enrich
    uv run python -m culegere.cli list --bank bank
    uv run python -m culegere.cli enrich --bank bank
    uv run python -m culegere.cli import-typed exercises.json --bank bank --enrich
    uv run python -m culegere.cli search --bank bank --topic A1.2.b.1.1
    uv run python -m culegere.cli import-manual manual.pdf --section 1.1 --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from culegere import ai, core, enrichment, ingestion, manual
from culegere.core import (
    ADMIN,
    CulegereError,
    ImportSummary,
    UnsupportedFormat,
    import_pdf,
    list_exercises,
    list_sources,
)

ROMAN = {1: "I", 2: "II", 3: "III"}


def _collect_pdfs(paths: list[Path]) -> list[Path]:
    """Expand files and directories into an ordered list of PDF paths."""
    pdfs: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        if path.is_dir():
            candidates = sorted(
                p for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"
            )
        else:
            candidates = [path]
        for candidate in candidates:
            key = candidate.resolve()
            if key not in seen:
                seen.add(key)
                pdfs.append(candidate)
    return pdfs


def positive_int(value: str) -> int:
    """Argparse type accepting only integers of at least 1."""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"număr întreg pozitiv: {value!r}") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("valoarea trebuie să fie cel puțin 1")
    return number


def _require_key_for_enrichment() -> bool:
    try:
        ai.OpenRouterClient().verify()
    except ai.AIError as exc:
        print(f"Eroare: {exc}")
        return False
    return True


def _print_summary(summary: ImportSummary) -> None:
    if summary.already_imported:
        verb = (
            "Adăugat la sursa existentă"
            if summary.exercises_created and not summary.exercises_updated
            else "Reimportat"
        )
    else:
        verb = "Importat"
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


def _print_enrichment(summary: enrichment.EnrichmentSummary) -> None:
    print(
        f"Îmbogățire: {summary.enriched}/{summary.examined} exerciții, "
        f"{summary.failed} erori, cost ${summary.cost_usd:.5f}"
    )
    if summary.stopped_at_cost_limit:
        print("Limita de cost a fost atinsă; rularea s-a oprit.")
    if summary.skipped_edited or summary.skipped_completed or summary.skipped_empty:
        print(
            "Sărite: "
            f"{summary.skipped_completed} complete, "
            f"{summary.skipped_edited} editate, "
            f"{summary.skipped_empty} fără conținut"
        )


def _enrichment_progress(index: int, total: int, exercise: dict) -> None:
    label = (
        f"Subiectul {ROMAN[exercise['subject']]}, exercițiul {exercise['exercise_number']}"
        if exercise.get("subject") is not None
        else f"Exercițiul {exercise.get('position')}"
    )
    print(
        f"[{index}/{total}] sursa {exercise['source_id']}: {label}",
        file=sys.stderr,
        flush=True,
    )


def _summary_for_existing(bank_dir: Path, pdf_path: Path, source_hash: str) -> ImportSummary | None:
    existing = core.find_source_by_sha256(ADMIN, bank_dir, source_hash)
    if existing is None:
        return None
    exercises = list_exercises(ADMIN, bank_dir, source_id=existing["id"])
    return ImportSummary(
        source_id=existing["id"],
        filename=pdf_path.name,
        sha256=source_hash,
        already_imported=True,
        exercise_count=len(exercises),
        letter_answers=0,
        image_answers=0,
        no_answer=len(exercises),
        exercises_updated=len(exercises),
    )


def _import_one_pdf(
    pdf: Path,
    bank_dir: Path,
    args: argparse.Namespace,
    budget: ai.CostBudget,
) -> ImportSummary | None:
    """Import one PDF, falling back to AI segmentation on UnsupportedFormat."""
    try:
        return import_pdf(ADMIN, bank_dir, pdf, scale=args.scale)
    except UnsupportedFormat:
        pass
    except CulegereError as exc:
        print(f"Eroare: {exc}")
        return None

    try:
        plan = ingestion.plan_pdf(
            ADMIN,
            bank_dir,
            pdf,
            scale=args.scale,
            max_cost=args.max_cost,
            budget=budget,
        )
    except (ai.AIError, CulegereError) as exc:
        print(f"Eroare: {pdf.name}: {exc}")
        return None
    if plan.already_imported:
        return _summary_for_existing(bank_dir, pdf, plan.source_hash)
    try:
        return core.commit_plan(ADMIN, bank_dir, plan)
    except CulegereError as exc:
        print(f"Eroare: {pdf.name}: {exc}")
        return None


def _cmd_import(args: argparse.Namespace) -> int:
    if args.enrich and not _require_key_for_enrichment():
        return 1
    pdfs = _collect_pdfs(args.paths)
    if not pdfs:
        print("Niciun PDF găsit.")
        return 1

    budget = ai.CostBudget(max_cost=args.max_cost)
    imported = 0
    failures = 0
    total_exercises = 0
    had_enrichment_error = False
    for pdf in pdfs:
        summary = _import_one_pdf(pdf, args.bank, args, budget)
        if summary is None:
            failures += 1
            continue
        imported += 1
        total_exercises += summary.exercise_count
        _print_summary(summary)
        if args.enrich:
            try:
                enriched = enrichment.enrich_exercises(
                    ADMIN,
                    args.bank,
                    source_id=summary.source_id,
                    max_cost=args.max_cost,
                    budget=budget,
                    progress=_enrichment_progress,
                )
            except ai.AIError as exc:
                print(f"Eroare: {exc}")
                had_enrichment_error = True
                continue
            _print_enrichment(enriched)
            if enriched.failed or enriched.stopped_at_cost_limit:
                had_enrichment_error = True
    if len(pdfs) > 1:
        print(
            f"Total: {len(pdfs)} fișiere, {imported} importate, "
            f"{failures} erori, {total_exercises} exerciții"
        )
    return 1 if failures or had_enrichment_error else 0


def _describe_answer(exercise: dict) -> str:
    kind = exercise["answer_kind"]
    if kind == "letter":
        return f"litera {exercise['answer_letter']}"
    if kind == "image":
        return "imagine"
    return "—"


def _exercise_label(exercise: dict) -> str:
    if exercise["subject"] is not None and exercise["exercise_number"] is not None:
        return f"Subiectul {ROMAN[exercise['subject']]}, exercițiul {exercise['exercise_number']}"
    number = exercise.get("number_label")
    label = f"Exercițiul {number if number is not None else exercise.get('position')}"
    if exercise.get("section_label"):
        label = f"{exercise['section_label']}, {label}"
    return label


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
        by_subject: dict[int | None, list[dict]] = {}
        for exercise in exercises:
            by_subject.setdefault(exercise["subject"], []).append(exercise)
        for subject in sorted(by_subject, key=lambda value: (value is None, value or 0)):
            if subject is not None:
                print(f"  Subiectul {ROMAN[subject]}")
            else:
                print("  Exerciții")
            for exercise in by_subject[subject]:
                images = ", ".join(
                    f"{Path(image['filename']).name} (p. {image['page']})"
                    for image in exercise["images"]
                )
                hidden = " [ascuns]" if exercise["hidden"] else ""
                edited = " [editat]" if exercise["edited_by_user"] else ""
                topics = ", ".join(core.topic_names(exercise))
                topic_text = f"; teme: {topics}" if topics else "; teme: —"
                transcription = (
                    "transcriere: da" if exercise.get("transcription_latex") else "transcriere: nu"
                )
                if exercise["exercise_number"] is not None:
                    label = f"{exercise['exercise_number']}. "
                elif exercise.get("number_label") is not None:
                    section = (
                        f"{exercise['section_label']} — " if exercise.get("section_label") else ""
                    )
                    label = f"{section}{exercise['number_label']}. "
                else:
                    label = f"{exercise.get('position')}. "
                print(
                    f"    {label}"
                    f"răspuns: {_describe_answer(exercise)}; imagini: {images}"
                    f"{topic_text}; {transcription}{hidden}{edited}"
                )
    return 0


def _cmd_enrich(args: argparse.Namespace) -> int:
    if not _require_key_for_enrichment():
        return 1
    try:
        summary = enrichment.enrich_exercises(
            ADMIN,
            args.bank,
            source_id=args.source,
            force=args.force,
            max_cost=args.max_cost,
            budget=ai.CostBudget(max_cost=args.max_cost),
            progress=_enrichment_progress,
            batch_size=args.batch_size,
            retranscribe=args.retranscribe,
        )
    except ai.AIError as exc:
        print(f"Eroare: {exc}")
        return 1
    _print_enrichment(summary)
    return 1 if summary.failed or summary.stopped_at_cost_limit else 0


def _cmd_import_typed(args: argparse.Namespace) -> int:
    if args.enrich and not _require_key_for_enrichment():
        return 1
    try:
        plan = ingestion.plan_typed(ADMIN, args.bank, args.file)
        summary = core.commit_plan(ADMIN, args.bank, plan)
    except (CulegereError, ai.AIError) as exc:
        print(f"Eroare: {exc}")
        return 1
    _print_summary(summary)
    if args.enrich:
        try:
            enriched = enrichment.enrich_exercises(
                ADMIN,
                args.bank,
                source_id=summary.source_id,
                max_cost=args.max_cost,
                budget=ai.CostBudget(max_cost=args.max_cost),
                progress=_enrichment_progress,
            )
        except ai.AIError as exc:
            print(f"Eroare: {exc}")
            return 1
        _print_enrichment(enriched)
        return 1 if enriched.failed or enriched.stopped_at_cost_limit else 0
    return 0


def _cmd_import_manual(args: argparse.Namespace) -> int:
    if args.dry_run:
        try:
            plan = manual.parse_section(args.pdf, args.section, scale=args.scale)
        except manual.ManualError as exc:
            print(f"Eroare: {exc}")
            return 1
        out_dir = args.out if args.out is not None else Path("out") / f"manual-{plan.section}"
        try:
            written = manual.write_preview(plan, out_dir)
        except OSError as exc:
            print(f"Eroare: nu am putut scrie previzualizarea: {exc}")
            return 1
        counts: dict[str, int] = {}
        for exercise in plan.exercises:
            counts[exercise.part] = counts.get(exercise.part, 0) + 1
        print(
            f"Secțiunea {plan.section}: {len(plan.pages)} pagini, {len(plan.exercises)} exerciții"
        )
        print("  " + ", ".join(f"{part}: {count}" for part, count in counts.items()))
        print(f"Previzualizare: {out_dir} ({len(written) - 1} imagini + index.html)")
        return 0
    if args.enrich and not _require_key_for_enrichment():
        return 1
    try:
        summary = core.import_manual(
            ADMIN,
            args.bank,
            args.pdf,
            args.section,
            scale=args.scale,
            topic_ids=args.topic,
        )
    except (manual.ManualError, CulegereError, ValueError) as exc:
        print(f"Eroare: {exc}")
        return 1
    _print_summary(summary)
    if args.enrich:
        try:
            enriched = enrichment.enrich_exercises(
                ADMIN,
                args.bank,
                source_id=summary.source_id,
                max_cost=args.max_cost,
                budget=ai.CostBudget(max_cost=args.max_cost),
                progress=_enrichment_progress,
            )
        except ai.AIError as exc:
            print(f"Eroare: {exc}")
            return 1
        _print_enrichment(enriched)
        return 1 if enriched.failed or enriched.stopped_at_cost_limit else 0
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    try:
        exercises = core.search_exercises(
            ADMIN,
            args.bank,
            topic_id=args.topic,
            grade=args.grade,
            source_format=args.format,
            include_hidden=args.include_hidden,
        )
    except (ValueError, CulegereError) as exc:
        print(f"Eroare: {exc}")
        return 1
    if not exercises:
        print("Niciun exercițiu găsit.")
        return 0
    for exercise in exercises:
        topics = ", ".join(core.topic_names(exercise))
        transcription = (exercise["transcription_latex"] or "").replace("\n", " ").strip()
        preview = transcription[:100] + ("…" if len(transcription) > 100 else "")
        print(
            f"[{exercise.get('source_filename', exercise['source_id'])}] "
            f"{_exercise_label(exercise)}"
            + (f" — teme: {topics}" if topics else "")
            + (f" — {preview}" if preview else "")
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="culegere", description="Culegere: bancă de exerciții de matematică"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_parser = subparsers.add_parser(
        "import", help="importă examene PDF (fișiere sau directoare) în bancă"
    )
    import_parser.add_argument(
        "paths", nargs="+", type=Path, help="fișiere PDF sau directoare cu PDF-uri de importat"
    )
    import_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    import_parser.add_argument(
        "--scale", type=float, default=3.0, help="rezoluția de randare (implicit 3.0)"
    )
    import_parser.add_argument(
        "--enrich", action="store_true", help="îmbogățește exercițiile cu AI după import"
    )
    import_parser.add_argument(
        "--max-cost",
        type=float,
        default=0.25,
        help="limita de cost pe comandă, în USD (implicit 0.25)",
    )
    import_parser.set_defaults(func=_cmd_import)

    list_parser = subparsers.add_parser("list", help="afișează conținutul băncii")
    list_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    list_parser.add_argument("--source", type=int, default=None, help="doar sursa cu acest id")
    list_parser.set_defaults(func=_cmd_list)

    enrich_parser = subparsers.add_parser(
        "enrich", help="adaugă transcrieri și teme exercițiilor existente"
    )
    enrich_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    enrich_parser.add_argument("--source", type=int, default=None, help="doar sursa cu acest id")
    enrich_parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "reetichetează din textul existent și exercițiile deja complete, "
            "fără a le retranscrie (folosește --retranscribe pentru transcriere nouă)"
        ),
    )
    enrich_parser.add_argument(
        "--retranscribe",
        action="store_true",
        help="retranscrie din imagini și exercițiile care au deja transcriere",
    )
    enrich_parser.add_argument(
        "--batch-size",
        type=positive_int,
        default=enrichment.DEFAULT_BATCH_SIZE,
        help=(
            "numărul de exerciții clasificate într-o singură cerere AI "
            f"(implicit {enrichment.DEFAULT_BATCH_SIZE})"
        ),
    )
    enrich_parser.add_argument(
        "--max-cost",
        type=float,
        default=0.25,
        help="limita de cost pe comandă, în USD (implicit 0.25)",
    )
    enrich_parser.set_defaults(func=_cmd_enrich)

    typed_parser = subparsers.add_parser(
        "import-typed", help="importă exerciții scrise în text/LaTeX dintr-un fișier JSON"
    )
    typed_parser.add_argument("file", type=Path, help="fișier JSON cu exerciții")
    typed_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    typed_parser.add_argument(
        "--enrich", action="store_true", help="clasifică exercițiile cu AI după import"
    )
    typed_parser.add_argument(
        "--max-cost",
        type=float,
        default=0.25,
        help="limita de cost pe comandă, în USD (implicit 0.25)",
    )
    typed_parser.set_defaults(func=_cmd_import_typed)

    manual_parser = subparsers.add_parser(
        "import-manual",
        help="importă o secțiune dintr-un manual (sau previzualizează cu --dry-run)",
    )
    manual_parser.add_argument("pdf", type=Path, help="fișierul PDF al manualului")
    manual_parser.add_argument("--section", required=True, help="secțiunea, de ex. 1.1")
    manual_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="scrie doar previzualizarea (imagini + index.html), fără import",
    )
    manual_parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="directorul previzualizării (implicit out/manual-<secțiune>)",
    )
    manual_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    manual_parser.add_argument(
        "--enrich", action="store_true", help="îmbogățește exercițiile cu AI după import"
    )
    manual_parser.add_argument(
        "--max-cost",
        type=float,
        default=0.25,
        help="limita de cost pe comandă, în USD (implicit 0.25)",
    )
    manual_parser.add_argument(
        "--topic",
        action="append",
        default=[],
        help=(
            "ID temă (frunză sau grup) de atașat tuturor exercițiilor importate, "
            "de ex. A1.2.b.1.1 (repetabil)"
        ),
    )
    manual_parser.add_argument(
        "--scale", type=float, default=3.0, help="rezoluția de randare (implicit 3.0)"
    )
    manual_parser.set_defaults(func=_cmd_import_manual)

    search_parser = subparsers.add_parser(
        "search", help="caută exerciții după temă, clasă sau format"
    )
    search_parser.add_argument("--bank", type=Path, default=Path("bank"), help="directorul băncii")
    search_parser.add_argument(
        "--topic", type=str, default=None, help="ID temă (frunză sau grup), de ex. A1.2.b.1.1"
    )
    search_parser.add_argument("--grade", type=int, default=None, help="clasa (5-8)")
    search_parser.add_argument(
        "--format",
        dest="format",
        choices=["current", "ai_pdf", "typed", "manual"],
        default=None,
        help="formatul sursei",
    )
    search_parser.add_argument(
        "--include-hidden", action="store_true", help="include exercițiile ascunse"
    )
    search_parser.set_defaults(func=_cmd_search)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
