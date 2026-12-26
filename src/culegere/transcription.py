"""Render AI transcriptions (LaTeX-ish text) to safe HTML.

KaTeX (loaded globally in ``base.html``) renders math delimited by ``$...$``,
``$$...$$``, ``\\(...\\)`` and ``\\[...\\]``. AI transcriptions sometimes also
contain text-mode LaTeX outside math (``\\textbf``, ``\\textit``, ``\\text``,
``tabular`` environments) or bare math without delimiters. This module converts
those deterministically to HTML and wraps bare math in ``$...$`` so KaTeX can
render it.
"""

from __future__ import annotations

import html
import itertools
import re
import unicodedata

from markupsafe import Markup

_PLACEHOLDER_COUNTER = itertools.count()

_MATH_SPAN_DELIMITERS = (("$$", "$$"), ("\\[", "\\]"), ("\\(", "\\)"), ("$", "$"))

_TABULAR_RE = re.compile(
    r"\\begin\{tabular\}(?:\{[^}]*\})?(.*?)\\end\{tabular\}",
    re.DOTALL,
)

_MD_TABLE_RE = re.compile(
    r"(?m)^[ \t]*\|.*\|[ \t]*\n"
    r"[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)+\|?[ \t]*\n"
    r"(?:[ \t]*\|.*\|[ \t]*(?:\n|$))*"
)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")

# Commands that only make sense in math mode; a line containing one of these
# outside math delimiters is treated as bare math and wrapped for KaTeX.
_BARE_MATH_RE = re.compile(
    r"\\(?:"
    r"frac|dfrac|tfrac|sqrt|cdot|times|div|pm|mp|quad|qquad|"
    r"Rightarrow|rightarrow|leftarrow|Leftrightarrow|le|leq|ge|geq|neq|"
    r"approx|equiv|alpha|beta|gamma|delta|epsilon|theta|lambda|mu|pi|rho|"
    r"sigma|tau|phi|omega|Delta|Sigma|Omega|sum|prod|int|lim|log|ln|sin|cos|"
    r"tan|cot|arcsin|arccos|arctan|overline|underline|vec|angle|triangle|"
    r"circ|degree|"
    r"begin\{(?:cases|array|matrix|pmatrix|bmatrix)\}|"
    r"[,;!]"
    r")"
)
_BARE_SCRIPT_RE = re.compile(r"[_^]\{")

_LINE_BREAK_RE = re.compile(r"[ \t]*\\\\[ \t]*")
_HLINE_RE = re.compile(r"\\hline\b")
_CELL_SPLIT_RE = re.compile(r"(?<!\\)&")


def _math_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(text):
        matched = False
        for opener, closer in _MATH_SPAN_DELIMITERS:
            if text.startswith(opener, index):
                end = text.find(closer, index + len(opener))
                if end != -1:
                    spans.append((index, end + len(closer)))
                    index = end + len(closer)
                    matched = True
                    break
        if not matched:
            index += 1
    return spans


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _replace_command(text: str, name: str, render) -> str:
    """Replace ``\\name{...}`` (balanced braces) using ``render(inner)``."""
    token = "\\" + name
    out: list[str] = []
    index = 0
    while True:
        found = text.find(token, index)
        if found == -1:
            out.append(text[index:])
            break
        after_name = found + len(token)
        if after_name < len(text) and text[after_name].isalpha():
            out.append(text[index:after_name])
            index = after_name
            continue
        cursor = after_name
        while cursor < len(text) and text[cursor] in " \t":
            cursor += 1
        if cursor >= len(text) or text[cursor] != "{":
            out.append(text[index:after_name])
            index = after_name
            continue
        depth = 0
        end = cursor
        while end < len(text):
            char = text[end]
            if char == "\\" and end + 1 < len(text):
                end += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    break
            end += 1
        if end >= len(text):
            out.append(text[index:])
            break
        inner = text[cursor + 1 : end]
        out.append(text[index:found])
        out.append(render(inner))
        index = end + 1
    return "".join(out)


def _render_tabular(body: str) -> str:
    body = _HLINE_RE.sub("", body)
    rows: list[str] = []
    for raw_row in re.split(r"\\\\", body):
        row = raw_row.strip()
        if not row:
            continue
        cells = [cell.strip() for cell in _CELL_SPLIT_RE.split(row)]
        rendered = "".join(f"<td>{_render_rich(cell)}</td>" for cell in cells)
        rows.append(f"<tr>{rendered}</tr>")
    return f'<table class="latex-table"><tbody>{"".join(rows)}</tbody></table>'


