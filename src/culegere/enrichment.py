"""Orchestrate transcription/classification enrichment of bank exercises."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image

from culegere import ai, core, manual
from culegere.core import Actor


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
    exercise: dict,
    operation: str,
    result: ai.AIResult | None,
    status: str,
    error: str | None = None,
) -> None:
    core.record_ai_call(
        actor,
        bank_dir,
        operation=operation,
        model=ai.MODEL,
        source_id=exercise["source_id"],
        exercise_id=exercise["id"],
        page=None,
        prompt_tokens=result.prompt_tokens if result else 0,
        completion_tokens=result.completion_tokens if result else 0,
        cost_usd=result.cost_usd if result else 0.0,
        status=status,
        error=error,
    )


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
) -> EnrichmentSummary:
    if actor.role != "admin":
        raise core.PermissionDenied("Rolul actorului nu are voie să îmbogățească exerciții.")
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

    for index, exercise in enumerate(exercises, start=1):
        if progress is not None:
            progress(index, len(exercises), exercise)
        summary.examined += 1
        if exercise["edited_by_user"]:
            summary.skipped_edited += 1
            continue
        has_transcription = bool(
            exercise["transcription_latex"] and exercise["transcription_latex"].strip()
        )
        has_topics = bool(exercise["topics"])
        if has_transcription and has_topics and not force:
            summary.skipped_completed += 1
            continue
        if not exercise["images"] and not has_transcription:
            summary.skipped_empty += 1
            continue
        if budget.reached():
            summary.stopped_at_cost_limit = True
            break

        if exercise["images"]:
            operation = "enrich_exercise"
            context = _manual_context(bank_dir, exercise, context_cache)
            prompt = ai.enrichment_prompt(taxonomy, context=context)
            image_bytes = _exercise_image_bytes(bank_dir, exercise)
            result: ai.AIResult | None = None
            try:
                result = client.complete(prompt, images=[image_bytes])
            except ai.AIError as exc:
                _record(actor, bank_dir, exercise, operation, None, "error", str(exc))
                summary.failed += 1
                continue
            budget.add(result.cost_usd)
            summary.cost_usd = round(budget.spent - start_spent, 8)
            try:
                payload = ai.parse_json(result.content)
                validated = ai.validate_enrichment(payload, valid_topic_ids)
            except ai.AIError as exc:
                _record(actor, bank_dir, exercise, operation, result, "error", str(exc))
                summary.failed += 1
                continue
            topic_ids = validated["topic_ids"]
            if exercise.get("source_format") == "manual" and exercise["topics"]:
                merged = [topic["id"] for topic in exercise["topics"]]
                for topic_id in topic_ids:
                    if topic_id not in merged:
                        merged.append(topic_id)
                topic_ids = merged
            try:
                core.save_enrichment(
                    actor,
                    bank_dir,
                    exercise["id"],
                    validated["transcription_latex"],
                    validated["choices"],
                    topic_ids,
                )
            except (core.CulegereError, ValueError) as exc:
                _record(actor, bank_dir, exercise, operation, result, "error", str(exc))
                summary.failed += 1
                continue
            _record(actor, bank_dir, exercise, operation, result, "ok")
            summary.enriched += 1
        else:
            operation = "classify_typed"
            prompt = ai.classify_typed_prompt(taxonomy, exercise["transcription_latex"])
            result = None
            try:
                result = client.complete(prompt)
            except ai.AIError as exc:
                _record(actor, bank_dir, exercise, operation, None, "error", str(exc))
                summary.failed += 1
                continue
            budget.add(result.cost_usd)
            summary.cost_usd = round(budget.spent - start_spent, 8)
            try:
                payload = ai.parse_json(result.content)
                topic_ids = ai.validate_typed_classification(payload, valid_topic_ids)
            except ai.AIError as exc:
                _record(actor, bank_dir, exercise, operation, result, "error", str(exc))
                summary.failed += 1
                continue
            choices = None
            if exercise["choices_json"] is not None:
                try:
                    choices = json.loads(exercise["choices_json"])
                except json.JSONDecodeError:
                    choices = None
            try:
                core.save_enrichment(
                    actor,
                    bank_dir,
                    exercise["id"],
                    exercise["transcription_latex"],
                    choices,
                    topic_ids,
                )
            except (core.CulegereError, ValueError) as exc:
                _record(actor, bank_dir, exercise, operation, result, "error", str(exc))
                summary.failed += 1
                continue
            _record(actor, bank_dir, exercise, operation, result, "ok")
            summary.enriched += 1

    summary.cost_usd = round(budget.spent - start_spent, 8)
    return summary
