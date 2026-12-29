"""Markdown rendering helpers shared by the Desktop workbench.

The chat feed uses :func:`render_markdown` / :func:`markdown_document_html`
(Python-Markdown with a dependency-free fallback).  The Markdown document
reader uses :func:`render_rich_markdown`, which builds a full themed HTML
document with GFM tables/task lists, footnotes, Pygments code highlighting,
KaTeX math, Mermaid diagrams, outline navigation and copy buttons.
"""

from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from pathlib import Path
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
_SLUG_CLEAN_RE = re.compile(r"[^\w\u4e00-\u9fff-]+", re.UNICODE)

_ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "markdown"
_VENDOR_DIR = _ASSETS_DIR / "vendor"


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
    """Render Markdown source to an HTML fragment for the chat feed."""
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
    font-size: {px(14)};
    line-height: 1.68;
    margin: 0;
    padding: 0 {px(4)} {px(12)} {px(4)};
}}
h1 {{ font-size: {px(21)}; font-weight: 700; margin: {px(6)} 0 {px(12)} 0; border-bottom: 1px solid {border}; padding-bottom: {px(6)}; }}
h2 {{ font-size: {px(18)}; font-weight: 700; margin: {px(18)} 0 {px(8)} 0; }}
h3 {{ font-size: {px(15)}; font-weight: 650; margin: {px(15)} 0 {px(6)} 0; }}
h4, h5, h6 {{ font-size: {px(14)}; font-weight: 650; margin: {px(12)} 0 {px(4)} 0; }}
p {{ margin: 0 0 {px(9)} 0; }}
a {{ color: {accent}; text-decoration: none; }}
ul, ol {{ margin: 0 0 {px(9)} 0; padding-left: {px(22)}; }}
li {{ margin: {px(3)} 0; }}
code {{
    background-color: {subtle};
    color: {ink};
    font-family: "Consolas", "Menlo", monospace;
    font-size: {px(13)};
    padding: 1px {px(4)};
}}
pre {{
    background-color: {subtle};
    border: 1px solid {border};
    border-radius: {px(6)};
    padding: {px(9)} {px(11)};
    margin: {px(9)} 0;
    white-space: pre-wrap;
}}
pre code {{ background-color: transparent; padding: 0; }}
blockquote {{
    border-left: {px(3)} solid {accent};
    background-color: {subtle};
    color: {ink};
    margin: {px(9)} 0;
    padding: {px(4)} {px(10)};
}}
table {{ border-collapse: collapse; margin: {px(9)} 0; }}
th, td {{ border: 1px solid {border}; padding: {px(5)} {px(8)}; }}
th {{ background-color: {subtle}; font-weight: 600; }}
hr {{ border: none; border-top: 1px solid {border}; margin: {px(14)} 0; }}
img {{ max-width: 100%; }}
</style>
</head>
<body>
{body}
</body>
</html>"""


# ── Rich Markdown viewer (markdown-it-py + Pygments + KaTeX + Mermaid) ─────


def _escape(value: object) -> str:
    return html.escape(str(value or ""))


def _slugify(text: str) -> str:
    slug = _SLUG_CLEAN_RE.sub("-", str(text or "").strip().lower()).strip("-")
    return slug or "section"


def _inline_plain_text(token: Any) -> str:
    if token is None:
        return ""
    parts: list[str] = []
    for child in getattr(token, "children", None) or []:
        if child.type in ("text", "code_inline", "math_inline", "math_inline_double"):
            parts.append(str(child.content or ""))
        elif child.type == "softbreak" or child.type == "hardbreak":
            parts.append(" ")
        elif child.type == "image":
            alt = ""
            for sub in child.children or []:
                alt += str(sub.content or "")
            parts.append(alt)
    if not parts and token.content:
        parts.append(str(token.content))
    return " ".join("".join(parts).split())


def _collect_headings(tokens: list[Any]) -> list[dict[str, Any]]:
    toc: list[dict[str, Any]] = []
    used: dict[str, int] = {}
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or token.tag not in ("h1", "h2", "h3", "h4", "h5", "h6"):
            continue
        inline = tokens[index + 1] if index + 1 < len(tokens) else None
        text = _inline_plain_text(inline)
        if not text:
            continue
        base = _slugify(text)
        count = used.get(base, 0) + 1
        used[base] = count
        slug = base if count == 1 else f"{base}-{count}"
        token.attrSet("id", slug)
        toc.append({"level": int(token.tag[1]), "id": slug, "text": text})
    return toc


def _highlight_code(code: str, lang: str) -> str:
    try:
        from pygments import highlight as pygments_highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import TextLexer, get_lexer_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        return _escape(code)
    language = str(lang or "").strip().lower()
    try:
        if language:
            lexer = get_lexer_by_name(language, stripnl=False, ensurenl=True)
        else:
            lexer = TextLexer(stripnl=False, ensurenl=True)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=True)
    try:
        return pygments_highlight(
            code, lexer, HtmlFormatter(nowrap=True, classprefix="")
        )
    except Exception:  # noqa: BLE001 - never fail rendering on highlighting
        return _escape(code)


@lru_cache(maxsize=4)
def _pygments_theme_css(theme: str) -> str:
    try:
        from pygments.formatters import HtmlFormatter
    except ImportError:
        return ""
    style = "github-dark" if theme == "dark" else "friendly"
    scope = f"body.theme-{theme} .hl"
    css = HtmlFormatter(style=style).get_style_defs(".hl")
    css = css.replace(".hl", scope)
    css += f"\n{scope} {{ background: transparent !important; }}\n"
    return css


def _code_card(
    code: str,
    lang: str,
    *,
    interactive: bool,
    labels: Mapping[str, str],
    extra_attrs: str = "",
) -> str:
    language = str(lang or "").strip().lower()
    display = (language or labels.get("code") or "Code").upper()
    highlighted = _highlight_code(code, language)
    code_class = f"hl language-{_escape(language)}" if language else "hl"
    header = ""
    if interactive:
        header = (
            '<div class="code-head">'
            f'<span class="code-lang">{_escape(display)}</span>'
            '<button class="copy-btn" type="button">'
            f'{_escape(labels.get("copy") or "Copy")}</button>'
            "</div>"
        )
    return (
        f'<div class="code-card"{extra_attrs}>'
        f"{header}"
        f'<pre><code class="{code_class}">{highlighted}</code></pre>'
        "</div>\n"
    )


def _diagram_card(code: str, labels: Mapping[str, str]) -> str:
    return (
        '<div class="diagram-card">'
        '<div class="diagram-head">'
        '<span class="diagram-label">Mermaid</span>'
        f'<button class="copy-btn" type="button" '
        f'data-copy-text="{html.escape(code, quote=True)}">'
        f'{_escape(labels.get("copy") or "Copy")}</button>'
        "</div>"
        f'<div class="diagram-body"><div class="mermaid">{_escape(code)}</div></div>'
        "</div>\n"
    )


def _render_fence_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    token = tokens[idx]
    info = str(token.info or "").strip()
    lang = info.split()[0].lower() if info else ""
    code = str(token.content or "")
    labels = env.get("labels") or {}
    interactive = bool(env.get("interactive", True))
    if lang == "mermaid" and interactive:
        env["has_mermaid"] = True
        return _diagram_card(code, labels)
    if lang in ("math", "katex", "latex") and interactive:
        env["has_math"] = True
        return f'<div class="math-block">{_escape(code.strip())}</div>\n'
    return _code_card(code, lang, interactive=interactive, labels=labels)


def _render_code_block_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    token = tokens[idx]
    return _code_card(
        str(token.content or ""),
        "",
        interactive=bool(env.get("interactive", True)),
        labels=env.get("labels") or {},
    )


def _render_math_inline_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    token = tokens[idx]
    content = str(token.content or "")
    if bool(env.get("interactive", True)):
        env["has_math"] = True
        return f'<span class="math-inline">{_escape(content)}</span>'
    return f"<code>{_escape(content)}</code>"


def _render_math_block_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    token = tokens[idx]
    content = str(token.content or "").strip()
    if bool(env.get("interactive", True)):
        env["has_math"] = True
        return f'<div class="math-block">{_escape(content)}</div>\n'
    return f"<pre><code>{_escape(content)}</code></pre>\n"


def _configure_markdown_parser(md: Any) -> Any:
    from mdit_py_plugins.deflist import deflist_plugin
    from mdit_py_plugins.dollarmath import dollarmath_plugin
    from mdit_py_plugins.field_list import fieldlist_plugin
    from mdit_py_plugins.footnote import footnote_plugin
    from mdit_py_plugins.front_matter import front_matter_plugin
    from mdit_py_plugins.tasklists import tasklists_plugin

    md.enable(["table", "strikethrough"])
    md.use(tasklists_plugin, enabled=True)
    md.use(footnote_plugin)
    md.use(deflist_plugin)
    md.use(fieldlist_plugin)
    md.use(front_matter_plugin)
    md.use(dollarmath_plugin, double_inline=True)
    md.add_render_rule("front_matter", lambda self, tokens, idx, options, env: "")
    return md


@lru_cache(maxsize=1)
def _rich_markdown_parser() -> Any:
    from markdown_it import MarkdownIt

    md = MarkdownIt(
        "commonmark",
        {
            "html": False,
            "linkify": True,
            "typographer": True,
            "breaks": False,
        },
    )
    _configure_markdown_parser(md)
    md.add_render_rule("fence", _render_fence_rule)
    md.add_render_rule("code_block", _render_code_block_rule)
    md.add_render_rule("math_inline", _render_math_inline_rule)
    md.add_render_rule("math_inline_double", _render_math_inline_rule)
    md.add_render_rule("math_block", _render_math_block_rule)
    return md


# ── Chat message Markdown (QTextBrowser-friendly rich HTML) ────────────────

_TASK_INPUT_RE = re.compile(r'<input[^>]*type="checkbox"[^>]*>', re.IGNORECASE)


def _px(base: int, scale: float) -> int:
    return max(9, int(round(base * float(scale or 1.0))))


def _highlight_code_inline(code: str, lang: str, *, style: str) -> str:
    try:
        from pygments import highlight as pygments_highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import TextLexer, get_lexer_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        return _escape(code)
    language = str(lang or "").strip().lower()
    try:
        lexer = (
            get_lexer_by_name(language, stripnl=False, ensurenl=True)
            if language
            else TextLexer(stripnl=False, ensurenl=True)
        )
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=True)
    try:
        return pygments_highlight(
            code,
            lexer,
            HtmlFormatter(noclasses=True, nowrap=True, style=style),
        )
    except Exception:  # noqa: BLE001
        return _escape(code)


def _chat_palette(env: Mapping[str, Any]) -> dict[str, str]:
    palette = env.get("palette") or {}
    if not palette:
        from .theme import M3 as palette  # local import avoids a cycle
    dark = str(env.get("theme") or "").lower() == "dark"
    if dark:
        code_bg, code_border, code_ink, code_label = (
            "#11161d",
            "#2a323d",
            "#e6edf3",
            "#9aa7b8",
        )
    else:
        code_bg, code_border, code_ink, code_label = (
            "#f7f8fa",
            "#dfe4ea",
            "#2c2c2c",
            "#5f6b7a",
        )
    return {
        "ink": str(palette.get("workspace_ink", palette.get("on_surface", "#2c2c2c"))),
        "muted": str(
            palette.get("workspace_muted", palette.get("on_surface_variant", "#6b6b6b"))
        ),
        "subtle": str(
            palette.get("workspace_subtle", palette.get("surface_container", "#f2f3f5"))
        ),
        "border": str(
            palette.get("workspace_border", palette.get("outline_variant", "#e2e2e2"))
        ),
        "accent": str(palette.get("primary", "#2f5fc4")),
        "accent_soft": str(
            palette.get("workspace_accent_soft", palette.get("primary_container", "#e7edfd"))
        ),
        "success": str(palette.get("success", "#2e7d32")),
        "code_bg": code_bg,
        "code_border": code_border,
        "code_ink": code_ink,
        "code_label": code_label,
    }


def _chat_code_block(
    code: str,
    lang: str,
    *,
    env: Mapping[str, Any],
    label: str = "",
) -> str:
    colors = _chat_palette(env)
    scale = float(env.get("scale") or 1.0)
    dark = str(env.get("theme") or "").lower() == "dark"
    style = "github-dark" if dark else "friendly"
    highlighted = _highlight_code_inline(code, lang, style=style)
    header = ""
    display = (lang or label or "").strip()
    if display:
        header = (
            f'<p style="margin: {_px(8, scale)}px 0 {_px(3, scale)}px 0; '
            f'color: {colors["code_label"]}; font-size: {_px(10, scale)}px; '
            f'font-weight: 600; letter-spacing: 1px;">{_escape(display.upper())}</p>'
        )
    # QTextBrowser does not apply the <pre> color to text nodes that are not
    # wrapped in a styled span (plain identifiers rendered invisible on the
    # code background). Wrap Pygments' output in an outer colored span so
    # every token keeps the code ink color.
    pre = (
        f'<pre style="margin: 0 0 {_px(10, scale)}px 0; padding: {_px(8, scale)}px {_px(10, scale)}px; '
        f"background-color: {colors['code_bg']}; color: {colors['code_ink']}; "
        f"border: 1px solid {colors['code_border']}; "
        f"font-family: 'Consolas', 'Cascadia Code', 'Courier New', monospace; "
        f'font-size: {_px(12, scale)}px; white-space: pre-wrap;">'
        f'<span style="color: {colors["code_ink"]};">{highlighted}</span></pre>\n'
    )
    return header + pre


def _chat_fence_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    token = tokens[idx]
    info = str(token.info or "").strip()
    lang = info.split()[0].lower() if info else ""
    return _chat_code_block(str(token.content or ""), lang, env=env)


def _chat_code_block_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    token = tokens[idx]
    return _chat_code_block(str(token.content or ""), "", env=env)


def _chat_math_inline_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    colors = _chat_palette(env)
    content = _escape(str(tokens[idx].content or ""))
    return (
        f'<span style="color: {colors["accent"]}; font-family: Consolas, monospace;">'
        f"{content}</span>"
    )


def _chat_math_block_rule(self: Any, tokens: list[Any], idx: int, options: Any, env: dict[str, Any]) -> str:
    colors = _chat_palette(env)
    scale = float(env.get("scale") or 1.0)
    content = _escape(str(tokens[idx].content or "").strip())
    return (
        f'<pre style="margin: 0 0 {_px(10, scale)}px 0; padding: {_px(8, scale)}px {_px(10, scale)}px; '
        f"background-color: {colors['code_bg']}; color: {colors['code_ink']}; "
        f"border: 1px solid {colors['code_border']}; "
        f"font-family: 'Consolas', 'Courier New', monospace; "
        f'font-size: {_px(12, scale)}px; white-space: pre-wrap;">'
        f'<span style="color: {colors["code_ink"]};">{content}</span></pre>\n'
    )


@lru_cache(maxsize=1)
def _chat_markdown_parser() -> Any:
    from markdown_it import MarkdownIt

    md = MarkdownIt(
        "commonmark",
        {
            "html": False,
            "linkify": True,
            "typographer": True,
            "breaks": False,
        },
    )
    _configure_markdown_parser(md)
    md.add_render_rule("fence", _chat_fence_rule)
    md.add_render_rule("code_block", _chat_code_block_rule)
    md.add_render_rule("math_inline", _chat_math_inline_rule)
    md.add_render_rule("math_inline_double", _chat_math_inline_rule)
    md.add_render_rule("math_block", _chat_math_block_rule)
    return md


def render_chat_markdown(
    text: str,
    *,
    palette: Mapping[str, Any] | None = None,
    theme: str = "light",
    families: list[str] | tuple[str, ...] | None = None,
    scale: float = 1.0,
) -> str:
    """Render an agent chat message as rich HTML for QTextBrowser."""
    source = str(text or "")
    if not source.strip():
        return ""
    if palette is None:
        from .theme import M3 as palette  # local import avoids a cycle
    if families is None:
        from .theme import current_families

        families = current_families()
    colors = _chat_palette({"palette": palette, "theme": theme})
    env: dict[str, Any] = {
        "palette": palette,
        "theme": theme,
        "families": list(families or ()),
        "scale": float(scale or 1.0),
    }
    md = _chat_markdown_parser()
    tokens = md.parse(source, env)
    body = md.renderer.render(tokens, md.options, env)
    success = colors["success"]
    muted = colors["muted"]

    def replace_task(match: re.Match[str]) -> str:
        tag = match.group(0)
        checked = "checked" in tag.lower()
        glyph = "☑" if checked else "☐"
        color = success if checked else muted
        return (
            f'<span style="color: {color}; font-family: \'Segoe UI Symbol\', sans-serif;">'
            f"{glyph}</span> "
        )

    body = _TASK_INPUT_RE.sub(replace_task, body)
    # QTextBrowser ignores the CSS color for plain <code> text (inline code
    # rendered blank on its tinted background). Wrap the content with an
    # explicit colored span so inline code stays readable.
    body = re.sub(
        r"<code>([^<]*)</code>",
        lambda match: f'<code><span style="color: {colors["ink"]};">{match.group(1)}</span></code>',
        body,
    )
    body = body.replace(
        '<ul class="contains-task-list">',
        '<ul style="margin: 3px 0 8px 0; padding-left: 4px; list-style-type: none;">',
    )
    body = body.replace(
        '<li class="task-list-item">',
        '<li style="margin: 2px 0;">',
    )
    family_css = ", ".join(f"'{name}'" for name in families or ()) or (
        "'Segoe UI', 'Microsoft YaHei UI', sans-serif"
    )
    base = _px(13, scale)

    def p(value: int) -> int:
        return max(1, int(round(value * float(scale or 1.0))))

    css = f"""
    body {{ color: {colors['ink']}; font-family: {family_css}; font-size: {base}px; }}
    p {{ margin: {p(4)}px 0 {p(8)}px 0; color: {colors['ink']}; }}
    h1 {{ font-size: {_px(19, scale)}px; font-weight: 700; margin: {p(10)}px 0 {p(8)}px 0; color: {colors['ink']}; }}
    h2 {{ font-size: {_px(16, scale)}px; font-weight: 700; margin: {p(12)}px 0 {p(6)}px 0; color: {colors['ink']}; }}
    h3 {{ font-size: {_px(14, scale)}px; font-weight: 700; margin: {p(10)}px 0 {p(5)}px 0; color: {colors['ink']}; }}
    h4, h5, h6 {{ font-size: {base}px; font-weight: 700; margin: {p(8)}px 0 {p(4)}px 0; color: {colors['ink']}; }}
    a {{ color: {colors['accent']}; text-decoration: underline; }}
    strong {{ font-weight: 700; color: {colors['ink']}; }}
    ul, ol {{ margin: {p(3)}px 0 {p(8)}px 0; padding-left: {p(22)}px; }}
    li {{ margin: {p(2)}px 0; color: {colors['ink']}; }}
    code {{ background-color: {colors['subtle']}; color: {colors['ink']}; font-family: 'Consolas', 'Courier New', monospace; font-size: {_px(12, scale)}px; }}
    blockquote {{ margin: {p(8)}px 0; padding: {p(6)}px {p(10)}px; background-color: {colors['accent_soft']}; border-left: {p(3)}px solid {colors['accent']}; color: {colors['ink']}; }}
    table {{ border-collapse: collapse; margin: {p(8)}px 0; }}
    th {{ background-color: {colors['accent_soft']}; color: {colors['ink']}; font-weight: 600; padding: {p(5)}px {p(8)}px; border: 1px solid {colors['border']}; }}
    td {{ color: {colors['ink']}; padding: {p(5)}px {p(8)}px; border: 1px solid {colors['border']}; }}
    hr {{ margin: {p(10)}px 0; }}
    """
    return f"<style>{css}</style><body>{body}</body>"


def render_rich_markdown_fragment(
    text: str,
    *,
    interactive: bool = True,
    labels: Mapping[str, str] | None = None,
) -> tuple[str, list[dict[str, Any]], dict[str, bool]]:
    """Render Markdown to a rich HTML fragment plus outline metadata."""
    source = str(text or "")
    env: dict[str, Any] = {
        "interactive": bool(interactive),
        "labels": dict(labels or {}),
        "has_math": False,
        "has_mermaid": False,
    }
    md = _rich_markdown_parser()
    tokens = md.parse(source, env)
    toc = _collect_headings(tokens)
    body = md.renderer.render(tokens, md.options, env)
    flags = {
        "has_math": bool(env.get("has_math")),
        "has_mermaid": bool(env.get("has_mermaid")),
    }
    return body, toc, flags


def _text_stats(text: str) -> dict[str, int]:
    source = str(text or "")
    chars = len(re.sub(r"\s+", "", source))
    if chars <= 0:
        return {"chars": 0, "minutes": 0}
    minutes = max(1, int(round(chars / 350)))
    return {"chars": chars, "minutes": minutes}


def _toc_html(toc: list[dict[str, Any]], outline_label: str) -> tuple[str, str]:
    if not toc:
        return "", ""
    links = []
    for item in toc:
        level = min(6, max(2, int(item.get("level") or 2)))
        links.append(
            f'<a class="toc-link toc-level-{level}" href="#{_escape(item["id"])}">'
            f'{_escape(item["text"])}</a>'
        )
    toggle = (
        '<button id="tocToggle" class="toc-toggle" type="button" aria-expanded="false">'
        '<span class="toc-icon">☰</span>'
        f'<span>{_escape(outline_label)}</span></button>'
    )
    panel = (
        '<aside id="tocPanel" class="toc-panel" aria-label="'
        f'{_escape(outline_label)}">'
        f'<div class="toc-heading">{_escape(outline_label)}</div>'
        f'<nav class="toc-list">{"".join(links)}</nav></aside>'
    )
    return toggle, panel


def render_rich_markdown(
    text: str,
    *,
    title: str = "",
    path: str = "",
    theme: str = "light",
    palette: Mapping[str, Any] | None = None,
    families: list[str] | tuple[str, ...] | None = None,
    scale: float = 1.0,
    labels: Mapping[str, str] | None = None,
    meta_labels: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build the full interactive HTML document for the rich MD viewer."""
    if palette is None:
        from .theme import M3 as palette  # local import avoids a cycle
    if families is None:
        from .theme import current_families

        families = current_families()
    labels = dict(labels or {})
    meta_labels = dict(meta_labels or {})
    is_dark = str(theme or "light").lower() == "dark"
    fragment, toc, flags = render_rich_markdown_fragment(
        text, interactive=True, labels=labels
    )
    stats = _text_stats(text)

    ink = palette.get("workspace_ink", palette.get("on_surface", "#2c2c2c"))
    muted = palette.get("workspace_muted", palette.get("on_surface_variant", "#6b6b6b"))
    panel = palette.get("workspace_panel", palette.get("surface", "#fafafa"))
    subtle = palette.get("workspace_subtle", palette.get("surface_container", "#f2f3f5"))
    border = palette.get("workspace_border", palette.get("outline_variant", "#e2e2e2"))
    border_strong = palette.get(
        "workspace_border_strong", palette.get("outline", "#c9c9c9")
    )
    accent = palette.get("workspace_accent_ink", palette.get("primary", "#2f5fc4"))
    accent_soft = palette.get(
        "workspace_accent_soft", palette.get("primary_container", "#e7edfd")
    )
    warning = palette.get("warning", "#b26a00")
    success = palette.get("success", "#2e7d32")
    error = palette.get("error", "#ba1a1a")
    if is_dark:
        code_bg, code_head_bg, code_border, code_ink, code_label = (
            "#11161d",
            "#171d26",
            "#2a323d",
            "#e6edf3",
            "#9aa7b8",
        )
    else:
        code_bg, code_head_bg, code_border, code_ink, code_label = (
            "#f7f8fa",
            "#eef1f5",
            "#dfe4ea",
            "#2c2c2c",
            "#5f6b7a",
        )
    family_css = ", ".join(f'"{name}"' for name in (families or ())) or (
        '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    )
    base_size = max(11, int(round(14 * float(scale or 1.0))))

    meta_parts: list[str] = []
    if path:
        meta_parts.append(f'<span class="doc-path">{_escape(path)}</span>')
    if stats["minutes"] and meta_labels.get("reading_template"):
        reading = str(meta_labels["reading_template"]).format(
            minutes=stats["minutes"]
        )
        meta_parts.append(f"<span>{_escape(reading)}</span>")
    if stats["chars"] and meta_labels.get("chars_template"):
        chars_text = str(meta_labels["chars_template"]).format(
            count=stats["chars"]
        )
        meta_parts.append(f"<span>{_escape(chars_text)}</span>")
    if meta_labels.get("modified"):
        meta_parts.append(f'<span>{_escape(meta_labels["modified"])}</span>')
    meta_bar = ""
    if meta_parts:
        meta_bar = '<div class="doc-meta-bar">' + '<span class="doc-dot">·</span>'.join(
            meta_parts
        ) + "</div>"
    body = f"{meta_bar}\n{fragment}" if meta_bar else fragment

    toc_toggle, toc_panel = _toc_html(toc, labels.get("outline") or "Outline")
    css_url = (_ASSETS_DIR / "rich-viewer.css").as_uri()
    js_url = (_ASSETS_DIR / "rich-viewer.js").as_uri()
    katex_css = (_VENDOR_DIR / "katex.min.css").as_uri()
    katex_js = (_VENDOR_DIR / "katex.min.js").as_uri()
    mermaid_js = (_VENDOR_DIR / "mermaid.min.js").as_uri()
    pygments_css = _pygments_theme_css("dark" if is_dark else "light")

    config = {
        "theme": "dark" if is_dark else "light",
        "hasMath": flags["has_math"],
        "hasMermaid": flags["has_mermaid"],
        "labels": {
            "copy": labels.get("copy") or "Copy",
            "copied": labels.get("copied") or "Copied",
            "mermaidError": labels.get("mermaid_error") or "Diagram failed to render",
        },
    }
    config_json = json.dumps(config, ensure_ascii=False).replace("</", "<\\/")

    katex_links = (
        f'<link rel="stylesheet" href="{html.escape(katex_css, quote=True)}">'
        if flags["has_math"] and (_VENDOR_DIR / "katex.min.css").is_file()
        else ""
    )
    katex_scripts = (
        f'<script src="{html.escape(katex_js, quote=True)}"></script>'
        if flags["has_math"] and (_VENDOR_DIR / "katex.min.js").is_file()
        else ""
    )
    mermaid_scripts = (
        f'<script src="{html.escape(mermaid_js, quote=True)}"></script>'
        if flags["has_mermaid"] and (_VENDOR_DIR / "mermaid.min.js").is_file()
        else ""
    )

    document = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="{'dark' if is_dark else 'light'}">
<title>{_escape(title)}</title>
<link rel="stylesheet" href="{html.escape(css_url, quote=True)}">
{katex_links}
<style>
:root {{
  --ink: {ink};
  --muted: {muted};
  --bg: {panel};
  --panel: {panel};
  --subtle: {subtle};
  --border: {border};
  --border-strong: {border_strong};
  --accent: {accent};
  --accent-soft: {accent_soft};
  --warning: {warning};
  --success: {success};
  --error: {error};
  --code-bg: {code_bg};
  --code-head-bg: {code_head_bg};
  --code-border: {code_border};
  --code-ink: {code_ink};
  --code-label: {code_label};
  --font-family: {family_css};
  --font-mono: "Cascadia Code", "JetBrains Mono", Consolas, "Courier New", monospace;
  --base-size: {base_size}px;
}}
</style>
<style>
{pygments_css}
</style>
</head>
<body class="theme-{'dark' if is_dark else 'light'}">
<div id="readProgress"></div>
{toc_toggle}
{toc_panel}
<main class="markdown-body">
{body}
</main>
{katex_scripts}
{mermaid_scripts}
<script>window.HEK_VIEWER_CONFIG = {config_json};</script>
<script src="{html.escape(js_url, quote=True)}"></script>
</body>
</html>"""
    return {
        "html": document,
        "body": fragment,
        "toc": toc,
        "flags": flags,
        "stats": stats,
    }


__all__ = [
    "markdown_document_html",
    "render_chat_markdown",
    "render_markdown",
    "render_rich_markdown",
    "render_rich_markdown_fragment",
]
