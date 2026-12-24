"""Core operations for the bank: import, browse, edit, permissions.

Everything that changes the bank takes an acting actor and checks permission
before touching the database. The web app, CLI and MCP server only call these
functions; they never use the database module directly.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pypdfium2 as pdfium

from culegere.db import ORIGINALS_DIR, Database
from culegere.splitter import SplitExercise, SplitResult, split_pdf

ROLES = ("admin", "teacher")
EDITABLE_FIELDS = {
    "transcription_latex",
    "choices_json",
    "answer_kind",
    "answer_letter",
    "answer_image_file",
}


class CulegereError(Exception):
    """Base error for core operations."""


class PermissionDenied(CulegereError):
    """The acting role is not allowed to do this operation."""


class InvalidPDF(CulegereError):
    """The file is missing or not a readable PDF."""


class UnsupportedFormat(CulegereError):
    """The PDF is not a current-format exam (6 + 6 + 6 exercises)."""


class NotFound(CulegereError):
    """The requested source or exercise does not exist."""


@dataclass(frozen=True)
class Actor:
    role: str

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"unknown role: {self.role!r}")


ADMIN = Actor("admin")


@dataclass
class ImportSummary:
    source_id: int
    filename: str
    sha256: str
    already_imported: bool
    exercise_count: int
    letter_answers: int
    image_answers: int
    no_answer: int
    exercises_created: int = 0
    exercises_updated: int = 0
    exercises_kept_edited: int = 0
    exercises_kept_orphaned: int = 0


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


ACTION_LABELS = {
    "import": "să importe",
    "edit": "să editeze",
    "hide": "să ascundă sau să arate",
    "delete": "să șteargă",
}


def _require_admin(actor: Actor, action: str) -> None:
    if actor.role != "admin":
        label = ACTION_LABELS.get(action, action)
        raise PermissionDenied(f"Rolul {actor.role!r} nu are voie {label}.")


def _check_actor(actor: Actor) -> None:
    if not isinstance(actor, Actor):
        raise TypeError("actor must be an Actor")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_pdf(path: Path) -> int:
    """Check the file is a readable PDF and return its page count."""
    if not path.is_file():
        raise InvalidPDF(f"Fișierul nu există: {path}")
    try:
        doc = pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise InvalidPDF(f"Fișierul nu este un PDF citibil: {path}") from exc
    try:
        page_count = len(doc)
    finally:
        doc.close()
    if page_count == 0:
        raise InvalidPDF(f"PDF-ul nu are pagini: {path}")
    return page_count


CURRENT_FORMAT_KEYS = {(subject, number) for subject in (1, 2, 3) for number in range(1, 7)}


def _validate_split(pdf_path: Path, split: SplitResult) -> None:
    keys = [(exercise.subject, exercise.number) for exercise in split.exercises]
    if len(keys) != len(set(keys)) or set(keys) != CURRENT_FORMAT_KEYS:
        raise UnsupportedFormat(
            f"PDF-ul nu are formatul curent (18 exerciții, câte 6 pe subiect): {pdf_path.name}"
        )


def _image_dir(bank_dir: Path, source_id: int) -> Path:
    return bank_dir / "images" / str(source_id)


def _image_paths(subject: int, number: int, exercise: SplitExercise) -> list[str]:
    """Return bank-relative image paths for an exercise."""
    if len(exercise.images) == 1:
        return [f"s{subject}-ex-{number:02d}.png"]
    return [
        f"s{subject}-ex-{number:02d}-part{part}.png" for part in range(1, len(exercise.images) + 1)
    ]


def _answer_image_name(number: int) -> str:
    return f"s3-ex-{number:02d}-answer.png"


def _relative_image_path(source_id: int, name: str) -> str:
    return (Path("images") / str(source_id) / name).as_posix()


def _answer_image_path(source_id: int, exercise: SplitExercise) -> str | None:
    if exercise.answer is not None and exercise.answer.kind == "image":
        return _relative_image_path(source_id, _answer_image_name(exercise.number))
    return None


def _write_exercise_assets(
    bank_dir: Path, source_id: int, exercise: SplitExercise
) -> tuple[list[dict], str | None]:
    """Save crop and answer image files. Returns the exercise_images rows."""
    folder = _image_dir(bank_dir, source_id)
    folder.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    names = _image_paths(exercise.subject, exercise.number, exercise)
    for name, image in zip(names, exercise.images, strict=True):
        image.image.save(folder / name)
        rows.append(
            {
                "part": image.part,
                "filename": _relative_image_path(source_id, name),
                "page": image.page,
                "bbox_x": image.bbox_x,
                "bbox_y": image.bbox_y,
                "bbox_width": image.bbox_width,
                "bbox_height": image.bbox_height,
            }
        )
    if exercise.answer is not None and exercise.answer.kind == "image" and exercise.answer.image:
        exercise.answer.image.save(folder / _answer_image_name(exercise.number))
    return rows


def _answer_columns(
    exercise: SplitExercise, answer_image_path: str | None
) -> tuple[str | None, str | None, str | None]:
    if exercise.answer is None:
        return None, None, None
    if exercise.answer.kind == "letter":
        return "letter", exercise.answer.letter, None
    return "image", None, answer_image_path


def _answer_counts(exercises: list[SplitExercise]) -> tuple[int, int, int]:
    letters = sum(1 for e in exercises if e.answer and e.answer.kind == "letter")
    images = sum(1 for e in exercises if e.answer and e.answer.kind == "image")
    none = sum(1 for e in exercises if e.answer is None)
    return letters, images, none


def import_pdf(actor: Actor, bank_dir: Path, pdf_path: Path, scale: float = 3.0) -> ImportSummary:
    """Import one current-format exam PDF into the bank (admin only)."""
    _require_admin(actor, "import")
    bank_dir = Path(bank_dir)
    pdf_path = Path(pdf_path)
    _validate_pdf(pdf_path)
    sha256 = _sha256(pdf_path)
    # Split before touching the bank so a split failure leaves no partial state.
    split: SplitResult = split_pdf(pdf_path, scale=scale)
    _validate_split(pdf_path, split)
    letters, images, none = _answer_counts(split.exercises)

    with Database(bank_dir) as db:
        existing = db.find_source_by_sha256(sha256)
        already_imported = existing is not None

        originals_dir = bank_dir / ORIGINALS_DIR
        originals_dir.mkdir(parents=True, exist_ok=True)
        if existing is None:
            original_path = (Path(ORIGINALS_DIR) / f"{sha256}.pdf").as_posix()
            shutil.copyfile(pdf_path, bank_dir / original_path)
        else:
            original_path = existing["original_path"]
            if not (bank_dir / original_path).is_file():
                shutil.copyfile(pdf_path, bank_dir / original_path)

        files_to_delete: list[Path] = []
        summary = ImportSummary(
            source_id=0,
            filename=pdf_path.name,
            sha256=sha256,
            already_imported=already_imported,
            exercise_count=len(split.exercises),
            letter_answers=letters,
            image_answers=images,
            no_answer=none,
        )

        with db.transaction():
            now = _now()
            if existing is None:
                source_id = db.create_source(
                    filename=pdf_path.name,
                    sha256=sha256,
                    page_count=split.page_count,
                    format="current",
                    original_path=original_path,
                    imported_at=now,
                )
            else:
                source_id = existing["id"]
                db.update_source_metadata(source_id, split.page_count)
            summary.source_id = source_id

            seen_keys: set[tuple[int, int]] = set()
            for exercise in split.exercises:
                key = (exercise.subject, exercise.number)
                seen_keys.add(key)
                existing_exercise = db.find_exercise(source_id, exercise.subject, exercise.number)
                if existing_exercise is not None and existing_exercise["edited_by_user"]:
                    # Never overwrite user-edited exercises, including their images.
                    summary.exercises_kept_edited += 1
                    continue
                answer_image_path = _answer_image_path(source_id, exercise)
                answer_kind, answer_letter, answer_image_file = _answer_columns(
                    exercise, answer_image_path
                )
                if existing_exercise is None:
                    exercise_id = db.insert_exercise(
                        source_id=source_id,
                        subject=exercise.subject,
                        exercise_number=exercise.number,
                        answer_kind=answer_kind,
                        answer_letter=answer_letter,
                        answer_image_file=answer_image_file,
                        created_at=now,
                        updated_at=now,
                    )
                    image_rows = _write_exercise_assets(bank_dir, source_id, exercise)
                    db.replace_exercise_images(exercise_id, image_rows)
                    summary.exercises_created += 1
                else:
                    exercise_id = existing_exercise["id"]
                    updated = db.update_exercise_split(
                        exercise_id,
                        answer_kind=answer_kind,
                        answer_letter=answer_letter,
                        answer_image_file=answer_image_file,
                        updated_at=now,
                    )
                    if not updated:
                        # Edited between the read and the update; leave it untouched.
                        summary.exercises_kept_edited += 1
                        continue
                    image_rows = _write_exercise_assets(bank_dir, source_id, exercise)
                    old_files = db.replace_exercise_images(exercise_id, image_rows)
                    new_files = {row["filename"] for row in image_rows}
                    for old_filename in old_files:
                        if old_filename not in new_files:
                            files_to_delete.append(bank_dir / old_filename)
                    old_answer = existing_exercise["answer_image_file"]
                    if old_answer and old_answer != answer_image_path:
                        files_to_delete.append(bank_dir / old_answer)
                    summary.exercises_updated += 1

            for existing_exercise in db.list_exercises(source_id):
                key = (existing_exercise["subject"], existing_exercise["exercise_number"])
                if key not in seen_keys:
                    summary.exercises_kept_orphaned += 1

        for path in files_to_delete:
            if path.is_file():
                path.unlink()

        return summary


def list_sources(actor: Actor, bank_dir: Path) -> list[dict]:
    _check_actor(actor)
    with Database(bank_dir) as db:
        sources = db.list_sources()
        for source in sources:
            source["exercise_count"] = db.count_exercises(source["id"])
        return sources


def list_exercises(
    actor: Actor,
    bank_dir: Path,
    source_id: int | None = None,
    include_hidden: bool = True,
    subject: int | None = None,
    exercise_number: int | None = None,
) -> list[dict]:
    _check_actor(actor)
    with Database(bank_dir) as db:
        return db.list_exercises(
            source_id=source_id,
            include_hidden=include_hidden,
            subject=subject,
            exercise_number=exercise_number,
        )


def read_exercise(actor: Actor, bank_dir: Path, exercise_id: int) -> dict:
    _check_actor(actor)
    with Database(bank_dir) as db:
        exercise = db.get_exercise(exercise_id)
    if exercise is None:
        raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
    return exercise


def edit_exercise(actor: Actor, bank_dir: Path, exercise_id: int, changes: dict) -> dict:
    """Edit exercise fields and mark it as user-edited (admin only)."""
    _require_admin(actor, "edit")
    unknown = set(changes) - EDITABLE_FIELDS
    if unknown:
        raise ValueError(f"unknown exercise fields: {sorted(unknown)}")
    with Database(bank_dir) as db:
        if db.get_exercise(exercise_id) is None:
            raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
        fields = dict(changes)
        fields["edited_by_user"] = 1
        fields["updated_at"] = _now()
        with db.transaction():
            db.update_exercise_fields(exercise_id, fields)
        exercise = db.get_exercise(exercise_id)
    assert exercise is not None
    return exercise


def hide_exercise(actor: Actor, bank_dir: Path, exercise_id: int, hidden: bool = True) -> dict:
    """Hide or unhide an exercise (admin only)."""
    _require_admin(actor, "hide")
    with Database(bank_dir) as db:
        if db.get_exercise(exercise_id) is None:
            raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
        with db.transaction():
            db.update_exercise_fields(
                exercise_id, {"hidden": 1 if hidden else 0, "updated_at": _now()}
            )
        exercise = db.get_exercise(exercise_id)
    assert exercise is not None
    return exercise


def delete_exercise(actor: Actor, bank_dir: Path, exercise_id: int) -> None:
    """Delete an exercise and its image files (admin only)."""
    _require_admin(actor, "delete")
    bank_dir = Path(bank_dir)
    with Database(bank_dir) as db:
        exercise = db.get_exercise(exercise_id)
        if exercise is None:
            raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
        files = [row["filename"] for row in exercise["images"]]
        if exercise["answer_image_file"]:
            files.append(exercise["answer_image_file"])
        with db.transaction():
            db.delete_exercise(exercise_id)
    for filename in files:
        path = bank_dir / filename
        if path.is_file():
            path.unlink()
