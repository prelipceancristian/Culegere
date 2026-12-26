from culegere.transcription import render_transcription, visible_choices


def test_text_commands_and_tabular_render_as_html():
    raw = (
        "La joc \\textbf{\\textit{matematic.}}\n\n"
        "\\begin{tabular}{|c|c|}\n\\hline\n"
        "Mircea & $5\\sqrt{2}$ \\\\\n\\hline\n"
        "Alina & $4\\sqrt{6}$ \\\\\n\\hline\n"
        "\\end{tabular}"
    )
    html = str(render_transcription(raw))
    assert "<strong><em>matematic.</em></strong>" in html
    assert "\\textbf" not in html
    assert "\\begin{tabular}" not in html
    assert '<table class="latex-table">' in html
    assert "<td>Mircea</td><td>$5\\sqrt{2}$</td>" in html
    assert "<td>Alina</td><td>$4\\sqrt{6}$</td>" in html
    assert "&amp;" not in html


def test_bare_math_lines_are_wrapped_for_katex():
    raw = "M_{a} = \\frac{a+b}{2}\n\nAl doilea număr este 11"
    html = str(render_transcription(raw))
    assert "$M_{a} = \\frac{a+b}{2}$" in html
    assert "Al doilea număr este 11" in html


def test_dotfill_and_line_breaks():
    raw = "Aria este \\dotfill $\\text{cm}^2$\\\\ a) Scrie rezultatul."
    html = str(render_transcription(raw))
    assert '<span class="dotfill"></span>' in html
    assert "\\dotfill" not in html
    assert "a) Scrie rezultatul." in html
    assert "\n" in html


def test_existing_math_spans_are_preserved():
    raw = "Calculează $\\frac{1}{2}+\\frac{1}{4}$."
    assert str(render_transcription(raw)) == raw


def test_markdown_table_and_bold_render_as_html():
    raw = (
        "Patru elevi obțin:\n\n"
        "| Mircea | $-3\\sqrt{3}$ |\n"
        "|---|---|\n"
        "| Alina | $-14\\sqrt{3}$ |\n"
        "| Nicolae | $-2\\sqrt{3}$ |\n\n"
        "**(2p) a)** Arată că $a=3$."
    )
    html = str(render_transcription(raw))
    assert '<table class="latex-table">' in html
    assert "<td>Mircea</td><td>$-3\\sqrt{3}$</td>" in html
    assert "<td>Alina</td><td>$-14\\sqrt{3}$</td>" in html
    assert "<td>Nicolae</td><td>$-2\\sqrt{3}$</td>" in html
    assert "|---|" not in html
    assert "| Mircea |" not in html
    assert "<strong>(2p) a)</strong>" in html
    assert "**" not in html


def test_visible_choices_drops_choices_already_in_transcription():
    transcription = (
        "1. Scrieți fiecare dintre mulțimile $A$, $B$, $C$:\n"
        "a. $A=\\{0,1,8,27,64,125\\}$;\n"
        "b. $B=\\{6,12,18,24,30\\}$;\n"
        "c. $C=\\{-30,-25,-20,-15\\}$."
    )
    choices = [
        "a) $A=\\{0,1,8,27,64,125\\}$",
        "b) $B=\\{6,12,18,24,30\\}$",
        "c) $C=\\{-30,-25,-20,-15\\}$",
    ]
    assert visible_choices(choices, transcription) == []


def test_visible_choices_keeps_real_answer_options():
    transcription = "Rezultatul calculului $12^2$ este egal cu:"
    choices = ["a) 144", "b) -144", "c) 81", "d) -63"]
    assert visible_choices(choices, transcription) == choices
