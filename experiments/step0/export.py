"""Export a worksheet PDF (and optional answer key) with KaTeX and Chromium.

Run:
    uv run python -m experiments.step0.export [--split-dir out/step0/split]
        [--out out/step0/export] [--pick SOURCE:SUBJECT:NUMBER ...]
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import sync_playwright

KATEX_DIR = Path(os.environ.get("CULEGERE_KATEX_DIR", Path(__file__).parent / "vendor" / "katex"))

DEFAULT_PICKS = [
    ("Model_EN_2021", 1, 1),
    ("Model_EN_2021", 1, 2),
    ("Model_EN_2021", 2, 1),
    ("IASI_V1_EN_subiect_test antrenament_", 1, 2),
    ("IASI_V1_EN_subiect_test antrenament_", 1, 3),
    ("IASI_V1_EN_subiect_test antrenament_", 3, 1),
    ("IASI_V1_EN_subiect_test antrenament_", 3, 2),
    ("Simulare_Pitesti_2021", 1, 1),
]

TYPED_EXERCISES = [
    {
        "text": (
            r"Calculați valoarea expresiei: "
            r"$\frac{1}{\sqrt{2}} + \frac{\sqrt{8}}{2} - \frac{3}{\sqrt{2}}$."
        ),
        "answer": r"$0$",
    },
    {
        "text": (
            r"Rezolvați în $\mathbb{R}$ ecuația "
            r"$\frac{x+1}{x-2} = 2$, unde $x \neq 2$."
        ),
        "answer": r"$x = 5$",
    },
]


@dataclass
class ExportExercise:
    number: int
    kind: str  # "image" or "typed"
    images: list[Path] = field(default_factory=list)
    text: str = ""
    answer_text: str = ""
    answer_image: Path | None = None
    missing_answer: bool = False


def data_uri(path: Path) -> str:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def math_html(text: str) -> str:
    """Convert text containing $...$ segments into HTML with KaTeX spans."""
    parts = re.split(r"(\$[^$]+\$)", text)
    out = []
    for part in parts:
        if part.startswith("$") and part.endswith("$") and len(part) >= 2:
            inner = html.escape(part[1:-1])
            out.append(f'<span class="math">{inner}</span>')
        else:
            out.append(html.escape(part))
    return "".join(out)


def load_split_index(split_dir: Path) -> dict[tuple[str, int, int], tuple[Path, dict]]:
    """Index split exercises by (source stem, subject, number)."""
    index: dict[tuple[str, int, int], tuple[Path, dict]] = {}
    if not split_dir.exists():
        return index
    for meta_path in sorted(split_dir.glob("*/metadata.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        stem = Path(meta["source"]).stem
        ex_dir = meta_path.parent
        for ex in meta["exercises"]:
            index[(stem, int(ex["subject"]), int(ex["number"]))] = (ex_dir, ex)
    return index


def parse_pick(spec: str) -> tuple[str, int, int]:
    parts = spec.rsplit(":", 2)
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"Invalid pick {spec!r}; use SOURCE:SUBJECT:NUMBER")
    return parts[0], int(parts[1]), int(parts[2])


def build_exercises(
    split_dir: Path,
    picks: list[tuple[str, int, int]] | None = None,
) -> list[ExportExercise]:
    index = load_split_index(split_dir)
    if picks is None:
        picks = [p for p in DEFAULT_PICKS if p in index]
        if len(picks) < 8:
            # fall back to the first eight available exercises for other inputs
            picks = sorted(index.keys())[:8]
    exercises: list[ExportExercise] = []
    for pick in picks:
        if pick not in index:
            raise ValueError(f"Exercise not found in split output: {pick}")
        ex_dir, ex = index[pick]
        images = [ex_dir / img["file"] for img in ex["images"]]
        answer = ex.get("answer")
        answer_image = None
        missing = answer is None
        answer_text = ""
        if answer:
            if answer.get("type") == "letter":
                answer_text = answer["value"]
            elif answer.get("type") == "image":
                answer_image = ex_dir / answer["file"]
        exercises.append(
            ExportExercise(
                number=len(exercises) + 1,
                kind="image",
                images=images,
                answer_text=answer_text,
                answer_image=answer_image,
                missing_answer=missing,
            )
        )
    return exercises


def add_typed(exercises: list[ExportExercise], typed: list[dict] | None = None) -> None:
    for item in typed if typed is not None else TYPED_EXERCISES:
        exercises.append(
            ExportExercise(
                number=len(exercises) + 1,
                kind="typed",
                text=item["text"],
                answer_text=item.get("answer", ""),
                missing_answer=not bool(item.get("answer")),
            )
        )


BASE_CSS = """
@page { size: A4; margin: 16mm 14mm 16mm 14mm; }
body { font-family: "DejaVu Sans", Arial, sans-serif; font-size: 11.5pt; color: #111; }
h1 { font-size: 18pt; margin: 0 0 4pt 0; }
.subtitle { font-size: 10pt; color: #444; margin-bottom: 10pt; }
.name-line { margin: 12pt 0 18pt 0; font-size: 11pt; }
.exercise { break-inside: avoid; page-break-inside: avoid; margin-bottom: 14pt; }
.exercise .content { display: flex; gap: 8pt; align-items: flex-start; }
.exercise .num { font-weight: bold; min-width: 22pt; }
.exercise .body { flex: 1; }
.exercise img { display: block; max-width: 100%; height: auto; margin-top: 2pt; }
.exercise img + img { margin-top: 4pt; }
.typed-text { line-height: 1.45; }
.answer-key h1 { margin-bottom: 12pt; }
.answer-item { break-inside: avoid; page-break-inside: avoid; margin-bottom: 10pt;
  display: flex; gap: 8pt; }
.answer-item .num { font-weight: bold; min-width: 22pt; }
.answer-item img { display: block; max-width: 150mm; height: auto; margin-top: 4pt; }
.missing { color: #a00; font-style: italic; }
.math { white-space: nowrap; }
.answers-table { width: 100%; border-collapse: collapse; margin-bottom: 14pt; }
.answers-table td { border: 1px solid #999; padding: 4pt 8pt; }
"""


def exercise_html(ex: ExportExercise) -> str:
    if ex.kind == "image":
        body = "".join(f'<img src="{data_uri(p)}" alt="Exercițiul {ex.number}">' for p in ex.images)
    else:
        body = f'<div class="typed-text">{math_html(ex.text)}</div>'
    return (
        f'<div class="exercise"><div class="content">'
        f'<div class="num">{ex.number}.</div><div class="body">{body}</div>'
        f"</div></div>"
    )


def worksheet_html(exercises: list[ExportExercise], title: str = "Fișă de lucru") -> str:
    items = "\n".join(exercise_html(ex) for ex in exercises)
    return f"""<!DOCTYPE html>
<html lang="ro"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="vendor/katex/katex.min.css">
<style>{BASE_CSS}</style></head>
<body>
<h1>{html.escape(title)}</h1>
<div class="subtitle">Matematică — exerciții selectate din culegere</div>
<div class="name-line">Nume: ______________ &nbsp;&nbsp; Data: ____________</div>
{items}
<script src="vendor/katex/katex.min.js"></script>
<script>
document.querySelectorAll(".math").forEach(function (el) {{
  katex.render(el.textContent, el, {{throwOnError: false}});
}});
window.__mathReady = true;
</script>
</body></html>"""


def answer_key_html(exercises: list[ExportExercise], title: str = "Cheie de corectare") -> str:
    items = []
    for ex in exercises:
        if ex.missing_answer:
            body = '<span class="missing">Răspuns lipsă (nu există cheie)</span>'
        elif ex.answer_image is not None:
            body = f'<img src="{data_uri(ex.answer_image)}" alt="Răspunsul {ex.number}">'
        elif ex.answer_text:
            body = math_html(ex.answer_text)
        else:
            body = '<span class="missing">Răspuns lipsă (nu există cheie)</span>'
        items.append(
            f'<div class="answer-item"><div class="num">{ex.number}.</div>'
            f'<div class="body">{body}</div></div>'
        )
    return f"""<!DOCTYPE html>
<html lang="ro"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="vendor/katex/katex.min.css">
<style>{BASE_CSS}</style></head>
<body class="answer-key">
<h1>{html.escape(title)}</h1>
<div class="subtitle">Fișă de lucru — răspunsuri</div>
{"".join(items)}
<script src="vendor/katex/katex.min.js"></script>
<script>
document.querySelectorAll(".math").forEach(function (el) {{
  katex.render(el.textContent, el, {{throwOnError: false}});
}});
window.__mathReady = true;
</script>
</body></html>"""


def render_html_to_pdf(html_text: str, out_pdf: Path) -> None:
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        build = Path(tmp)
        if not (KATEX_DIR / "katex.min.css").exists():
            raise RuntimeError(
                "KaTeX assets not found. Set CULEGERE_KATEX_DIR to a KaTeX dist directory."
            )
        vendor_dst = build / "vendor" / "katex"
        shutil.copytree(KATEX_DIR, vendor_dst)
        html_path = build / "document.html"
        html_path.write_text(html_text, encoding="utf-8")
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--allow-file-access-from-files"])
            page = browser.new_page()

            def handle(route):
                url = route.request.url
                if url.startswith(("file:", "data:", "about:")):
                    route.continue_()
                else:
                    route.abort()

            page.route("**/*", handle)
            page.goto(html_path.resolve().as_uri())
            page.wait_for_function("window.__mathReady === true")
            page.pdf(path=str(out_pdf), format="A4", print_background=True)
            browser.close()


def export_worksheet(
    split_dir: Path = Path("out/step0/split"),
    out_dir: Path = Path("out/step0/export"),
    picks: list[tuple[str, int, int]] | None = None,
    typed: list[dict] | None = TYPED_EXERCISES,
    include_answers: bool = True,
) -> dict:
    exercises = build_exercises(split_dir, picks)
    add_typed(exercises, typed)
    out_dir.mkdir(parents=True, exist_ok=True)
    worksheet = out_dir / "worksheet.pdf"
    render_html_to_pdf(worksheet_html(exercises), worksheet)
    result = {"worksheet": str(worksheet), "exercises": len(exercises)}
    if include_answers:
        answers = out_dir / "worksheet-answers.pdf"
        render_html_to_pdf(answer_key_html(exercises), answers)
        result["answers"] = str(answers)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Export worksheet PDF from split exercises")
    parser.add_argument("--split-dir", type=Path, default=Path("out/step0/split"))
    parser.add_argument("--out", type=Path, default=Path("out/step0/export"))
    parser.add_argument("--pick", action="append", type=parse_pick)
    parser.add_argument("--no-answers", action="store_true")
    args = parser.parse_args()
    result = export_worksheet(
        args.split_dir,
        args.out,
        picks=args.pick if args.pick else None,
        include_answers=not args.no_answers,
    )
    print(f"Wrote {result['worksheet']} ({result['exercises']} exercises)")
    if "answers" in result:
        print(f"Wrote {result['answers']}")


if __name__ == "__main__":
    main()
