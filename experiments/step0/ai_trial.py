"""Step 0-C AI trial: send a few sample pages to three models via OpenRouter.

Run:
    OPENROUTER_API_KEY=... uv run python -m experiments.step0.ai_trial
    uv run python -m experiments.step0.ai_trial --dry-run

Dry-run renders the pages and writes prompts.json without calling the API.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import time
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

MODELS = [
    {"id": "google/gemini-3.8-flash", "prompt_per_m": 0.83, "completion_per_m": 4.13},
    {"id": "anthropic/claude-haiku-5.5", "prompt_per_m": 0.10, "completion_per_m": 0.50},
    {"id": "deepseek/deepseek-v4.1-flash", "prompt_per_m": 0.13, "completion_per_m": 0.59},
]

PAGES = [
    ("Model_EN_2021.pdf", 1),  # current-format digital exam
    ("Iasi_EN_2013.pdf", 1),  # old-format scanned
    ("Simulare_CJ_matem_2012.pdf", 1),  # old-format scanned
    ("Simulare_CJ_matem_2012.pdf", 2),  # old-format scanned, second page
]

PROMPT = """You are extracting exercises from one page of a Romanian maths exam for grades 5-8.
Return ONLY valid JSON (no markdown fences) with this shape:
{
  "page_summary": "short description",
  "exercises": [
    {
      "subject": "I|II|III or descriptive section",
      "number": "1, 2, ... or null if not numbered",
      "bbox": {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0},
      "transcription_latex": "full text with LaTeX for formulas, preserving Romanian diacritics",
      "choices": ["a) ...", "b) ..."],
      "answer": "letter or text if printed on the page, else null",
      "grade": "5-8 (Romanian curriculum grade where the topic is taught)",
      "area": "e.g. Algebra, Geometrie, Funcții, Statistică",
      "topic": "specific topic",
      "type": "multiple-choice|short-answer|written|multi-part",
      "difficulty": "easy|medium|hard"
    }
  ]
}
Coordinates are normalized 0..1 with origin at the top-left of the page.
Transcribe fractions and roots accurately. Do not invent exercises.
"""


def render_page_jpeg(pdf_path: Path, page_number: int, scale: float = 1.6) -> Image.Image:
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page = doc[page_number - 1]
        img = page.render(scale=scale).to_pil().convert("RGB")
        page.close()
        return img
    finally:
        doc.close()


def image_data_uri(img: Image.Image) -> str:
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, format="JPEG", quality=88)
    data = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{data}"


def estimate_cost(model: dict, prompt_tokens: int, completion_tokens: int) -> float:
    return (
        prompt_tokens * model["prompt_per_m"] + completion_tokens * model["completion_per_m"]
    ) / 1_000_000


def get_api_key(secrets_dir: Path = Path("secrets")) -> str | None:
    key = os.environ.get("OPENROUTER_API_KEY")
    if key:
        return key.strip()
    key_file = secrets_dir / "openrouter_api_key.txt"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    return None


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


def call_openrouter(api_key: str, model_id: str, prompt: str, data_uri: str) -> dict:
    import urllib.error
    import urllib.request

    payload = {
        "model": model_id,
        "temperature": 0,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "Culegere step 0 AI trial",
        },
        method="POST",
    )
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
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


SOURCE_PREFIX = {
    "Model_EN_2021.pdf": "model-2021",
    "Iasi_EN_2013.pdf": "iasi-2013",
    "Simulare_CJ_matem_2012.pdf": "simulare-2012",
}


def run_trial(
    samples_dir: Path = Path("samples"),
    out_dir: Path = Path("out/step0/ai-trial"),
    dry_run: bool = False,
    api_key: str | None = None,
    models: list[dict] | None = None,
    pages: list[tuple[str, int]] | None = None,
) -> dict:
    models = models or MODELS
    pages = pages or PAGES
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(exist_ok=True)

    rendered = []
    for source, page_number in pages:
        pdf_path = samples_dir / source
        if not pdf_path.exists():
            print(f"Skipping missing sample: {pdf_path}")
            continue
        img = render_page_jpeg(pdf_path, page_number)
        prefix = SOURCE_PREFIX.get(source, Path(source).stem)
        page_path = pages_dir / f"{prefix}-p{page_number}.png"
        img.save(page_path)
        rendered.append((source, page_number, prefix, img))
    if not rendered:
        raise SystemExit("No sample pages available for the AI trial.")

    prompts_record: dict = {"prompt": PROMPT, "runs": []}
    if dry_run:
        for source, page_number, _prefix, _img in rendered:
            for model in models:
                prompts_record["runs"].append(
                    {
                        "model": model["id"],
                        "source": source,
                        "page": page_number,
                        "status": "dry-run",
                        "output_file": None,
                    }
                )
        (out_dir / "prompts.json").write_text(
            json.dumps(prompts_record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Dry run: {len(rendered)} pages, {len(models)} models, no API calls.")
        return prompts_record

    if not api_key:
        raise SystemExit(
            "OpenRouter API key not found. Set OPENROUTER_API_KEY or create "
            "secrets/openrouter_api_key.txt before running the AI trial."
        )

    total_cost = 0.0

    def record_run(run: dict) -> None:
        prompts_record["runs"].append(run)
        prompts_record["total_cost_usd"] = round(total_cost, 8)
        (out_dir / "prompts.json").write_text(
            json.dumps(prompts_record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    for source, page_number, prefix, img in rendered:
        uri = image_data_uri(img)
        for model in models:
            slug = model["id"].replace("/", "_")
            out_file = out_dir / f"{prefix}-p{page_number}-{slug}.json"
            if out_file.exists():
                existing = json.loads(out_file.read_text(encoding="utf-8"))
                cost = float(existing.get("cost_usd", 0))
                total_cost += cost
                record_run(
                    {
                        "model": model["id"],
                        "source": source,
                        "page": page_number,
                        "status": "ok (resumed)",
                        "output_file": out_file.name,
                        "prompt_tokens": existing.get("prompt_tokens", 0),
                        "completion_tokens": existing.get("completion_tokens", 0),
                        "cost_usd": round(cost, 8),
                    }
                )
                continue
            print(f"Calling {model['id']} on {source} p.{page_number} ...")
            try:
                raw = call_openrouter(api_key, model["id"], PROMPT, uri)
            except Exception as exc:
                print(f"  ERROR: {exc}")
                record_run(
                    {
                        "model": model["id"],
                        "source": source,
                        "page": page_number,
                        "status": f"error: {exc}",
                        "output_file": None,
                    }
                )
                continue
            choice = raw.get("choices", [{}])[0]
            content = choice.get("message", {}).get("content", "")
            usage = raw.get("usage", {}) or {}
            ptok = int(usage.get("prompt_tokens", 0))
            ctok = int(usage.get("completion_tokens", 0))
            cost = estimate_cost(model, ptok, ctok)
            total_cost += cost
            parsed = None
            try:
                parsed = json.loads(strip_fences(content))
            except Exception:
                parsed = None
            record = {
                "model": model["id"],
                "source": source,
                "page": page_number,
                "usage": usage,
                "prompt_tokens": ptok,
                "completion_tokens": ctok,
                "cost_usd": round(cost, 8),
                "raw_content": content,
                "parsed": parsed,
            }
            out_file.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            record_run(
                {
                    "model": model["id"],
                    "source": source,
                    "page": page_number,
                    "status": "ok",
                    "output_file": out_file.name,
                    "prompt_tokens": ptok,
                    "completion_tokens": ctok,
                    "cost_usd": round(cost, 8),
                }
            )

    per_model = {}
    for model in models:
        runs = [r for r in prompts_record["runs"] if r["model"] == model["id"]]
        cost = sum(r.get("cost_usd", 0) for r in runs)
        per_model[model["id"]] = {
            "total_cost_usd": round(cost, 8),
            "pages": len(runs),
            "cost_per_page_usd": round(cost / len(runs), 8) if runs else 0,
        }
    summary = {"total_cost_usd": round(total_cost, 8), "per_model": per_model}
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Done. Total cost: ${total_cost:.5f}")
    return prompts_record


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenRouter AI trial on sample pages")
    parser.add_argument("--samples", type=Path, default=Path("samples"))
    parser.add_argument("--out", type=Path, default=Path("out/step0/ai-trial"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--api-key", help="OpenRouter API key (prefer env or secrets file)")
    args = parser.parse_args()
    run_trial(
        samples_dir=args.samples,
        out_dir=args.out,
        dry_run=args.dry_run,
        api_key=args.api_key or get_api_key(),
    )


if __name__ == "__main__":
    main()
