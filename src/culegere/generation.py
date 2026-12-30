"""Generate new worksheet exercises from bank examples, without bank writes.

Reads example exercises through the core layer, asks the injected AI client
for new exercises, validates the response and returns plain dicts. It never
inserts, edits, hides or deletes bank rows and never writes image files.
"""

from __future__ import annotations

import json
from pathlib import Path

from culegere import ai, core
from culegere.core import Actor

MAX_COUNT = 10


def _example_payload(exercise: dict) -> dict:
    choices: list[str] = []
    raw_choices = exercise.get("choices_json")
    if raw_choices:
        try:
            parsed = json.loads(raw_choices)
        except (TypeError, ValueError):
            parsed = []
        if isinstance(parsed, list):
            choices = [choice for choice in parsed if isinstance(choice, str)]
    return {
        "text_latex": (exercise.get("transcription_latex") or "").strip(),
        "choices": choices,
    }


def generate_exercises(
    actor: Actor,
    bank_dir: Path,
    *,
    example_ids: list[int] | None = None,
    topic_ids: list[str] | None = None,
    count: int = 1,
    instructions: str | None = None,
    item_type: str | None = None,
    answer: object = None,
    client: object,
    model: str | None = None,
) -> list[dict]:
    """Return validated generated exercises; never writes to the bank."""
    bank_dir = Path(bank_dir)
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_COUNT:
        raise ValueError(f"count trebuie să fie între 1 și {MAX_COUNT}.")
    if instructions is not None:
        if not isinstance(instructions, str):
            raise ValueError("instructions trebuie să fie un text.")
        instructions = instructions.strip() or None
    cleaned_item_type = core.validate_item_type(item_type)
    if answer is not None and not isinstance(answer, bool):
        answer = core.validate_answer(cleaned_item_type, answer)
    cleaned_examples: list[int] = []
    for exercise_id in example_ids or []:
        if not isinstance(exercise_id, int) or isinstance(exercise_id, bool):
            raise ValueError("example_ids trebuie să fie o listă de ID-uri întregi.")
        if exercise_id not in cleaned_examples:
            cleaned_examples.append(exercise_id)
    cleaned_topics: list[str] = []
    for topic_id in topic_ids or []:
        if not isinstance(topic_id, str):
            raise ValueError("topic_ids trebuie să fie o listă de ID-uri de teme.")
        if topic_id not in cleaned_topics:
            cleaned_topics.append(topic_id)
    if bool(cleaned_examples) == bool(cleaned_topics):
        raise ValueError("Folosește fie example_ids, fie topic_ids.")

    examples: list[dict] = []
    if cleaned_examples:
        for exercise_id in cleaned_examples:
            try:
                exercise = core.read_exercise(actor, bank_dir, exercise_id)
            except core.NotFound as exc:
                raise ValueError(f"Exercițiul {exercise_id} nu există.") from exc
            if exercise["hidden"]:
                raise ValueError(f"Exercițiul {exercise_id} este ascuns.")
            examples.append(_example_payload(exercise))
    topic_names: list[str] = []
    if cleaned_topics:
        taxonomy = core.list_taxonomy(actor, bank_dir)
        by_id = {topic["id"]: topic for topic in taxonomy}
        for topic_id in cleaned_topics:
            if topic_id not in by_id:
                raise ValueError(f"Tema {topic_id} nu există.")
            topic_names.append(by_id[topic_id]["name"])

    prompt = ai.generation_prompt(
        examples=examples,
        topics=topic_names,
        count=count,
        instructions=instructions,
        item_type=cleaned_item_type,
        answer=answer,
    )
    result = client.chat([{"role": "user", "content": prompt}], tools=None, model=model)
    payload = ai.parse_json(result.content)
    generated = ai.validate_generation(payload, requested_item_type=cleaned_item_type)
    if len(generated) != count:
        raise ai.AIValidationError(
            f"generation returned {len(generated)} exercises instead of {count}"
        )
    if isinstance(answer, dict):
        for item in generated:
            if "answer" not in item:
                normalized = core.validate_answer(
                    item.get("item_type"),
                    answer,
                    item.get("choices") or [],
                )
                if normalized is not None:
                    item["answer"] = normalized
    elif answer is True:
        for index, item in enumerate(generated, start=1):
            if "answer" not in item:
                raise ai.AIValidationError(
                    f"generated exercise {index} is missing the requested answer"
                )
    return generated
