"""Compare free-text topic tagging with taxonomy-constrained tagging.

Run:
    uv run python -m experiments.step0.taxonomy_trial [SOURCE ...]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from experiments.step0.ai_trial import (
    MODELS,
    call_openrouter,
    estimate_cost,
    get_api_key,
    image_data_uri,
    strip_fences,
)
from experiments.step0.classify_trial import exercise_image, load_exercises

MODEL = MODELS[1]  # anthropic/claude-haiku-5.5


def build_catalog(taxonomy: dict) -> list[tuple[str, str, str, str]]:
    entries = []
    idx = 0
    for grade in ["5", "6", "7", "8"]:
        for item in taxonomy["grades"][grade]:
            for topic in item["topics"]:
                idx += 1
                if isinstance(topic, dict):
                    topic_id = topic.get("id", f"T{idx:02d}")
                    name = topic["name"]
                else:
                    topic_id = f"T{idx:02d}"
                    name = topic
                entries.append((topic_id, grade, item["unit"], name))
    return entries


def build_prompt(entries: list[tuple[str, str, str, str]]) -> str:
    lines = [f"- {eid} | Clasa {grade} | {unit} | {topic}" for eid, grade, unit, topic in entries]
    catalog = "\n".join(lines)
    return f"""You are tagging one Romanian maths exercise (grades 5-8).
Choose the topics that apply from ONLY this fixed list (use the IDs):
{catalog}

Return ONLY valid JSON (no markdown fences) with this shape:
{{
  "transcription_latex": "full exercise text with LaTeX formulas and Romanian diacritics",
  "choices": ["a) ..."],
  "answer": "letter or text if printed in the image, else null",
  "topic_ids": ["T01"]
}}
Rules:
- Use 1 or more topic IDs; an exercise can have several topics.
- Each ID must be copied exactly from the list above. Do not invent IDs.
- Do not include the exercise number or points column.
- Do not invent exercises or answers.
"""


def validate_topics(parsed: dict | None, allowed: set[str]) -> list[str]:
    if not isinstance(parsed, dict):
        return ["not a JSON object"]
    ids = parsed.get("topic_ids")
    if not isinstance(ids, list) or not ids:
        return ["missing topic_ids"]
    return [f"not in taxonomy: {t!r}" for t in ids if t not in allowed]


def run(
    sources: list[str],
    taxonomy_path: Path = Path("specs/taxonomy.json"),
    split_dir: Path = Path("out/step0/split"),
    out_dir: Path = Path("out/step0/ai-trial/taxonomy-trial-ids"),
    api_key: str | None = None,
) -> dict:
    taxonomy = json.loads(taxonomy_path.read_text(encoding="utf-8"))
    entries = build_catalog(taxonomy)
    allowed = {e[0] for e in entries}
    by_id = {e[0]: e for e in entries}
    prompt = build_prompt(entries)
    out_dir.mkdir(parents=True, exist_ok=True)
    runs = []
    total_cost = 0.0
    for source_stem in sources:
        exercises = load_exercises(split_dir, source_stem)
        source_dir = out_dir / source_stem
        source_dir.mkdir(exist_ok=True)
        for ex, image_paths in exercises:
            subject, number = ex["subject"], ex["number"]
            out_file = source_dir / f"s{subject}-ex-{number:02d}.json"
            if out_file.exists():
                existing = json.loads(out_file.read_text(encoding="utf-8"))
                cost = float(existing.get("cost_usd", 0))
                total_cost += cost
                runs.append(
                    {
                        "source": source_stem,
                        "subject": subject,
                        "number": number,
                        "status": "ok (resumed)",
                        "cost_usd": round(cost, 8),
                        "problems": existing.get("problems", []),
                    }
                )
                continue
            if not api_key:
                raise SystemExit(
                    "OpenRouter API key not found. Set OPENROUTER_API_KEY or create "
                    "secrets/openrouter_api_key.txt."
                )
            print(f"Calling {MODEL['id']} on {source_stem} S{subject} ex{number} ...")
            img = exercise_image(image_paths)
            try:
                raw = call_openrouter(api_key, MODEL["id"], prompt, image_data_uri(img))
            except Exception as exc:
                print(f"  ERROR: {exc}")
                runs.append(
                    {
                        "source": source_stem,
                        "subject": subject,
                        "number": number,
                        "status": f"error: {exc}",
                    }
                )
                continue
            content = raw.get("choices", [{}])[0].get("message", {}).get("content", "")
            usage = raw.get("usage", {}) or {}
            ptok = int(usage.get("prompt_tokens", 0))
            ctok = int(usage.get("completion_tokens", 0))
            cost = estimate_cost(MODEL, ptok, ctok)
            total_cost += cost
            try:
                parsed = json.loads(strip_fences(content))
            except Exception:
                parsed = None
            problems = validate_topics(parsed, allowed)
            resolved = []
            if isinstance(parsed, dict) and isinstance(parsed.get("topic_ids"), list):
                for tid in parsed["topic_ids"]:
                    if tid in by_id:
                        _id, grade, unit, topic = by_id[tid]
                        resolved.append({"id": tid, "grade": grade, "unit": unit, "topic": topic})
            record = {
                "source": source_stem,
                "subject": subject,
                "number": number,
                "model": MODEL["id"],
                "prompt_tokens": ptok,
                "completion_tokens": ctok,
                "cost_usd": round(cost, 8),
                "raw_content": content,
                "parsed": parsed,
                "resolved_topics": resolved,
                "problems": problems,
            }
            out_file.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"  ${cost:.5f} topics={[r['topic'] for r in resolved]}")
            runs.append(
                {
                    "source": source_stem,
                    "subject": subject,
                    "number": number,
                    "status": "ok",
                    "cost_usd": round(cost, 8),
                    "problems": problems,
                }
            )
    summary = {
        "model": MODEL["id"],
        "sources": sources,
        "exercises": len(runs),
        "total_cost_usd": round(total_cost, 8),
        "cost_per_exercise_usd": round(total_cost / len(runs), 8) if runs else 0,
        "runs": runs,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Done. {len(runs)} exercises, total ${total_cost:.5f}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Taxonomy-constrained topic tagging trial")
    parser.add_argument("sources", nargs="*", default=["Model_EN_2021"])
    parser.add_argument("--taxonomy", type=Path, default=Path("specs/taxonomy.json"))
    parser.add_argument("--split-dir", type=Path, default=Path("out/step0/split"))
    parser.add_argument("--out", type=Path, default=Path("out/step0/ai-trial/taxonomy-trial-ids"))
    args = parser.parse_args()
    run(
        args.sources,
        taxonomy_path=args.taxonomy,
        split_dir=args.split_dir,
        out_dir=args.out,
        api_key=get_api_key(),
    )


if __name__ == "__main__":
    main()
