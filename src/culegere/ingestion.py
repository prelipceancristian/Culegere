"""AI import planning: plan -> validate -> commit.

Segmentation is done page by page through an injectable AI client. Successful
page responses are cached on disk keyed by file hash, page and prompt version,
so retrying a failed import only pays for pages not yet completed.
"""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from culegere import ai, core
from culegere.core import (
    Actor,
    ImportPlan,
    InvalidPDF,
    PermissionDenied,
    PlannedExercise,
    PlannedImage,
)
from culegere.core import plan_typed as _plan_typed
from culegere.db import DB_FILENAME

SEGMENTATION_PROMPT_VERSION = "segmentation_v1"
REQUEST_SCALE = 1.6
PROMPT = ai.segmentation_prompt()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _page_count(pdf_path: Path) -> int:
    if not pdf_path.is_file():
        raise InvalidPDF(f"Fișierul nu există: {pdf_path}")
    try:
        document = pdfium.PdfDocument(str(pdf_path))
    except Exception as exc:
        raise InvalidPDF(f"Fișierul nu este un PDF citibil: {pdf_path}") from exc
    try:
        count = len(document)
    finally:
        document.close()
    if count == 0:
        raise InvalidPDF(f"PDF-ul nu are pagini: {pdf_path}")
    return count


def _render_page(pdf_path: Path, page_number: int, scale: float) -> Image.Image:
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        page = document[page_number - 1]
        image = page.render(scale=scale).to_pil().convert("RGB")
        page.close()
        return image
    finally:
        document.close()


def _jpeg_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue()


def _cache_path(bank_dir: Path, source_hash: str, page: int) -> Path:
    prompt_hash = hashlib.sha256(
        f"{SEGMENTATION_PROMPT_VERSION}:{source_hash}:{page}".encode()
    ).hexdigest()[:16]
    return bank_dir / "ai_cache" / f"{source_hash[:16]}-p{page}-{prompt_hash}.json"


def _record_call(
    actor: Actor,
    bank_dir: Path,
    *,
    page: int,
    result: ai.AIResult | None,
    status: str,
    error: str | None = None,
) -> None:
    core.record_ai_call(
        actor,
        bank_dir,
        operation="segment_page",
        model=ai.MODEL,
        source_id=None,
        exercise_id=None,
        page=page,
        prompt_tokens=result.prompt_tokens if result else 0,
        completion_tokens=result.completion_tokens if result else 0,
        cost_usd=result.cost_usd if result else 0.0,
        status=status,
        error=error,
    )


def _crop_from_block(
    page_image: Image.Image,
    page_number: int,
    block: dict,
) -> PlannedImage:
    bbox = block["bbox"]
    width, height = page_image.size
    x = max(0, int(round(bbox["x"] * width)))
    y = max(0, int(round(bbox["y"] * height)))
    x2 = min(width, int(round((bbox["x"] + bbox["width"]) * width)))
    y2 = min(height, int(round((bbox["y"] + bbox["height"]) * height)))
    if x2 <= x or y2 <= y:
        raise ai.AIValidationError("segmentation crop is empty after rounding")
    return PlannedImage(
        page=page_number,
        bbox_x=x,
        bbox_y=y,
        bbox_width=x2 - x,
        bbox_height=y2 - y,
        image=page_image.crop((x, y, x2, y2)),
    )


def plan_pdf(
    actor: Actor,
    bank_dir: Path,
    pdf_path: Path,
    *,
    scale: float = 3.0,
    max_cost: float = 0.25,
    budget: ai.CostBudget | None = None,
    client: ai.OpenRouterClient | None = None,
    cache_dir: Path | None = None,
) -> ImportPlan:
    """Ask AI to segment an old/scanned exam page by page and build a plan.

    No bank rows are written. Successful per-page responses are cached.
    """
    if not isinstance(actor, Actor):
        raise TypeError("actor must be an Actor")
    if actor.role != "admin":
        raise PermissionDenied("Rolul actorului nu are voie să importe.")
    bank_dir = Path(bank_dir)
    pdf_path = Path(pdf_path)
    page_count = _page_count(pdf_path)
    source_hash = _sha256(pdf_path)
    existing = (
        core.find_source_by_sha256(actor, bank_dir, source_hash)
        if (bank_dir / DB_FILENAME).is_file()
        else None
    )
    if existing is not None:
        return ImportPlan(
            source_hash=source_hash,
            filename=pdf_path.name,
            page_count=page_count,
            format="ai_pdf",
            original_path=pdf_path,
            already_imported=True,
        )
    if budget is None:
        budget = ai.CostBudget(max_cost=max_cost)
    cache_root = Path(cache_dir) if cache_dir is not None else bank_dir

    exercises: list[PlannedExercise] = []
    previous_page_has_exercises = False

    for page_number in range(1, page_count + 1):
        cache_file = _cache_path(cache_root, source_hash, page_number)
        result: ai.AIResult | None = None
        if cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            content = cached.get("content")
            if not isinstance(content, str):
                content = None
        else:
            content = None
        if content is None:
            if budget.reached():
                raise ai.CostLimitExceeded(
                    f"Limita de cost (${budget.max_cost:.2f}) a fost atinsă "
                    f"înainte de pagina {page_number}."
                )
            request_image = _render_page(pdf_path, page_number, REQUEST_SCALE)
            if client is None:
                client = ai.OpenRouterClient()
            try:
                result = client.complete(PROMPT, images=[_jpeg_bytes(request_image)])
            except ai.AIError as exc:
                _record_call(
                    actor,
                    bank_dir,
                    page=page_number,
                    result=None,
                    status="error",
                    error=str(exc),
                )
                raise
            budget.add(result.cost_usd)
            content = result.content
        try:
            payload = ai.parse_json(content)
            blocks = ai.validate_segmentation(payload, page_number)
            for block_index, block in enumerate(blocks):
                if block["continues_previous"] and (
                    block_index != 0 or not exercises or not previous_page_has_exercises
                ):
                    raise ai.AIValidationError(
                        f"pagina {page_number}: continuare fără exercițiu anterior"
                    )
        except ai.AIError as exc:
            _record_call(
                actor,
                bank_dir,
                page=page_number,
                result=result,
                status="error",
                error=str(exc),
            )
            raise
        if result is not None:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {"content": content, "prompt_version": SEGMENTATION_PROMPT_VERSION},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            _record_call(actor, bank_dir, page=page_number, result=result, status="ok")

        crop_image = _render_page(pdf_path, page_number, scale)
        for block in blocks:
            if block["continues_previous"]:
                exercises[-1].images.append(_crop_from_block(crop_image, page_number, block))
                continue
            planned = PlannedExercise(
                position=len(exercises) + 1,
                section_label=block["section_label"],
                images=[_crop_from_block(crop_image, page_number, block)],
            )
            exercises.append(planned)
        previous_page_has_exercises = bool(blocks)

    if not exercises:
        raise ai.AIValidationError("AI nu a găsit niciun exercițiu în PDF.")
    return ImportPlan(
        source_hash=source_hash,
        filename=pdf_path.name,
        page_count=page_count,
        format="ai_pdf",
        needs_review=False,
        exercises=exercises,
        original_path=pdf_path,
    )


def plan_typed(actor: Actor, bank_dir: Path, json_path: Path) -> ImportPlan:
    del bank_dir
    return _plan_typed(actor, json_path)
