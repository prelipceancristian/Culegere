"""OpenRouter client, prompts and validators for AI features.

The module is independent of the bank and can be injected with a fake client in
tests. It never touches the database.
"""

from __future__ import annotations

import base64
import json
import math
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

MODEL = "anthropic/claude-haiku-5.5"
MODELS = {"anthropic/claude-haiku-5.5": {"prompt_per_m": 0.10, "completion_per_m": 0.50}}
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_KEY_URL = "https://openrouter.ai/api/v1/key"
RETRY_BACKOFF = 2.0


class AIError(Exception):
    """Base error for AI operations."""


class MissingAPIKey(AIError):
    """No OpenRouter API key was configured."""


class AIResponseError(AIError):
    """The provider could not be reached or returned an error."""


class AIValidationError(AIError):
    """The AI returned valid HTTP but an unusable payload."""


class CostLimitExceeded(AIError):
    """The per-command AI spending cap has been reached."""


@dataclass
class CostBudget:
    """Shared spending tracker used across one CLI command invocation."""

    max_cost: float
    spent: float = 0.0

    def reached(self) -> bool:
        return self.spent >= self.max_cost

    def add(self, cost_usd: float) -> None:
        self.spent += cost_usd


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class AIResult:
    content: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    tool_calls: list[ToolCall] = field(default_factory=list)


def get_api_key(secrets_dir: Path = Path("secrets")) -> str | None:
    key = os.environ.get("OPENROUTER_API_KEY")
    if key:
        return key.strip()
    key_file = Path(secrets_dir) / "openrouter_api_key.txt"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    return None


def get_chat_api_key(secrets_dir: Path = Path("secrets")) -> str | None:
    """Separate key used only by the chat agent, never the shared enrichment key."""
    key = os.environ.get("CULEGERE_CHAT_API_KEY")
    if key and key.strip():
        return key.strip()
    key_file = Path(secrets_dir) / "chat_openrouter_api_key.txt"
    if key_file.exists():
        value = key_file.read_text(encoding="utf-8").strip()
        return value or None
    return None


def estimate_cost(
    prompt_tokens: int,
    completion_tokens: int,
    model: str = MODEL,
) -> float:
    rates = MODELS.get(model, MODELS[MODEL])
    return (
        prompt_tokens * rates["prompt_per_m"] + completion_tokens * rates["completion_per_m"]
    ) / 1_000_000


def strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def parse_json(content: str) -> dict:
    try:
        parsed = json.loads(strip_fences(content))
    except json.JSONDecodeError as exc:
        raise AIValidationError(f"AI response is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise AIValidationError("AI response must be a JSON object")
    return parsed


def image_data_uri(data: bytes, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


class OpenRouterClient:
    """Small OpenRouter chat-completions client with retries."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = MODEL,
        timeout: int = 120,
    ) -> None:
        self.api_key = api_key or get_api_key()
        if not self.api_key:
            raise MissingAPIKey(
                "OpenRouter API key not found. Set OPENROUTER_API_KEY or create "
                "secrets/openrouter_api_key.txt."
            )
        self.model = model
        self.timeout = timeout

    def verify(self) -> None:
        """Check that the configured key is accepted before making bank writes."""
        request = urllib.request.Request(
            OPENROUTER_KEY_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status >= 400:
                    raise AIResponseError(f"OpenRouter key check failed: HTTP {status}")
        except urllib.error.HTTPError as exc:
            raise AIResponseError(f"OpenRouter key check failed: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise AIResponseError(f"OpenRouter key check failed: {exc}") from exc

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "X-Title": "Culegere",
        }
        last_error: Exception | None = None
        for attempt in range(3):
            request = urllib.request.Request(
                OPENROUTER_URL, data=body, headers=headers, method="POST"
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise AIResponseError("OpenRouter returned invalid JSON") from exc
            except urllib.error.HTTPError as exc:
                if 400 <= exc.code < 500 and exc.code != 429:
                    raise AIResponseError(f"OpenRouter HTTP {exc.code}: {exc.reason}") from exc
                last_error = exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
            if attempt < 2:
                time.sleep(RETRY_BACKOFF * (attempt + 1))
        raise AIResponseError(f"OpenRouter request failed: {last_error}") from last_error

    def _parse_message(self, raw: dict, model: str) -> AIResult:
        if not isinstance(raw, dict):
            raise AIResponseError("OpenRouter returned an invalid response object")
        try:
            choices = raw.get("choices")
            if not isinstance(choices, list) or not choices:
                raise AIResponseError("OpenRouter returned no choices")
            choice = choices[0]
            if not isinstance(choice, dict):
                raise AIResponseError("OpenRouter returned an invalid choice")
            message = choice.get("message")
            if not isinstance(message, dict):
                raise AIResponseError("OpenRouter returned invalid message")
            content_text = message.get("content") or ""
            if not isinstance(content_text, str):
                raise AIResponseError("OpenRouter returned non-text content")
            tool_calls: list[ToolCall] = []
            raw_tool_calls = message.get("tool_calls") or []
            if not isinstance(raw_tool_calls, list):
                raise AIResponseError("OpenRouter returned invalid tool_calls")
            for index, call in enumerate(raw_tool_calls, start=1):
                if not isinstance(call, dict):
                    raise AIResponseError("OpenRouter returned invalid tool call")
                function = call.get("function") or {}
                if not isinstance(function, dict):
                    raise AIResponseError("OpenRouter returned invalid tool function")
                name = function.get("name")
                arguments = function.get("arguments", "{}")
                if not isinstance(name, str) or not name:
                    raise AIResponseError("OpenRouter tool call is missing a name")
                if not isinstance(arguments, str):
                    raise AIResponseError("OpenRouter tool arguments must be a JSON string")
                call_id = call.get("id") or f"call_{index}"
                tool_calls.append(ToolCall(id=str(call_id), name=name, arguments=arguments))
            usage = raw.get("usage", {}) or {}
            if not isinstance(usage, dict):
                raise AIResponseError("OpenRouter returned invalid usage")
            prompt_tokens = int(usage.get("prompt_tokens", 0))
            completion_tokens = int(usage.get("completion_tokens", 0))
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise AIResponseError(f"Unexpected OpenRouter response: {exc}") from exc
        return AIResult(
            content=content_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=estimate_cost(prompt_tokens, completion_tokens, model),
            tool_calls=tool_calls,
        )

    def complete(self, prompt: str, images: list[bytes] | None = None) -> AIResult:
        content: list[dict] = [{"type": "text", "text": prompt}]
        for image in images or []:
            content.append({"type": "image_url", "image_url": {"url": image_data_uri(image)}})
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [{"role": "user", "content": content}],
        }
        raw = self._post(payload)
        return self._parse_message(raw, self.model)

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        model: str | None = None,
    ) -> AIResult:
        selected_model = model or self.model
        payload: dict = {
            "model": selected_model,
            "temperature": 0,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
        raw = self._post(payload)
        return self._parse_message(raw, selected_model)


def segmentation_prompt() -> str:
    return """You are extracting exercises from one page of a Romanian maths exam for grades 5-8.
Return ONLY valid JSON with this shape:
{
  "exercises": [
    {
      "label": "1 or null if not numbered",
      "section_label": "Partea I or null",
      "bbox": {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0},
      "continues_previous": false
    }
  ]
}
Coordinates are normalized 0..1 with origin at the top-left of the page.
Include the whole exercise, including its figures and answer choices.
Set continues_previous to true only when this block continues an exercise
from the previous page. Do not invent exercises. If the page has no exercises,
return {"exercises": []}.
"""


_HEADER_MARKERS = {1: "#", 2: "##", 3: "###", 4: "####", 5: "#####"}


def build_taxonomy_catalog(taxonomy: list[dict]) -> str:
    """Render the taxonomy as a compact grouped hierarchy.

    Non-leaf nodes (area, domain, subdomain, micro-topic, sub-item with details)
    become Markdown headers; every leaf becomes a ``- {id} | {name}`` line, so
    the model only ever sees taggable leaf IDs.
    """
    lines: list[str] = []
    for node in taxonomy:
        if node["is_leaf"]:
            lines.append(f"- {node['id']} | {node['name']}")
        else:
            marker = _HEADER_MARKERS.get(node["level"], "#" * node["level"])
            lines.append(f"{marker} {node['id']} | {node['name']}")
    return "\n".join(lines)


def transcription_prompt(context: str | None = None) -> str:
    """Prompt for transcribing one exercise image; it carries no taxonomy catalog."""
    context_line = f"Context: {context}\n\n" if context else ""
    return f"""You are transcribing one Romanian maths exercise (grades 5-8) from an image.
{context_line}Return ONLY valid JSON with this shape:
{{
  "transcription_latex": "full exercise text with LaTeX formulas and Romanian diacritics",
  "choices": ["a) ...", "b) ..."]
}}
Rules:
- Write the full statement of the exercise; use LaTeX math such as $x^2+1$.
- Keep Romanian diacritics.
- Put any answer choices in "choices" in order; use an empty list when there are none.
- Do not include the exercise number or points column.
- Do not invent exercises or answers.
- Do not classify the exercise and do not return topics.
"""


def classify_batch_prompt(
    taxonomy: list[dict],
    items: list[dict],
    context: str | None = None,
) -> str:
    """Prompt classifying a batch of transcriptions; the catalog is sent once."""
    catalog = build_taxonomy_catalog(taxonomy)
    context_line = f"Context: {context}\n\n" if context else ""
    blocks = [f"[{item['index']}]\n{item['transcription_latex']}" for item in items]
    exercises_text = "\n\n".join(blocks)
    return f"""You are tagging Romanian maths exercises (grades 5-8).
Choose the leaf topics that apply from ONLY this fixed hierarchy:
{catalog}

{context_line}Exercises:
{exercises_text}

Return ONLY valid JSON with this shape:
{{"results": [{{"index": 0, "topic_ids": ["A1.2.b.1.1"]}}]}}
Rules:
- Return one entry for every exercise index shown above, using the same index number.
- Use 1 or more topic IDs per exercise; an exercise can have several topics.
- Only the IDs on the `- ID | name` lines are valid: the headers (lines starting with
  `#`) are groups and must never be returned.
- Copy each ID exactly, character for character (letters, digits and dots, e.g.
  `A1.2.b.1.1`). Never shorten, translate or reformat an ID.
- Do not invent IDs.
"""


def generation_prompt(
    examples: list[dict] | None = None,
    topics: list[str] | None = None,
    count: int = 1,
    instructions: str | None = None,
    item_type: str | None = None,
    answer: object = None,
) -> str:
    blocks: list[str] = []
    for index, example in enumerate(examples or [], start=1):
        lines = [f"Example {index}:"]
        text = (example.get("text_latex") or "").strip()
        if text:
            lines.append(f"Text: {text}")
        else:
            lines.append("Text: (image-only exercise, no transcription available)")
        choices = example.get("choices") or []
        if choices:
            lines.append("Choices: " + " | ".join(choices))
        blocks.append("\n".join(lines))
    examples_text = "\n\n".join(blocks) if blocks else "(no examples)"
    topic_line = f"Theme topics: {', '.join(topics)}\n" if topics else ""
    instructions_line = f"Variation instructions: {instructions}\n" if instructions else ""
    type_line = f"Requested exercise type for every exercise: {item_type}.\n" if item_type else ""
    answer_requested = answer is not None and answer is not False
    if answer_requested:
        if isinstance(answer, dict):
            answer_line = (
                "Use this requested correct answer for every exercise: "
                + json.dumps(answer, ensure_ascii=False)
                + "\n"
            )
        else:
            answer_line = "Include the correct answer for every exercise.\n"
    else:
        answer_line = ""
    item_type_field = f'\n      "item_type": "{item_type}",' if item_type else ""
    answer_field = '\n      "answer": {...}' if answer_requested else ""
    type_rule = (
        f'Every exercise must include "item_type": "{item_type}".'
        if item_type
        else 'Include "item_type" only if a type is requested; otherwise omit it.'
    )
    answer_rule = (
        '- Include "answer" matching item_type: "single_choice" uses '
        '{"letter": "b"}, "multiple_choice" uses {"letters": ["a", "c"]}, '
        '"true_false" uses {"value": true}, "written" uses {"text": "..."}.'
        if answer_requested
        else '- Do not invent answers; omit "answer".'
    )
    return f"""You are creating new Romanian maths exercises for grades 5-8 for a worksheet.
Create {count} new exercise(s) on the same theme and style, without copying the examples.

{examples_text}

{topic_line}{instructions_line}{type_line}{answer_line}
Return ONLY valid JSON with this shape:
{{
  "exercises": [
    {{
      "text_latex": "full exercise statement with LaTeX formulas and Romanian diacritics",
      "choices": ["a) ...", "b) ..."]{item_type_field}{answer_field}
    }}
  ]
}}
Rules:
- Return exactly {count} exercise(s).
- Write in Romanian with correct diacritics. Use LaTeX math such as $x^2+1$ inside text_latex.
- Do not include exercise numbers or points.
- Put sub-points (a), b), ...) on separate lines using real newlines,
  not LaTeX line breaks outside math.