def _split_md_row(line: str) -> list[str]:
    row = line.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    spans = _math_spans(row)
    cells: list[str] = []
    start = 0
    for index, char in enumerate(row):
        if char != "|":
            continue
        if any(begin <= index < end for begin, end in spans):
            continue
        cells.append(row[start:index].strip())
        start = index + 1
    cells.append(row[start:].strip())
    return cells


def _render_markdown_table(block: str) -> str:
    lines = [line for line in block.splitlines() if line.strip()]
    rows: list[str] = []
    for line in lines:
        if re.fullmatch(
            r"[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)+\|?[ \t]*", line
        ):
            continue
        cells = _split_md_row(line)
        rendered = "".join(f"<td>{_render_rich(cell)}</td>" for cell in cells)
        rows.append(f"<tr>{rendered}</tr>")
    return f'<table class="latex-table"><tbody>{"".join(rows)}</tbody></table>\n'


def _render_text_commands(line: str, stash) -> str:
    text = _replace_command(
        line, "textbf", lambda inner: stash(f"<strong>{_render_rich(inner)}</strong>")
    )
    text = _replace_command(text, "textit", lambda inner: stash(f"<em>{_render_rich(inner)}</em>"))
    text = _replace_command(text, "emph", lambda inner: stash(f"<em>{_render_rich(inner)}</em>"))
    text = _replace_command(text, "text", lambda inner: stash(_render_rich(inner)))
    text = _BOLD_RE.sub(
        lambda match: stash(f"<strong>{_render_rich(match.group(1))}</strong>"), text
    )
    text = text.replace("\\dotfill", stash('<span class="dotfill"></span>'))
    text = _LINE_BREAK_RE.sub("\n", text)
    text = text.replace("\\%", "%")
    return _escape(text)


def _placeholder_stash():
    placeholders: list[str] = []
    prefix = f"\x00{next(_PLACEHOLDER_COUNTER)}_"

    def stash(piece: str) -> str:
        placeholders.append(piece)
        return f"{prefix}{len(placeholders) - 1}\x00"

    return stash, placeholders, prefix


def _restore(text: str, placeholders: list[str], prefix: str) -> str:
    for index, piece in enumerate(placeholders):
        text = text.replace(f"{prefix}{index}\x00", piece)
    return text


def _render_plain(segment: str) -> str:
    stash, placeholders, prefix = _placeholder_stash()
    text = _TABULAR_RE.sub(lambda match: stash(_render_tabular(match.group(1))), segment)
    lines: list[str] = []
    for line in text.split("\n"):
        if "\x00" in line:
            lines.append(_render_text_commands(line, stash))
        elif _BARE_MATH_RE.search(line) or _BARE_SCRIPT_RE.search(line):
            lines.append("$" + _escape(line) + "$")
        else:
            lines.append(_render_text_commands(line, stash))
    return _restore("\n".join(lines), placeholders, prefix)


def _render_rich(raw: str) -> str:
    stash, placeholders, prefix = _placeholder_stash()
    # Tabular environments and markdown tables may contain math spans, so
    # extract them before splitting the remaining text into math/non-math.
    text = _TABULAR_RE.sub(lambda match: stash(_render_tabular(match.group(1))), raw)
    text = _MD_TABLE_RE.sub(lambda match: stash(_render_markdown_table(match.group(0))), text)
    parts: list[str] = []
    cursor = 0
    for start, end in _math_spans(text):
        parts.append(_render_plain(text[cursor:start]))
        parts.append(_escape(text[start:end]))
        cursor = end
    parts.append(_render_plain(text[cursor:]))
    return _restore("".join(parts), placeholders, prefix)


def render_transcription(text: str | None) -> Markup:
    """Return safe HTML for a transcription, ready for KaTeX auto-render."""
    if not text:
        return Markup("")
    return Markup(_render_rich(text))


def _normalize_for_compare(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\(\s*\d+\s*p\s*\)", "", text)
    text = re.sub(r"\\[a-zA-Z]+", "", text)
    text = re.sub(r"[^0-9A-Za-zăâîșțĂÂÎȘȚ]+", "", text)
    return text.lower()


def visible_choices(choices: list[str] | None, transcription: str | None) -> list[str]:
    """Drop choices that are already written inside the transcription.

    AI transcriptions often include the sub-points (a, b, c) verbatim, while
    ``choices_json`` stores the same sub-points; rendering both duplicates them
    on the sheet. If every choice is already present in the transcription,
    return an empty list; otherwise keep the choices as they are.
    """
    if not choices:
        return []
    cleaned = [choice for choice in choices if isinstance(choice, str) and choice.strip()]
    if not cleaned:
        return []
    if not transcription:
        return cleaned
    normalized = _normalize_for_compare(transcription)
    if normalized and all(_normalize_for_compare(choice) in normalized for choice in cleaned):
        return []
    return cleaned
