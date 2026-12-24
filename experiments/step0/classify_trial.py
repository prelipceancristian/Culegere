"""Trial transcription + classification on already-split exercise images.

Run:
    uv run python -m experiments.step0.classify_trial [SOURCE ...] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image

from experiments.step0.ai_trial import (
    MODELS,
    call_openrouter,
    estimate_cost,
    get_api_key,
    image_data_uri,
    strip_fences,
)

MODEL = MODELS[1]  # anthropic/claude-haiku-5.5

PROMPT = """You are tagging one Romanian maths exercise (grades 5-8).
Return ONLY valid JSON (no markdown fences) with this exact shape:
{
  "transcription_latex": "full exercise text with LaTeX formulas and Romanian diacritics",
  "choices": ["a) ...", "b) ..."],
  "answer": "letter or text if printed in the image, else null",
  "grade": 5,
  "area": "Aritmetică|Algebră|Geometrie|Funcții|Statistică și probabilități",
  "topic": "short topic in Romanian",
  "type": "multiple_choice|true_false|short_answer|written|multi_part",
  "difficulty": "easy|medium|hard"
}
Rules:
- grade must be one integer from 5 to 8.
- area must be exactly one of the listed values.
- type and difficulty must be exactly one of the listed values.
- Do not include the exercise number or points column.
- Do not invent exercises or answers.
"""


def load_exercises(split_dir: Path, source_stem: str) -> list[tuple[dict, list[Path]]]:
    meta_path = split_dir / source_stem / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    folder = meta_path.parent
    out = []
    for ex in meta["exercises"]:
        images = [folder / img["file"] for img in ex["images"]]
        out.append((ex, images))
    return out


def exercise_image(images: list[Path]) -> Image.Image:
    loaded = [Image.open(p).convert("RGB") for p in images]
    if len(loaded) == 1:
        return loaded[0]
    width = max(im.width for im in loaded)
    height = sum(im.height for im in loaded) + 10 * (len(loaded) - 1)
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    y = 0
    for im in loaded:
        canvas.paste(im, (0, y))
        y += im.height + 10
    return canvas


def validate_parsed(parsed: dict | None) -> list[str]:
    if not isinstance(parsed, dict):
        return ["not a JSON object"]
    problems = []
    grade = parsed.get("grade")
    if grade not in (5, 6, 7, 8):
        problems.append(f"bad grade: {grade!r}")
    areas = {"Aritmetică", "Algebră", "Geometrie", "Funcții", "Statistică și probabilități"}
    if parsed.get("area") not in areas:
        problems.append(f"bad area: {parsed.get('area')!r}")
    types = {"multiple_choice", "true_false", "short_answer", "written", "multi_part"}
    if parsed.get("type") not in types:
        problems.append(f"bad type: {parsed.get('type')!r}")
    if parsed.get("difficulty") not in {"easy", "medium", "hard"}:
        problems.append(f"bad difficulty: {parsed.get('difficulty')!r}")
    if (
        not isinstance(parsed.get("transcription_latex"), str)
        or not parsed["transcription_latex"].strip()
    ):
        problems.append("empty transcription")
    return problems


def run(
    sources: list[str],
    split_dir: Path = Path("out/step0/split"),
    out_dir: Path = Path("out/step0/ai-trial/split-exercises"),
    api_key: str | None = None,
    dry_run: bool = False,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    runs: list[dict] = []
    total_cost = 0.0
    for source_stem in sources:
        exercises = load_exercises(split_dir, source_stem)
        source_dir = out_dir / source_stem
        source_dir.mkdir(exist_ok=True)
        for ex, image_paths in exercises:
            subject = ex["subject"]
            number = ex["number"]
            out_file = source_dir / f"s{subject}-ex-{number:02d}.json"
            run = {
                "source": source_stem,
                "subject": subject,
                "number": number,
                "model": MODEL["id"],
                "output_file": str(out_file),
            }
            if dry_run:
                run["status"] = "dry-run"
                runs.append(run)
                continue
            if out_file.exists():
                existing = json.loads(out_file.read_text(encoding="utf-8"))
                cost = float(existing.get("cost_usd", 0))
                total_cost += cost
                run.update(
                    {
                        "status": "ok (resumed)",
                        "cost_usd": round(cost, 8),
                        "problems": existing.get("problems", []),
                    }
                )
                runs.append(run)
                continue
            if not api_key:
                raise SystemExit(
                    "OpenRouter API key not found. Set OPENROUTER_API_KEY or create "
                    "secrets/openrouter_api_key.txt."
                )
            print(f"Calling {MODEL['id']} on {source_stem} S{subject} ex{number} ...")
            img = exercise_image(image_paths)
            uri = image_data_uri(img)
            try:
                raw = call_openrouter(api_key, MODEL["id"], PROMPT, uri)
            except Exception as exc:
                run.update({"status": f"error: {exc}"})
                runs.append(run)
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
            problems = validate_parsed(parsed)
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
                "problems": problems,
            }
            out_file.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            run.update(
                {
                    "status": "ok",
                    "cost_usd": round(cost, 8),
                    "problems": problems,
                }
            )
            runs.append(run)
            print(f"  ${cost:.5f}  problems={problems}")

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
    parser = argparse.ArgumentParser(description="Split-exercise Haiku trial")
    parser.add_argument("sources", nargs="*", default=["Model_EN_2021"])
    parser.add_argument("--split-dir", type=Path, default=Path("out/step0/split"))
    parser.add_argument("--out", type=Path, default=Path("out/step0/ai-trial/split-exercises"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run(
        args.sources,
        split_dir=args.split_dir,
        out_dir=args.out,
        api_key=None if args.dry_run else get_api_key(),
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
