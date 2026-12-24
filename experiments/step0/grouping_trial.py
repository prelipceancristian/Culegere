"""Test batching split exercises into one AI call (with taxonomy IDs).

Run:
    uv run python -m experiments.step0.grouping_trial
"""

from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image

from experiments.step0.ai_trial import MODELS, estimate_cost, get_api_key, strip_fences
from experiments.step0.classify_trial import exercise_image, load_exercises
from experiments.step0.taxonomy_trial import build_catalog

MODEL = MODELS[1]  # anthropic/claude-haiku-5.5
SIZES = [6, 10, 15]


def data_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def build_prompt(entries: list[tuple[str, str, str, str]], count: int) -> str:
    lines = [f"- {eid} | Clasa {grade} | {unit} | {topic}" for eid, grade, unit, topic in entries]
    catalog = "\n".join(lines)
    return f"""You are tagging {count} Romanian maths exercises (grades 5-8).
Each exercise is a separate image, labelled Exercise 1 ... Exercise {count}.
Choose topics from ONLY this fixed list (use the IDs):
{catalog}

Return ONLY valid JSON (no markdown fences) with this exact shape:
{{
  "exercises": [
    {{
      "index": 1,
      "transcription_latex": "full exercise text with LaTeX and Romanian diacritics",
      "choices": ["a) ..."],
      "answer": "letter or text if printed in the image, else null",
      "topic_ids": ["T01"]
    }}
  ]
}}
Rules:
- Return exactly {count} objects, with index 1..{count} matching the image labels.
- Use 1 or more topic IDs per exercise; an exercise can have several topics.
- Each ID must be copied exactly from the list. Do not invent IDs.
- Do not include the exercise number or points column.
- Do not invent exercises or answers.
"""


def call_multi(api_key: str, prompt: str, images: list[Image.Image], count: int) -> dict:
    content = [{"type": "text", "text": prompt}]
    for i, img in enumerate(images, 1):
        content.append({"type": "text", "text": f"Exercise {i}"})
        content.append({"type": "image_url", "image_url": {"url": data_uri(img)}})
    payload = {
        "model": MODEL["id"],
        "temperature": 0,
        "max_tokens": 16000,
        "messages": [{"role": "user", "content": content}],
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "Culegere grouping trial",
        },
        method="POST",
    )
    last_error = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 401, 402, 403, 404):
                raise
            last_error = exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_error = exc
        if attempt < 2:
            time.sleep(2 * (attempt + 1))
    assert last_error is not None
    raise last_error


def validate_batch(parsed, count: int, allowed: set[str]) -> list[str]:
    if not isinstance(parsed, dict):
        return ["not a JSON object"]
    items = parsed.get("exercises")
    if not isinstance(items, list):
        return ["missing exercises list"]
    problems = []
    if len(items) != count:
        problems.append(f"expected {count} exercises, got {len(items)}")
    indices = [i.get("index") for i in items if isinstance(i, dict)]
    if indices != list(range(1, count + 1)):
        problems.append(f"bad indices: {indices}")
    for item in items:
        ids = item.get("topic_ids") if isinstance(item, dict) else None
        if not isinstance(ids, list) or not ids:
            idx = item.get("index") if isinstance(item, dict) else "?"
            problems.append(f"exercise {idx}: missing topic_ids")
            continue
        for tid in ids:
            if tid not in allowed:
                problems.append(f"bad topic id {tid!r}")
    return problems


