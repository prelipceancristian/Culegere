"""Orchestrate transcription and classification enrichment of bank exercises.

Enrichment runs in two phases: a per-exercise ``transcribe`` call (image to
text, no taxonomy catalog) and a batched, text-only ``classify`` call (catalog
sent once per batch).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image

from culegere import ai, core, manual
from culegere.core import Actor

DEFAULT_BATCH_SIZE = 5


@dataclass
class EnrichmentSummary:
    examined: int = 0
    enriched: int = 0
    failed: int = 0
    skipped_completed: int = 0
    skipped_edited: int = 0
    skipped_empty: int = 0
    cost_usd: float = 0.0
    stopped_at_cost_limit: bool = False


def _exercise_image_bytes(bank_dir: Path, exercise: dict) -> bytes:
    loaded: list[Image.Image] = []
    for image_info in exercise["images"]:
        path = bank_dir / image_info["filename"]
        with Image.open(path) as image:
            loaded.append(image.convert("RGB"))
    if len(loaded) == 1:
        combined = loaded[0]
    else:
        width = max(image.width for image in loaded)
        gap = 10
        height = sum(image.height for image in loaded) + gap * (len(loaded) - 1)
        combined = Image.new("RGB", (width, height), (255, 255, 255))
        y = 0
        for image in loaded:
            combined.paste(image, (0, y))
            y += image.height + gap
    buffer = BytesIO()
    combined.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue()


def _record(
    actor: Actor,
    bank_dir: Path,
    operation: str,
    result: ai.AIResult | None,
    status: str,
    *,
    exercise_id: int | None,
    source_id: int | None,
    error: str | None = None,
) -> None:
    core.record_ai_call(
        actor,
        bank_dir,
        operation=operation,
        model=ai.MODEL,
        source_id=source_id,
        exercise_id=exercise_id,
        page=None,
        prompt_tokens=result.prompt_tokens if result else 0,
        completion_tokens=result.completion_tokens if result else 0,
        cost_usd=result.cost_usd if result else 0.0,
        status=status,
        error=error,
    )


def _has_text(value: str | None) -> bool:
    return bool(value and value.strip())


def _topic_ids(exercise: dict) -> list[str]:
    return [topic["id"] for topic in exercise["topics"]]


def _choices(exercise: dict) -> list[str] | None:
    if exercise["choices_json"] is None:
        return None
    try:
        choices = json.loads(exercise["choices_json"])
    except json.JSONDecodeError:
        return None
    return choices if isinstance(choices, list) else None


def _manual_context(
    bank_dir: Path,
    exercise: dict,
    cache: dict[tuple[str, str], str],
) -> str | None:
    if exercise.get("source_format") != "manual":
        return None
    section_label = exercise.get("section_label") or ""
    section = section_label.split(" ", 1)[0]
    if not section:
        return None
    original = exercise.get("source_original_path")
    title: str | None = None
    if original:
        pdf_path = bank_dir / original
        key = (str(pdf_path), section)
        if key in cache:
            title = cache[key] or None
        else:
            try:
                title = manual.lesson_title(pdf_path, section)
            except (manual.ManualError, OSError):
                title = None
            cache[key] = title or ""
    context = f"manual, secțiunea {section}"
    if title:
        context = f"{context} — {title}"
    return context


def enrich_exercises(
    actor: Actor,
    bank_dir: Path,
    *,
    source_id: int | None = None,
    force: bool = False,
    max_cost: float = 0.25,
    budget: ai.CostBudget | None = None,
    client: ai.OpenRouterClient | None = None,
    progress: Callable[[int, int, dict], None] | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    retranscribe: bool = False,
) -> EnrichmentSummary:
    if actor.role != "admin":
        raise core.PermissionDenied("Rolul actorului nu are voie să îmbogățească exerciții.")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    bank_dir = Path(bank_dir)
    if client is None:
        client = ai.OpenRouterClient()
    if budget is None:
        budget = ai.CostBudget(max_cost=max_cost)
    start_spent = budget.spent
    taxonomy = core.list_taxonomy(actor, bank_dir)
    valid_topic_ids = {topic["id"] for topic in taxonomy}
    exercises = core.list_exercises(actor, bank_dir, source_id=source_id, include_hidden=False)
    summary = EnrichmentSummary()
    context_cache: dict[tuple[str, str], str] = {}

    # --- plan ---------------------------------------------------------------
    to_transcribe: list[dict] = []
    to_classify: list[dict] = []
    for index, exercise in enumerate(exercises, start=1):
        if progress is not None:
            progress(index, len(exercises), exercise)
        summary.examined += 1
        if exercise["edited_by_user"]:
            summary.skipped_edited += 1
            continue
        has_images = bool(exercise["images"])
        has_transcription = _has_text(exercise["transcription_latex"])
        has_topics = bool(exercise["topics"])
        if not has_images and not has_transcription:
            summary.skipped_empty += 1
            continue
        needs_transcribe = has_images and (not has_transcription or retranscribe)
        needs_classify = not has_topics or force or needs_transcribe
        if has_transcription and has_topics and not force and not needs_transcribe:
            summary.skipped_completed += 1
            continue
        if needs_transcribe:
            to_transcribe.append(exercise)
        if needs_classify and (has_transcription or needs_transcribe):
            to_classify.append(exercise)

    # --- transcribe phase ---------------------------------------------------
    transcribe_failed: set[int] = set()
    for exercise in to_transcribe:
        if budget.reached():
            summary.stopped_at_cost_limit = True
            break
        context = _manual_context(bank_dir, exercise, context_cache)
        prompt = ai.transcription_prompt(context)
        image_bytes = _exercise_image_bytes(bank_dir, exercise)
        try:
            result = client.complete(prompt, images=[image_bytes])
        except ai.AIError as exc:
            _record(
                actor,
                bank_dir,
                "transcribe",
                None,
                "error",
                exercise_id=exercise["id"],
                source_id=exercise["source_id"],
                error=str(exc),
            )
            transcribe_failed.add(exercise["id"])
            summary.failed += 1
            continue
        budget.add(result.cost_usd)
        summary.cost_usd = round(budget.spent - start_spent, 8)
        try:
            payload = ai.parse_json(result.content)
            validated = ai.validate_transcription(payload)
        except ai.AIError as exc:
            _record(
                actor,
                bank_dir,
                "transcribe",
                result,
                "error",
                exercise_id=exercise["id"],
                source_id=exercise["source_id"],
                error=str(exc),
            )
            transcribe_failed.add(exercise["id"])
            summary.failed += 1
            continue
        try:
            core.save_transcription(
                actor,
                bank_dir,
                exercise["id"],
                validated["transcription_latex"],
                validated["choices"],
            )
        except (core.CulegereError, ValueError) as exc:
            _record(
                actor,
                bank_dir,
                "transcribe",
                result,
                "error",
                exercise_id=exercise["id"],
                source_id=exercise["source_id"],
                error=str(exc),
            )
            transcribe_failed.add(exercise["id"])
            summary.failed += 1
            continue
        exercise["transcription_latex"] = validated["transcription_latex"]
        exercise["choices_json"] = json.dumps(validated["choices"], ensure_ascii=False)
        _record(
            actor,
            bank_dir,
            "transcribe",
            result,
            "ok",
            exercise_id=exercise["id"],
            source_id=exercise["source_id"],
        )

    # --- classify phase -----------------------------------------------------
    candidates = [
        exercise
        for exercise in to_classify
        if exercise["id"] not in transcribe_failed and _has_text(exercise["transcription_latex"])
    ]
    for start in range(0, len(candidates), batch_size):
        batch = candidates[start : start + batch_size]
        if budget.reached():
            summary.stopped_at_cost_limit = True
            break
        items = [
            {"index": position, "transcription_latex": exercise["transcription_latex"]}
            for position, exercise in enumerate(batch)
        ]
        prompt = ai.classify_batch_prompt(taxonomy, items)
        batch_sources = {exercise["source_id"] for exercise in batch}
        batch_source_id = batch_sources.pop() if len(batch_sources) == 1 else None
        try:
            result = client.complete(prompt)
        except ai.AIError as exc:
            _record(
                actor,
                bank_dir,
                "classify",
                None,
                "error",
                exercise_id=None,
                source_id=batch_source_id,
                error=str(exc),
            )
            summary.failed += len(batch)
            continue
        budget.add(result.cost_usd)
        summary.cost_usd = round(budget.spent - start_spent, 8)
        try:
            payload = ai.parse_json(result.content)
            results, errors = ai.validate_classification_batch(
                payload, valid_topic_ids, list(range(len(batch)))
            )
        except ai.AIError as exc:
            _record(
                actor,
                bank_dir,
                "classify",
                result,
                "error",
                exercise_id=None,
                source_id=batch_source_id,
                error=str(exc),
            )
            summary.failed += len(batch)
            continue
        _record(
            actor,
            bank_dir,
            "classify",
            result,
            "ok",
            exercise_id=None,
            source_id=batch_source_id,
        )
        for position, exercise in enumerate(batch):
            message = errors.get(position)
            if message is None and position not in results:
                message = f"missing result for index {position}"
            if message is not None:
                _record(
                    actor,
                    bank_dir,
                    "classify",
                    None,
                    "error",
                    exercise_id=exercise["id"],
                    source_id=exercise["source_id"],
                    error=message,
                )
                summary.failed += 1
                continue
            topic_ids = results[position]
            if exercise.get("source_format") == "manual" and exercise["topics"]:
                merged = _topic_ids(exercise)
                for topic_id in topic_ids:
                    if topic_id not in merged:
                        merged.append(topic_id)
                topic_ids = merged
            try:
                core.save_enrichment(
                    actor,
                    bank_dir,
                    exercise["id"],
                    exercise["transcription_latex"],
                    _choices(exercise),
                    topic_ids,
                )
            except (core.CulegereError, ValueError) as exc:
                _record(
                    actor,
                    bank_dir,
                    "classify",
                    None,
                    "error",
                    exercise_id=exercise["id"],
                    source_id=exercise["source_id"],
                    error=str(exc),
                )
                summary.failed += 1
                continue
            summary.enriched += 1

    summary.cost_usd = round(budget.spent - start_spent, 8)
    return summary