- Include "choices" only when the examples, request or item_type call for answer choices;
  omit it otherwise.
- {type_rule}
{answer_rule}
"""


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_segmentation(payload: dict, page_number: int) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("exercises"), list):
        raise AIValidationError("segmentation response must contain an exercises list")
    exercises = payload["exercises"]
    if len(exercises) > 40:
        raise AIValidationError("segmentation returned too many exercises on one page")
    result = []
    for index, item in enumerate(exercises, start=1):
        if not isinstance(item, dict):
            raise AIValidationError(f"exercise {index} is not an object")
        bbox = item.get("bbox")
        if not isinstance(bbox, dict):
            raise AIValidationError(f"exercise {index} has no bbox")
        x, y = bbox.get("x"), bbox.get("y")
        width, height = bbox.get("width"), bbox.get("height")
        if not all(_is_number(v) for v in (x, y, width, height)):
            raise AIValidationError(f"exercise {index} bbox has non-numeric coordinates")
        assert isinstance(x, (int, float))
        assert isinstance(y, (int, float))
        assert isinstance(width, (int, float))
        assert isinstance(height, (int, float))
        if width <= 0 or height <= 0:
            raise AIValidationError(f"exercise {index} bbox is empty")
        if x < 0 or y < 0 or x + width > 1.000001 or y + height > 1.000001:
            raise AIValidationError(f"exercise {index} bbox is outside the page")
        continuation = item.get("continues_previous", False)
        if not isinstance(continuation, bool):
            raise AIValidationError(f"exercise {index} continues_previous must be boolean")
        if continuation and page_number <= 1:
            raise AIValidationError("first page cannot continue a previous exercise")
        label = item.get("label")
        if label is not None and not isinstance(label, str):
            raise AIValidationError(f"exercise {index} label must be a string or null")
        section_label = item.get("section_label")
        if section_label is not None and not isinstance(section_label, str):
            raise AIValidationError(f"exercise {index} section_label must be a string or null")
        result.append(
            {
                "label": label,
                "section_label": section_label,
                "bbox": {
                    "x": float(x),
                    "y": float(y),
                    "width": float(width),
                    "height": float(height),
                },
                "continues_previous": continuation,
            }
        )
    return result


def _validate_topic_ids(topic_ids: object, valid_topic_ids: set[str]) -> list[str]:
    if not isinstance(topic_ids, list) or not topic_ids:
        raise AIValidationError("topic_ids must be a non-empty list")
    cleaned: list[str] = []
    for topic_id in topic_ids:
        if not isinstance(topic_id, str):
            raise AIValidationError("topic ID must be a string")
        if topic_id not in valid_topic_ids:
            raise AIValidationError(f"unknown topic ID: {topic_id}")
        if topic_id not in cleaned:
            cleaned.append(topic_id)
    return cleaned


def validate_transcription(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise AIValidationError("transcription response must be an object")
    transcription = payload.get("transcription_latex")
    if not isinstance(transcription, str) or not transcription.strip():
        raise AIValidationError("transcription_latex must be a non-empty string")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not all(isinstance(choice, str) for choice in choices):
        raise AIValidationError("choices must be a list of strings")
    return {
        "transcription_latex": transcription.strip(),
        "choices": choices,
    }


def validate_classification_batch(
    payload: dict,
    valid_topic_ids: set[str],
    expected_indexes: list[int],
) -> tuple[dict[int, list[str]], dict[int, str]]:
    """Validate a batched classification response.

    Returns ``(results, errors)`` keyed by exercise index. Only a wholly
    unusable response (no object, or no ``results`` list) raises; a single bad
    result is reported in ``errors`` so its siblings can still be saved.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise AIValidationError("classification response must contain a results list")
    expected = set(expected_indexes)
    results: dict[int, list[str]] = {}
    errors: dict[int, str] = {}
    seen: set[int] = set()
    for raw in payload["results"]:
        if not isinstance(raw, dict):
            continue
        index = raw.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            continue
        if index in seen:
            errors[index] = f"duplicate index in response: {index}"
            results.pop(index, None)
            continue
        seen.add(index)
        if index not in expected:
            continue
        try:
            results[index] = _validate_topic_ids(raw.get("topic_ids"), valid_topic_ids)
        except AIValidationError as exc:
            errors[index] = str(exc)
    for index in expected_indexes:
        if index not in results and index not in errors:
            errors[index] = f"missing result for index {index}"
    return results, errors