def load_baseline(base_dir: Path) -> dict[tuple[int, int], set[str]]:
    baseline = {}
    for f in sorted(base_dir.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        key = (int(d["subject"]), int(d["number"]))
        ids = {r["id"] for r in d.get("resolved_topics", [])}
        baseline[key] = ids
    return baseline


def run(
    size_list: list[int] = SIZES,
    source_stem: str = "Model_EN_2021",
    split_dir: Path = Path("out/step0/split"),
    taxonomy_path: Path = Path("specs/taxonomy.json"),
    out_dir: Path = Path("out/step0/ai-trial/grouping-trial"),
    baseline_dir: Path = Path("out/step0/ai-trial/taxonomy-trial-ids/Model_EN_2021"),
    api_key: str | None = None,
) -> dict:
    taxonomy = json.loads(taxonomy_path.read_text(encoding="utf-8"))
    entries = build_catalog(taxonomy)
    allowed = {e[0] for e in entries}
    exercises = load_exercises(split_dir, source_stem)
    baseline = load_baseline(baseline_dir) if baseline_dir.exists() else {}
    results = {}
    for size in size_list:
        size_dir = out_dir / f"group-{size}"
        size_dir.mkdir(parents=True, exist_ok=True)
        total_cost = 0.0
        calls = 0
        batches = []
        groups = [exercises[i : i + size] for i in range(0, len(exercises), size)]
        for bi, group in enumerate(groups, 1):
            batch_file = size_dir / f"batch-{bi:02d}.json"
            if batch_file.exists():
                rec = json.loads(batch_file.read_text(encoding="utf-8"))
                total_cost += rec.get("cost_usd", 0)
                calls += 1
                batches.append(rec)
                continue
            if not api_key:
                raise SystemExit("Missing OpenRouter API key")
            prompt = build_prompt(entries, len(group))
            images = [exercise_image(paths) for _ex, paths in group]
            print(
                f"Calling {MODEL['id']} group size {size}, batch {bi} ({len(group)} exercises) ..."
            )
            raw = call_multi(api_key, prompt, images, len(group))
            content = raw.get("choices", [{}])[0].get("message", {}).get("content", "")
            usage = raw.get("usage", {}) or {}
            ptok = int(usage.get("prompt_tokens", 0))
            ctok = int(usage.get("completion_tokens", 0))
            cost = estimate_cost(MODEL, ptok, ctok)
            total_cost += cost
            calls += 1
            try:
                parsed = json.loads(strip_fences(content))
            except Exception:
                parsed = None
            problems = validate_batch(parsed, len(group), allowed)
            rec = {
                "size": size,
                "batch": bi,
                "source": source_stem,
                "subjects_numbers": [[e[0]["subject"], e[0]["number"]] for e in group],
                "prompt_tokens": ptok,
                "completion_tokens": ctok,
                "cost_usd": round(cost, 8),
                "parsed": parsed,
                "raw_content": content,
                "problems": problems,
            }
            batch_file.write_text(
                json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"  ${cost:.5f} problems={problems}")
            batches.append(rec)
            (size_dir / "summary.json").write_text(
                json.dumps(
                    {
                        "size": size,
                        "calls": calls,
                        "total_cost_usd": round(total_cost, 8),
                        "cost_per_exercise_usd": round(
                            total_cost / max(1, sum(len(g) for g in groups[:calls])), 8
                        ),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

        # compare topic IDs with baseline
        exact = 0
        agree_total = 0
        comparisons = []
        for rec in batches:
            parsed = rec.get("parsed") or {}
            items = parsed.get("exercises") if isinstance(parsed, dict) else []
            for item, key in zip(items or [], rec["subjects_numbers"], strict=False):
                ids = set(item.get("topic_ids", [])) if isinstance(item, dict) else set()
                base = baseline.get(tuple(key), set())
                exact += int(ids == base)
                agree_total += 1
                comparisons.append(
                    {
                        "subject": key[0],
                        "number": key[1],
                        "group_topics": sorted(ids),
                        "baseline_topics": sorted(base),
                        "exact_match": ids == base,
                        "jaccard": round(len(ids & base) / len(ids | base), 2)
                        if ids | base
                        else 1.0,
                    }
                )
        results[size] = {
            "calls": calls,
            "for_exercises": sum(len(g) for g in groups),
            "total_cost_usd": round(total_cost, 8),
            "cost_per_exercise_usd": round(total_cost / len(exercises), 8),
            "exact_topic_matches": exact,
            "compared": agree_total,
            "comparisons": comparisons,
        }
        (size_dir / "summary.json").write_text(
            json.dumps(results[size], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"Size {size}: {calls} calls, ${total_cost:.5f}, "
            f"${total_cost / len(exercises):.5f}/exercise, "
            f"exact topic matches {exact}/{agree_total}"
        )
    (out_dir / "summary.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Grouping trial")
    parser.add_argument("--sizes", type=int, nargs="*", default=SIZES)
    parser.add_argument("--out", type=Path, default=Path("out/step0/ai-trial/grouping-trial"))
    args = parser.parse_args()
    run(args.sizes, out_dir=args.out, api_key=get_api_key())


if __name__ == "__main__":
    main()
