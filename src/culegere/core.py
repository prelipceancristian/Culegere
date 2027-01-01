"""Core operations for the bank: import, browse, edit, permissions.

Everything that changes the bank takes an acting actor and checks permission
before touching the database. The web app, CLI and MCP server only call these
functions; they never use the database module directly.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from culegere import manual
from culegere.db import ORIGINALS_DIR, Database
from culegere.splitter import SplitExercise, SplitResult, split_pdf

ROLES = ("admin", "teacher")
EXERCISE_TYPES = {"single_choice", "multiple_choice", "true_false", "written"}
ITEM_TYPE_LABELS = {
    "single_choice": "alegere unică",
    "multiple_choice": "alegere multiplă",
    "true_false": "adevărat/fals",
    "written": "rezolvare scrisă",
}
EDITABLE_FIELDS = {
    "transcription_latex",
    "choices_json",
    "answer_kind",
    "answer_letter",
    "answer_image_file",
    "item_type",
    "answer_json",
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


class EnrichmentConflict(CulegereError):
    """An enrichment would overwrite a user-edited exercise."""


class InvalidTypedFile(CulegereError):
    """The typed-exercise JSON file is invalid."""


@dataclass(frozen=True)
class Actor:
    role: str

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"unknown role: {self.role!r}")


ADMIN = Actor("admin")

_CHOICE_LETTER_RE = re.compile(r"^([a-z])\)")
_SINGLE_LETTER_RE = re.compile(r"^[a-z]$")


def validate_item_type(value: object) -> str | None:
    """Validate an exercise type code; None means untyped."""
    if value is None:
        return None
    if not isinstance(value, str) or value not in EXERCISE_TYPES:
        raise ValueError(f"unknown exercise type: {value!r}")
    return value


def parse_choice_letters(choices_json: object) -> list[str]:
    """Return the leading a)/b)/... letters parsed from choices."""
    choices = choices_json
    if choices is None:
        return []
    if isinstance(choices, str):
        if not choices.strip():
            return []
        try:
            choices = json.loads(choices)
        except (TypeError, ValueError):
            return []
    if not isinstance(choices, list):
        return []
    letters: list[str] = []
    for choice in choices:
        if not isinstance(choice, str):
            continue
        match = _CHOICE_LETTER_RE.match(choice)
        if match and match.group(1) not in letters:
            letters.append(match.group(1))
    return letters


def _normalize_letter(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a single lowercase letter")
    letter = value.strip().lower()
    if not _SINGLE_LETTER_RE.match(letter):
        raise ValueError(f"{field} must be a single lowercase letter")
    return letter


def validate_answer(
    item_type: str | None,
    answer: object,
    choices_json: object = None,
    *,
    choices: object = None,
) -> dict | None:
    """Validate and normalize an answer object for the given exercise type."""
    if item_type is None:
        if answer is None:
            return None
        raise ValueError("answer requires an exercise type")
    validated_type = validate_item_type(item_type)
    if answer is None:
        return None
    if not isinstance(answer, dict):
        raise ValueError(f"answer for {validated_type} must be an object")
    choice_source = choices if choices is not None else choices_json
    valid_letters = parse_choice_letters(choice_source) if choice_source is not None else None

    def check_letter(letter: str) -> None:
        if valid_letters is not None and letter not in valid_letters:
            raise ValueError(f"answer letter {letter!r} does not match any choice")

    if validated_type == "single_choice":
        if "letter" not in answer:
            raise ValueError("single_choice answer requires 'letter'")
        letter = _normalize_letter(answer.get("letter"), "letter")
        check_letter(letter)
        return {"letter": letter}
    if validated_type == "multiple_choice":
        if "letters" not in answer:
            raise ValueError("multiple_choice answer requires 'letters'")
        raw_letters = answer.get("letters")
        if not isinstance(raw_letters, list) or not raw_letters:
            raise ValueError("multiple_choice answer requires a non-empty 'letters' list")
        letters: list[str] = []
        for raw_letter in raw_letters:
            letter = _normalize_letter(raw_letter, "letters")
            if letter not in letters:
                letters.append(letter)
        for letter in letters:
            check_letter(letter)
        return {"letters": letters}
    if validated_type == "true_false":
        if "value" not in answer:
            raise ValueError("true_false answer requires 'value'")
        value = answer.get("value")
        if not isinstance(value, bool):
            raise ValueError("true_false answer 'value' must be a boolean")
        return {"value": value}
    if "text" not in answer:
        raise ValueError("written answer requires 'text'")
    text = answer.get("text")
    if not isinstance(text, str):
        raise ValueError("written answer 'text' must be a string")
    cleaned = text.strip()
    if not cleaned:
        return None
    return {"text": cleaned}


def parse_answer_json(value: object) -> object:
    """Leniently parse a stored answer_json value; corrupt values become None."""
    if value is None:
        return None
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def answer_key_text(exercise: dict) -> str:
    """Return the printable answer-key text for one exercise/entry."""
    item_type = exercise.get("item_type")
    if exercise.get("generated"):
        raw_answer = exercise.get("answer")
        raw_choices = (
            exercise.get("choices")
            if exercise.get("choices") is not None
            else exercise.get("choices_json")
        )
    else:
        raw_answer = exercise.get("answer_json")
        raw_choices = (
            exercise.get("choices_json")
            if exercise.get("choices_json") is not None
            else exercise.get("choices")
        )
    answer = parse_answer_json(raw_answer)
    try:
        normalized = validate_answer(item_type, answer, raw_choices)
    except ValueError:
        return "—"
    if normalized is None:
        return "—"
    if item_type == "single_choice":
        return f"Răspuns corect: {normalized['letter']})"
    if item_type == "multiple_choice":
        letters = ", ".join(f"{letter})" for letter in normalized["letters"])
        return f"Răspuns corect: {letters}"
    if item_type == "true_false":
        return "Răspuns corect: " + ("Adevărat" if normalized["value"] else "Fals")
    return f"Răspuns corect: {normalized['text']}"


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


@dataclass
class PlannedImage:
    page: int
    bbox_x: int
    bbox_y: int
    bbox_width: int
    bbox_height: int
    image: Any = None


@dataclass
class PlannedExercise:
    position: int
    subject: int | None = None
    exercise_number: int | None = None
    section_label: str | None = None
    number_label: str | None = None
    answer_kind: str | None = None
    answer_letter: str | None = None
    answer_image_file: str | None = None
    images: list[PlannedImage] = field(default_factory=list)
    transcription_latex: str | None = None
    choices_json: str | None = None
    item_type: str | None = None
    answer_json: str | None = None


@dataclass
class ImportPlan:
    source_hash: str
    filename: str
    page_count: int
    format: str
    needs_review: bool = False
    exercises: list[PlannedExercise] = field(default_factory=list)
    original_path: Path | None = None
    already_imported: bool = False


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


ACTION_LABELS = {
    "import": "să importe",
    "edit": "să editeze",
    "hide": "să ascundă sau să arate",
    "delete": "să șteargă",
    "enrich": "să îmbogățească",
    "ai_log": "să înregistreze apeluri AI",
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


# --- planned imports ---------------------------------------------------------


def validate_typed_json(path: Path) -> list[dict]:
    """Read and validate a typed-exercise JSON file before any bank write."""
    path = Path(path)
    if not path.is_file():
        raise InvalidTypedFile(f"Fișierul nu există: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InvalidTypedFile(f"Fișierul nu este un JSON valid: {path}") from exc
    if not isinstance(data, list) or not data:
        raise InvalidTypedFile("Fișierul trebuie să conțină o listă nevidă de exerciții.")
    cleaned: list[dict] = []
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise InvalidTypedFile(f"Exercițiul {index} nu este un obiect JSON.")
        text = item.get("text_latex")
        if not isinstance(text, str) or not text.strip():
            raise InvalidTypedFile(f"Exercițiul {index} nu are text_latex.")
        choices = item.get("choices")
        if choices is not None and (
            not isinstance(choices, list) or not all(isinstance(c, str) for c in choices)
        ):
            raise InvalidTypedFile(f"Exercițiul {index} are choices invalide.")
        section_label = item.get("section_label")
        if section_label is not None and not isinstance(section_label, str):
            raise InvalidTypedFile(f"Exercițiul {index} are section_label invalid.")
        try:
            item_type = validate_item_type(item.get("item_type"))
        except ValueError as exc:
            raise InvalidTypedFile(f"Exercițiul {index} are item_type invalid: {exc}") from exc
        raw_answer = item.get("answer")
        if raw_answer is not None:
            try:
                answer = validate_answer(
                    item_type,
                    raw_answer,
                    choices if choices is not None else [],
                )
            except ValueError as exc:
                raise InvalidTypedFile(f"Exercițiul {index} are answer invalid: {exc}") from exc
        else:
            answer = None
        cleaned.append(
            {
                "text_latex": text.strip(),
                "choices": choices,
                "section_label": section_label,
                "item_type": item_type,
                "answer": answer,
            }
        )
    return cleaned


def plan_typed(actor: Actor, json_path: Path) -> ImportPlan:
    """Build an import plan for a typed-exercise JSON file."""
    _require_admin(actor, "import")
    json_path = Path(json_path)
    exercises = validate_typed_json(json_path)
    planned = []
    for position, item in enumerate(exercises, start=1):
        planned.append(
            PlannedExercise(
                position=position,
                section_label=item["section_label"],
                transcription_latex=item["text_latex"],
                choices_json=(
                    json.dumps(item["choices"], ensure_ascii=False)
                    if item["choices"] is not None
                    else None
                ),
                item_type=item["item_type"],
                answer_json=(
                    json.dumps(item["answer"], ensure_ascii=False)
                    if item["answer"] is not None
                    else None
                ),
            )
        )
    return ImportPlan(
        source_hash=_sha256(json_path),
        filename=json_path.name,
        page_count=0,
        format="typed",
        needs_review=False,
        exercises=planned,
        original_path=json_path,
    )


def add_typed_source(actor: Actor, bank_dir: Path, json_path: Path) -> ImportSummary:
    plan = plan_typed(actor, json_path)
    return commit_plan(actor, bank_dir, plan)


def _validate_plan(plan: ImportPlan) -> None:
    if plan.format not in {"current", "ai_pdf", "typed", "manual"}:
        raise ValueError(f"unknown plan format: {plan.format!r}")
    for exercise in plan.exercises:
        if exercise.number_label is not None and not isinstance(exercise.number_label, str):
            raise ValueError("number_label must be a string or None")
    positions = [exercise.position for exercise in plan.exercises]
    if len(positions) != len(set(positions)):
        raise ValueError("plan contains duplicate exercise positions")
    for exercise in plan.exercises:
        if exercise.position < 1:
            raise ValueError("exercise position must be positive")
        item_type = validate_item_type(exercise.item_type)
        if exercise.answer_json is None:
            plan_answer = None
        else:
            try:
                plan_answer = json.loads(exercise.answer_json)
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError("plan contains an invalid answer_json") from exc
        validate_answer(
            item_type,
            plan_answer,
            exercise.choices_json if exercise.choices_json is not None else [],
        )
        for image in exercise.images:
            if (
                image.bbox_x < 0
                or image.bbox_y < 0
                or image.bbox_width <= 0
                or image.bbox_height <= 0
            ):
                raise ValueError("plan contains an invalid image box")
            if image.image is not None and image.image.size != (
                image.bbox_width,
                image.bbox_height,
            ):
                raise ValueError("plan crop size does not match its bbox")


def commit_plan(actor: Actor, bank_dir: Path, plan: ImportPlan) -> ImportSummary:
    """Validate and commit a complete import plan in one transaction."""
    _require_admin(actor, "import")
    _validate_plan(plan)
    bank_dir = Path(bank_dir)
    with Database(bank_dir) as db:
        existing = db.find_source_by_sha256(plan.source_hash)
        if existing is not None:
            return ImportSummary(
                source_id=existing["id"],
                filename=plan.filename,
                sha256=plan.source_hash,
                already_imported=True,
                exercise_count=db.count_exercises(existing["id"]),
                letter_answers=0,
                image_answers=0,
                no_answer=db.count_exercises(existing["id"]),
            )

        originals_dir = bank_dir / ORIGINALS_DIR
        originals_dir.mkdir(parents=True, exist_ok=True)
        original_rel: str | None = None
        original_created = False
        if plan.original_path is not None:
            source_path = Path(plan.original_path)
            suffix = source_path.suffix or ".bin"
            original_rel = (Path(ORIGINALS_DIR) / f"{plan.source_hash}{suffix}").as_posix()
            if not (bank_dir / original_rel).is_file():
                shutil.copyfile(source_path, bank_dir / original_rel)
                original_created = True

        created_files: list[Path] = []
        try:
            with db.transaction():
                now = _now()
                source_id = db.create_source(
                    filename=plan.filename,
                    sha256=plan.source_hash,
                    page_count=plan.page_count,
                    format=plan.format,
                    original_path=original_rel or "",
                    imported_at=now,
                )
                summary = ImportSummary(
                    source_id=source_id,
                    filename=plan.filename,
                    sha256=plan.source_hash,
                    already_imported=False,
                    exercise_count=len(plan.exercises),
                    letter_answers=0,
                    image_answers=0,
                    no_answer=len(plan.exercises),
                    exercises_created=len(plan.exercises),
                )
                for planned in plan.exercises:
                    exercise_id = db.insert_exercise(
                        source_id=source_id,
                        subject=planned.subject,
                        exercise_number=planned.exercise_number,
                        position=planned.position,
                        section_label=planned.section_label,
                        number_label=planned.number_label,
                        transcription_latex=planned.transcription_latex,
                        choices_json=planned.choices_json,
                        answer_kind=planned.answer_kind,
                        answer_letter=planned.answer_letter,
                        answer_image_file=planned.answer_image_file,
                        item_type=planned.item_type,
                        answer_json=planned.answer_json,
                        created_at=now,
                        updated_at=now,
                    )
                    if planned.images:
                        folder = _image_dir(bank_dir, source_id)
                        folder.mkdir(parents=True, exist_ok=True)
                        image_rows = []
                        for part, image in enumerate(planned.images, start=1):
                            name = f"ex-{planned.position:02d}-part-{part}.png"
                            if image.image is not None:
                                path = folder / name
                                image.image.save(path)
                                created_files.append(path)
                            image_rows.append(
                                {
                                    "part": part,
                                    "filename": _relative_image_path(source_id, name),
                                    "page": image.page,
                                    "bbox_x": image.bbox_x,
                                    "bbox_y": image.bbox_y,
                                    "bbox_width": image.bbox_width,
                                    "bbox_height": image.bbox_height,
                                }
                            )
                        db.replace_exercise_images(exercise_id, image_rows)
                return summary
        except Exception:
            for path in created_files:
                if path.is_file():
                    path.unlink()
            if original_created and original_rel is not None:
                original_path = bank_dir / original_rel
                if original_path.is_file():
                    original_path.unlink()
            raise


def _save_manual_images(
    folder: Path,
    source_id: int,
    position: int,
    images: list[PlannedImage],
    created_files: list[Path],
) -> list[dict]:
    rows: list[dict] = []
    for part, image in enumerate(images, start=1):
        name = f"ex-{position:02d}-part-{part}.png"
        path = folder / name
        if image.image is not None:
            existed = path.is_file()
            image.image.save(path)
            if not existed:
                created_files.append(path)
        rows.append(
            {
                "part": part,
                "filename": _relative_image_path(source_id, name),
                "page": image.page,
                "bbox_x": image.bbox_x,
                "bbox_y": image.bbox_y,
                "bbox_width": image.bbox_width,
                "bbox_height": image.bbox_height,
            }
        )
    return rows


def import_manual(
    actor: Actor,
    bank_dir: Path,
    pdf_path: Path,
    section: str,
    *,
    scale: float = manual.DEFAULT_SCALE,
    topic_ids: list[str] | None = None,
) -> ImportSummary:
    """Import one manual section into the bank (admin only)."""
    _require_admin(actor, "import")
    bank_dir = Path(bank_dir)
    pdf_path = Path(pdf_path)
    parsed = manual.parse_section(pdf_path, section, scale=scale)
    cleaned_topics: list[str] = []
    for topic_id in topic_ids or []:
        if topic_id not in cleaned_topics:
            cleaned_topics.append(topic_id)
    plan = ImportPlan(
        source_hash=_sha256(pdf_path),
        filename=pdf_path.name,
        page_count=parsed.page_count,
        format="manual",
        needs_review=False,
        exercises=[
            PlannedExercise(
                position=exercise.position,
                section_label=exercise.section_label,
                number_label=exercise.number_label,
                images=[
                    PlannedImage(
                        page=image.page,
                        bbox_x=image.bbox_x,
                        bbox_y=image.bbox_y,
                        bbox_width=image.bbox_width,
                        bbox_height=image.bbox_height,
                        image=image.image,
                    )
                    for image in exercise.images
                ],
            )
            for exercise in parsed.exercises
        ],
        original_path=pdf_path,
    )
    _validate_plan(plan)
    return _commit_manual_plan(actor, bank_dir, plan, cleaned_topics)


def _commit_manual_plan(
    actor: Actor,
    bank_dir: Path,
    plan: ImportPlan,
    topic_ids: list[str],
) -> ImportSummary:
    del actor
    with Database(bank_dir) as db:
        for topic_id in topic_ids:
            if db.get_topic(topic_id) is None:
                raise ValueError(f"unknown topic ID: {topic_id}")
        existing = db.find_source_by_sha256(plan.source_hash)
        if existing is not None and existing["format"] != "manual":
            raise CulegereError(f"Fișierul a fost deja importat cu alt format: {plan.filename}")

        originals_dir = bank_dir / ORIGINALS_DIR
        originals_dir.mkdir(parents=True, exist_ok=True)
        original_rel: str | None = None
        original_created = False
        if plan.original_path is not None:
            source_path = Path(plan.original_path)
            suffix = source_path.suffix or ".pdf"
            original_rel = (Path(ORIGINALS_DIR) / f"{plan.source_hash}{suffix}").as_posix()
            if not (bank_dir / original_rel).is_file():
                shutil.copyfile(source_path, bank_dir / original_rel)
                original_created = True

        created_files: list[Path] = []
        files_to_delete: list[Path] = []
        try:
            with db.transaction():
                now = _now()
                if existing is None:
                    source_id = db.create_source(
                        filename=plan.filename,
                        sha256=plan.source_hash,
                        page_count=plan.page_count,
                        format="manual",
                        original_path=original_rel or "",
                        imported_at=now,
                    )
                else:
                    source_id = existing["id"]
                existing_exercises = db.list_exercises(source_id=source_id)
                by_key = {
                    (exercise["section_label"], exercise["number_label"]): exercise
                    for exercise in existing_exercises
                }
                next_position = (
                    max(
                        (exercise["position"] or 0 for exercise in existing_exercises),
                        default=0,
                    )
                    + 1
                )
                summary = ImportSummary(
                    source_id=source_id,
                    filename=plan.filename,
                    sha256=plan.source_hash,
                    already_imported=existing is not None,
                    exercise_count=0,
                    letter_answers=0,
                    image_answers=0,
                    no_answer=0,
                )
                matched_keys: set[tuple[str | None, str | None]] = set()
                folder = _image_dir(bank_dir, source_id)
                folder.mkdir(parents=True, exist_ok=True)
                for planned in plan.exercises:
                    key = (planned.section_label, planned.number_label)
                    matched_keys.add(key)
                    existing_exercise = by_key.get(key)
                    if existing_exercise is None:
                        position = next_position
                        next_position += 1
                        exercise_id = db.insert_exercise(
                            source_id=source_id,
                            position=position,
                            section_label=planned.section_label,
                            number_label=planned.number_label,
                            created_at=now,
                            updated_at=now,
                        )
                        image_rows = _save_manual_images(
                            folder, source_id, position, planned.images, created_files
                        )
                        db.replace_exercise_images(exercise_id, image_rows)
                        summary.exercises_created += 1
                    elif existing_exercise["edited_by_user"]:
                        summary.exercises_kept_edited += 1
                        exercise_id = existing_exercise["id"]
                    else:
                        exercise_id = existing_exercise["id"]
                        position = existing_exercise["position"] or next_position
                        image_rows = _save_manual_images(
                            folder, source_id, position, planned.images, created_files
                        )
                        old_files = db.replace_exercise_images(exercise_id, image_rows)
                        new_files = {row["filename"] for row in image_rows}
                        for old_filename in old_files:
                            if old_filename not in new_files:
                                files_to_delete.append(bank_dir / old_filename)
                        db.update_exercise_fields(exercise_id, {"updated_at": now})
                        summary.exercises_updated += 1
                    if topic_ids:
                        existing_topics = [
                            topic["id"] for topic in db.get_exercise_topics(exercise_id)
                        ]
                        merged = list(existing_topics)
                        for topic_id in topic_ids:
                            if topic_id not in merged:
                                merged.append(topic_id)
                        if merged != existing_topics:
                            db.replace_exercise_topics(exercise_id, merged)
                for exercise in existing_exercises:
                    key = (exercise["section_label"], exercise["number_label"])
                    if key not in matched_keys:
                        summary.exercises_kept_orphaned += 1
                total = db.count_exercises(source_id)
                summary.exercise_count = total
                summary.no_answer = total
        except Exception:
            for path in created_files:
                if path.is_file():
                    path.unlink()
            if original_created and original_rel is not None:
                original_path = bank_dir / original_rel
                if original_path.is_file():
                    original_path.unlink()
            raise
        for path in files_to_delete:
            if path.is_file():
                path.unlink()
        return summary


# --- enrichment / AI log -----------------------------------------------------


def save_enrichment(
    actor: Actor,
    bank_dir: Path,
    exercise_id: int,
    transcription_latex: str,
    choices: list[str] | None,
    topic_ids: list[str],
) -> dict:
    """Save validated AI enrichment for one exercise (admin only)."""
    _require_admin(actor, "enrich")
    if not isinstance(transcription_latex, str) or not transcription_latex.strip():
        raise ValueError("transcription_latex must be non-empty")
    if choices is not None and (
        not isinstance(choices, list) or not all(isinstance(c, str) for c in choices)
    ):
        raise ValueError("choices must be a list of strings")
    if not isinstance(topic_ids, list) or not topic_ids:
        raise ValueError("topic_ids must be a non-empty list")
    cleaned_topic_ids: list[str] = []
    for topic_id in topic_ids:
        if topic_id not in cleaned_topic_ids:
            cleaned_topic_ids.append(topic_id)
    with Database(bank_dir) as db:
        exercise = db.get_exercise(exercise_id)
        if exercise is None:
            raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
        if exercise["edited_by_user"]:
            raise EnrichmentConflict(
                f"Exercițiul {exercise_id} a fost editat manual și nu poate fi suprascris."
            )
        for topic_id in cleaned_topic_ids:
            if db.get_topic(topic_id) is None:
                raise ValueError(f"unknown topic ID: {topic_id}")
        fields = {
            "transcription_latex": transcription_latex,
            "choices_json": (
                json.dumps(choices, ensure_ascii=False) if choices is not None else None
            ),
            "updated_at": _now(),
        }
        with db.transaction():
            db.update_exercise_fields(exercise_id, fields)
            db.replace_exercise_topics(exercise_id, cleaned_topic_ids)
        updated = db.get_exercise(exercise_id)
    assert updated is not None
    return updated


def save_transcription(
    actor: Actor,
    bank_dir: Path,
    exercise_id: int,
    transcription_latex: str,
    choices: list[str] | None,
) -> dict:
    """Save a validated transcription and its choices without touching topics (admin only)."""
    _require_admin(actor, "enrich")
    if not isinstance(transcription_latex, str) or not transcription_latex.strip():
        raise ValueError("transcription_latex must be non-empty")
    if choices is not None and (
        not isinstance(choices, list) or not all(isinstance(c, str) for c in choices)
    ):
        raise ValueError("choices must be a list of strings")
    with Database(bank_dir) as db:
        exercise = db.get_exercise(exercise_id)
        if exercise is None:
            raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
        if exercise["edited_by_user"]:
            raise EnrichmentConflict(
                f"Exercițiul {exercise_id} a fost editat manual și nu poate fi suprascris."
            )
        db.update_exercise_fields(
            exercise_id,
            {
                "transcription_latex": transcription_latex,
                "choices_json": (
                    json.dumps(choices, ensure_ascii=False) if choices is not None else None
                ),
                "updated_at": _now(),
            },
        )
        updated = db.get_exercise(exercise_id)
    assert updated is not None
    return updated


def record_ai_call(
    actor: Actor,
    bank_dir: Path,
    *,
    operation: str,
    model: str,
    source_id: int | None,
    exercise_id: int | None,
    page: int | None,
    prompt_tokens: int,
    completion_tokens: int,
    cost_usd: float,
    status: str,
    error: str | None = None,
) -> int:
    _require_admin(actor, "ai_log")
    with Database(bank_dir) as db:
        return db.insert_ai_call(
            at=_now(),
            operation=operation,
            model=model,
            source_id=source_id,
            exercise_id=exercise_id,
            page=page,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            status=status,
            error=error,
        )


# --- reads -------------------------------------------------------------------


def list_sources(actor: Actor, bank_dir: Path) -> list[dict]:
    _check_actor(actor)
    with Database(bank_dir) as db:
        sources = db.list_sources()
        for source in sources:
            source["exercise_count"] = db.count_exercises(source["id"])
        return sources


def find_source_by_sha256(actor: Actor, bank_dir: Path, sha256: str) -> dict | None:
    _check_actor(actor)
    with Database(bank_dir) as db:
        return db.find_source_by_sha256(sha256)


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


def list_taxonomy(actor: Actor, bank_dir: Path) -> list[dict]:
    _check_actor(actor)
    with Database(bank_dir) as db:
        return db.list_taxonomy()


def search_exercises(
    actor: Actor,
    bank_dir: Path,
    topic_id: str | None = None,
    grade: int | None = None,
    source_format: str | None = None,
    include_hidden: bool = False,
) -> list[dict]:
    _check_actor(actor)
    if grade is not None and grade not in (5, 6, 7, 8):
        raise ValueError("grade must be between 5 and 8")
    if source_format is not None and source_format not in (
        "current",
        "ai_pdf",
        "typed",
        "manual",
    ):
        raise ValueError("invalid source format")
    with Database(bank_dir) as db:
        if topic_id is not None and db.get_topic(topic_id) is None:
            raise ValueError(f"unknown topic ID: {topic_id}")
        return db.search_exercises(
            topic_id=topic_id,
            grade=grade,
            source_format=source_format,
            include_hidden=include_hidden,
        )


def search_sheet_exercises(
    actor: Actor,
    bank_dir: Path,
    topic_ids: list[str] | None = None,
    grade: int | None = None,
    source_format: str | None = None,
    include_hidden: bool = False,
) -> list[dict]:
    """Search non-hidden exercises for the chat sheet tool."""
    _check_actor(actor)
    cleaned: list[str] = []
    for topic_id in topic_ids or []:
        if not isinstance(topic_id, str):
            raise ValueError("topic ID must be a string")
        if topic_id not in cleaned:
            cleaned.append(topic_id)
    if grade is not None and grade not in (5, 6, 7, 8):
        raise ValueError("grade must be between 5 and 8")
    if source_format is not None and source_format not in (
        "current",
        "ai_pdf",
        "typed",
        "manual",
    ):
        raise ValueError("invalid source format")
    with Database(bank_dir) as db:
        for topic_id in cleaned:
            if db.get_topic(topic_id) is None:
                raise ValueError(f"unknown topic ID: {topic_id}")
        return db.search_sheet_exercises(
            topic_ids=cleaned,
            grade=grade,
            source_format=source_format,
            include_hidden=include_hidden,
        )


def list_exercises_by_topics(
    actor: Actor,
    bank_dir: Path,
    topic_ids: list[str],
    include_hidden: bool = False,
) -> list[dict]:
    _check_actor(actor)
    cleaned: list[str] = []
    for topic_id in topic_ids or []:
        if not isinstance(topic_id, str):
            raise ValueError("topic ID must be a string")
        if topic_id not in cleaned:
            cleaned.append(topic_id)
    if not cleaned:
        return []
    with Database(bank_dir) as db:
        for topic_id in cleaned:
            if db.get_topic(topic_id) is None:
                raise ValueError(f"unknown topic ID: {topic_id}")
        return db.list_exercises_by_topics(cleaned, include_hidden=include_hidden)


# --- edits and deletes -------------------------------------------------------


def edit_exercise(actor: Actor, bank_dir: Path, exercise_id: int, changes: dict) -> dict:
    """Edit exercise fields and mark it as user-edited (admin only)."""
    _require_admin(actor, "edit")
    unknown = set(changes) - EDITABLE_FIELDS
    if unknown:
        raise ValueError(f"unknown exercise fields: {sorted(unknown)}")
    with Database(bank_dir) as db:
        existing = db.get_exercise(exercise_id)
        if existing is None:
            raise NotFound(f"Exercițiul nu a fost găsit: {exercise_id}")
        fields = dict(changes)
        if {"item_type", "answer_json", "choices_json"} & set(fields):
            effective_type = validate_item_type(fields.get("item_type", existing["item_type"]))
            effective_choices = fields.get("choices_json", existing["choices_json"])
            choices_value = effective_choices if effective_choices is not None else []
            raw_answer = (
                fields["answer_json"] if "answer_json" in fields else existing["answer_json"]
            )
            if raw_answer is None:
                answer = None
            elif isinstance(raw_answer, dict):
                answer = raw_answer
            elif isinstance(raw_answer, str):
                try:
                    answer = json.loads(raw_answer)
                except json.JSONDecodeError as exc:
                    raise ValueError("answer_json must be valid JSON") from exc
            else:
                raise ValueError("answer_json must be a JSON object or JSON string")
            if answer is not None and not isinstance(answer, dict):
                raise ValueError("answer_json must be a JSON object")
            normalized = validate_answer(effective_type, answer, choices_value)
            fields["item_type"] = effective_type
            fields["answer_json"] = (
                json.dumps(normalized, ensure_ascii=False) if normalized is not None else None
            )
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


# --- passwords and admin account ---------------------------------------------

PBKDF2_ITERATIONS = 600_000

# A well-formed stored hash used only for the missing-user path, so verifying an
# unknown username costs the same PBKDF2 computation as a known one.
_DUMMY_PASSWORD_HASH = f"pbkdf2_sha256${PBKDF2_ITERATIONS}${'00' * 16}${'00' * 32}"


def hash_password(password: str) -> str:
    """Return a self-describing PBKDF2-SHA256 hash string for ``password``."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Compare ``password`` against a stored ``hash_password`` value in constant time."""
    try:
        algorithm, iterations_text, salt_hex, hash_hex = stored.split("$")
        iterations = int(iterations_text)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    if algorithm != "pbkdf2_sha256" or iterations <= 0:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(digest, expected)


def create_admin(username: str, password: str, bank_dir: Path) -> None:
    """Create the single admin account (hashed password; never overwrites)."""
    username = username.strip()
    if not username:
        raise ValueError("Numele de utilizator nu poate fi gol.")
    if not password:
        raise ValueError("Parola nu poate fi goală.")
    password_hash = hash_password(password)
    with Database(bank_dir) as db:
        if db.get_user(username) is not None:
            raise CulegereError(
                f"Administratorul {username!r} există deja; nu am suprascris parola."
            )
        db.create_user(username, password_hash, "admin", _now())


def verify_admin(username: str, password: str, bank_dir: Path) -> bool:
    """Return True when ``username``/``password`` match the stored admin account."""
    with Database(bank_dir) as db:
        user = db.get_user(username)
        if user is None:
            # Hash against a dummy salt anyway so username probing is not
            # trivially timing-different from a real verification.
            verify_password(password, _DUMMY_PASSWORD_HASH)
            return False
        if user["role"] != "admin":
            return False
        return verify_password(password, user["password_hash"])


def admin_exists(bank_dir: Path) -> bool:
    """Return True when the bank already has an admin account."""
    with Database(bank_dir) as db:
        return db.admin_exists()
