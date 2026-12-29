"""Markdown rendering helpers shared by the Desktop workbench.

The renderer prefers the open-source ``markdown`` package (Python-Markdown)
with the ``extra`` and ``sane_lists`` extensions.  A small dependency-free
fallback keeps the reader usable in minimal environments where the optional
package is not installed yet.
"""

from __future__ import annotations

import html
import re
from typing import Any, Mapping

_FENCE_RE = re.compile(r"^```")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_UL_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_OL_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:-]+\|[\s|:-]*$")


def _table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _fallback_inline(text: str) -> str:
    escaped = html.escape(text)
    escaped = _INLINE_CODE_RE.sub(r"<code>\1</code>", escaped)
    escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC_RE.sub(r"<em>\1</em>", escaped)
    escaped = _LINK_RE.sub(r'<a href="\2">\1</a>', escaped)
    return escaped


def _fallback_markdown(text: str) -> str:
    """Minimal Markdown subset used only when Python-Markdown is unavailable."""
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[str] = []
    paragraph: list[str] = []
    list_items: list[str] = []
    list_tag = ""
    in_code = False
    code_lines: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(
                "<p>" + "<br>\n".join(_fallback_inline(line) for line in paragraph) + "</p>"
            )
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if list_items:
            blocks.append(
                f"<{list_tag}>"
                + "".join(f"<li>{_fallback_inline(item)}</li>" for item in list_items)
                + f"</{list_tag}>"
            )
            list_items.clear()
            list_tag = ""

    for index, line in enumerate(lines):
        if _FENCE_RE.match(line.strip()):
            flush_paragraph()
            flush_list()
            if in_code:
                blocks.append(
                    "<pre><code>" + html.escape("\n".join(code_lines)) + "</code></pre>"
                )
                code_lines.clear()
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            flush_list()
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            flush_paragraph()
            flush_list()
            level = len(heading.group(1))
            blocks.append(
                f"<h{level}>{_fallback_inline(heading.group(2))}</h{level}>"
            )
            continue
        if stripped.startswith(">"):
            flush_paragraph()
            flush_list()
            blocks.append(
                "<blockquote>"
                + _fallback_inline(stripped.lstrip("> ").strip())
                + "</blockquote>"
            )
            continue
        if (
            "|" in stripped
            and index + 1 < len(lines)
            and _TABLE_SEP_RE.match(lines[index + 1])
        ):
            flush_paragraph()
            flush_list()
            headers = _table_cells(stripped)
            header_html = "".join(
                f"<th>{_fallback_inline(cell)}</th>" for cell in headers
            )
            rows: list[str] = []
            cursor = index + 2
            while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
                rows.append(
                    "<tr>"
                    + "".join(
                        f"<td>{_fallback_inline(cell)}</td>"
                        for cell in _table_cells(lines[cursor])
                    )
                    + "</tr>"
                )
                cursor += 1
            blocks.append(
                "<table><thead><tr>" + header_html + "</tr></thead><tbody>"
                + "".join(rows)
                + "</tbody></table>"
            )
            index = cursor - 1
            continue
        unordered = _UL_RE.match(line)
        ordered = _OL_RE.match(line)
        if unordered or ordered:
            flush_paragraph()
            tag = "ul" if unordered else "ol"
            if list_tag and list_tag != tag:
                flush_list()
            list_tag = tag
            list_items.append((unordered or ordered).group(1))  # type: ignore[union-attr]
            continue
        paragraph.append(stripped)
    if in_code:
        blocks.append("<pre><code>" + html.escape("\n".join(code_lines)) + "</code></pre>")
    flush_paragraph()
    flush_list()
    return "\n".join(blocks)


def render_markdown(text: str) -> str:
    """Render Markdown source to an HTML fragment."""
    source = str(text or "")
    if not source.strip():
        return ""
    try:
        import markdown as _markdown  # type: ignore[import-not-found]
    except ImportError:
        return _fallback_markdown(source)
    return _markdown.markdown(
        source,
        extensions=["extra", "sane_lists"],
        output_format="html5",
    )


def markdown_document_html(
    body: str,
    palette: Mapping[str, Any] | None = None,
) -> str:
    """Wrap a rendered Markdown fragment in a themed HTML document."""
    if palette is None:
        from .theme import M3 as palette  # local import avoids a cycle
    ink = palette.get("workspace_ink", palette.get("on_surface", "#2C2C2C"))
    muted = palette.get("workspace_muted", palette.get("on_surface_variant", "#6B6B6B"))
    border = palette.get("workspace_border", palette.get("outline_variant", "#E2E2E2"))
    subtle = palette.get("workspace_subtle", palette.get("surface_container", "#EFEFEF"))
    accent = palette.get("primary", "#0061A4")
    from .theme import current_families, current_scale

    families = ", ".join(f'"{name}"' for name in current_families())
    scale = current_scale()

    def px(base: int) -> str:
        return f"{max(1, int(round(base * scale)))}px"

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
body {{
    color: {ink};
    font-family: {families};
    font-size: {px(13)};
    line-height: 1.55;
    margin: 0;
    padding: 0;
}}
h1 {{ font-size: {px(20)}; font-weight: 600; margin: 4px 0 10px 0; }}
h2 {{ font-size: {px(17)}; font-weight: 600; margin: 16px 0 8px 0; }}
h3 {{ font-size: {px(15)}; font-weight: 600; margin: 14px 0 6px 0; }}
h4, h5, h6 {{ font-size: {px(13)}; font-weight: 600; margin: 12px 0 4px 0; }}
p {{ margin: 0 0 8px 0; }}
a {{ color: {accent}; text-decoration: none; }}
ul, ol {{ margin: 0 0 8px 0; padding-left: 22px; }}
li {{ margin: 2px 0; }}
code {{
    background-color: {subtle};
    color: {ink};
    font-family: "Consolas", "Menlo", monospace;
    font-size: {px(12)};
    padding: 1px 4px;
}}
pre {{
    background-color: {subtle};
    border: 1px solid {border};
    padding: 8px 10px;
    margin: 8px 0;
    white-space: pre-wrap;
}}
pre code {{ background-color: transparent; padding: 0; }}
blockquote {{
    border-left: 3px solid {border};
    color: {muted};
    margin: 8px 0;
    padding: 2px 0 2px 10px;
}}
table {{ border-collapse: collapse; margin: 8px 0; }}
th, td {{ border: 1px solid {border}; padding: 4px 8px; }}
th {{ background-color: {subtle}; font-weight: 600; }}
hr {{ border: none; border-top: 1px solid {border}; margin: 12px 0; }}
img {{ max-width: 100%; }}
</style>
</head>
<body>
{body}
</body>
</html>"""


__all__ = ["markdown_document_html", "render_markdown"]