def validate_generation(
    payload: dict,
    *,
    requested_item_type: str | None = None,
) -> list[dict]:
    from culegere import core

    if not isinstance(payload, dict) or not isinstance(payload.get("exercises"), list):
        raise AIValidationError("generation response must contain an exercises list")
    exercises = payload["exercises"]
    if not exercises:
        raise AIValidationError("generation response returned no exercises")
    if len(exercises) > 20:
        raise AIValidationError("generation returned too many exercises")
    result: list[dict] = []
    for index, item in enumerate(exercises, start=1):
        if not isinstance(item, dict):
            raise AIValidationError(f"generated exercise {index} is not an object")
        text = item.get("text_latex")
        if not isinstance(text, str) or not text.strip():
            raise AIValidationError(f"generated exercise {index} has no text_latex")
        choices = item.get("choices", [])
        if choices is None:
            choices = []
        if not isinstance(choices, list) or not all(
            isinstance(choice, str) and choice.strip() for choice in choices
        ):
            raise AIValidationError(f"generated exercise {index} has invalid choices")
        cleaned_choices = [choice.strip() for choice in choices]
        raw_type = item.get("item_type")
        try:
            if raw_type is None:
                item_type = core.validate_item_type(requested_item_type)
            else:
                item_type = core.validate_item_type(raw_type)
        except ValueError as exc:
            raise AIValidationError(f"generated exercise {index} has invalid item_type") from exc
        if requested_item_type is not None and item_type != requested_item_type:
            raise AIValidationError(
                f"generated exercise {index} does not match requested item_type"
            )
        raw_answer = item.get("answer")
        try:
            answer = core.validate_answer(item_type, raw_answer, cleaned_choices)
        except ValueError as exc:
            raise AIValidationError(
                f"generated exercise {index} has invalid answer: {exc}"
            ) from exc
        entry: dict = {
            "text_latex": text.strip(),
            "choices": cleaned_choices,
        }
        if item_type is not None:
            entry["item_type"] = item_type
        if answer is not None:
            entry["answer"] = answer
        result.append(entry)
    return result
