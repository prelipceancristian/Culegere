import json
from pathlib import Path

import pytest

from experiments.step0.ai_trial import (
    MODELS,
    estimate_cost,
    run_trial,
    strip_fences,
)

SAMPLES = Path("samples")
NEEDED = ["Model_EN_2021.pdf", "Iasi_EN_2013.pdf", "Simulare_CJ_matem_2012.pdf"]


def test_estimate_cost():
    gemini = MODELS[0]
    cost = estimate_cost(gemini, 1000, 500)
    assert cost == pytest.approx((1000 * 0.83 + 500 * 4.13) / 1_000_000)


def test_strip_fences():
    assert strip_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_fences('{"a": 1}') == '{"a": 1}'


@pytest.mark.skipif(
    not all((SAMPLES / name).exists() for name in NEEDED),
    reason="sample PDFs are not present",
)
def test_dry_run_writes_prompts(tmp_path):
    result = run_trial(samples_dir=SAMPLES, out_dir=tmp_path, dry_run=True)
    assert len(result["runs"]) == 4 * 3
    assert all(run["status"] == "dry-run" for run in result["runs"])
    saved = json.loads((tmp_path / "prompts.json").read_text(encoding="utf-8"))
    assert saved["prompt"]
    assert (tmp_path / "pages" / "model-2021-p1.png").exists()
    assert (tmp_path / "pages" / "simulare-2012-p2.png").exists()
