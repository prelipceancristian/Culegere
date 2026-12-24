import json
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image

from experiments.step0.export import (
    KATEX_DIR,
    ExportExercise,
    export_worksheet,
    math_html,
    worksheet_html,
)


def test_math_html_escapes_text_and_keeps_math():
    out = math_html(r"Rezolvați în $\mathbb{R}$ ecuația $x<5$")
    assert "Rezolvați în" in out
    assert '<span class="math">\\mathbb{R}</span>' in out
    assert "$" not in out


def test_worksheet_html_numbers_exercises():
    ex = ExportExercise(number=1, kind="typed", text=r"$\\frac{1}{2}$")
    html_text = worksheet_html([ex])
    assert "Fișă de lucru" in html_text
    assert ">1.</div>" in html_text
    assert "vendor/katex/katex.min.js" in html_text


@pytest.mark.skipif(
    not (KATEX_DIR / "katex.min.css").exists(),
    reason="KaTeX assets are not present",
)
def test_export_worksheet_synthetic(tmp_path):
    split_dir = tmp_path / "split"
    ex_dir = split_dir / "Fake_Source"
    ex_dir.mkdir(parents=True)
    img = Image.new("RGB", (400, 120), (255, 255, 255))
    img.save(ex_dir / "s1-ex-01.png")
    meta = {
        "source": "Fake_Source.pdf",
        "exercises": [
            {
                "subject": 1,
                "number": 1,
                "images": [{"file": "s1-ex-01.png", "page": 1, "bbox": [0, 0, 400, 120]}],
                "answer": None,
            }
        ],
    }
    (ex_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    out_dir = tmp_path / "export"
    result = export_worksheet(
        split_dir=split_dir,
        out_dir=out_dir,
        picks=[("Fake_Source", 1, 1)],
        typed=[{"text": r"Calculează $\frac{1}{\sqrt{2}}$", "answer": r"$\frac{1}{\sqrt{2}}$"}],
        include_answers=True,
    )
    assert Path(result["worksheet"]).exists()
    assert Path(result["answers"]).exists()
    doc = pdfium.PdfDocument(result["worksheet"])
    text = doc[0].get_textpage().get_text_range()
    assert "Fișă de lucru" in text
    assert "Calculează" in text
    doc.close()
    ans = pdfium.PdfDocument(result["answers"])
    answer_text = ans[0].get_textpage().get_text_range()
    assert "Răspuns lipsă" in answer_text
    assert "Cheie de corectare" in answer_text
    ans.close()
