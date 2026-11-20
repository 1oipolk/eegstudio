"""Build the HTML of the manuals (a small Markdown subset: headings, paragraphs, lists, tables, fenced code, quotes, images, bold, inline code, links):
使用手册.md -> index.html, 技术手册.md -> 技术手册.html.

    .venv/Scripts/python.exe -X utf8 docs/manual/build_manual.py          (open the HTML in a browser; images are relative)
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSS = """
body{font-family:"Microsoft YaHei",system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;line-height:1.7;color:#243746}
h1{border-bottom:3px solid #243746;padding-bottom:.3rem} h2{border-bottom:1px solid #c9d3db;padding-bottom:.2rem;margin-top:2.2rem} h3{margin-top:1.6rem}
code{background:#eef2f5;padding:0 .25rem;border-radius:3px;font-family:Consolas,monospace;font-size:.92em}
pre{background:#1f2d3a;color:#e6edf3;padding:.8rem 1rem;border-radius:5px;overflow-x:auto} pre code{background:none;color:inherit}
table{border-collapse:collapse;margin:.8rem 0;width:100%} th,td{border:1px solid #c9d3db;padding:.35rem .6rem;text-align:left;vertical-align:top} th{background:#eef2f5}
blockquote{margin:1rem 0;padding:.5rem 1rem;background:#fff7e6;border-left:4px solid #e0a020} blockquote p{margin:.3rem 0}
img{max-width:100%;border:1px solid #c9d3db;border-radius:4px;margin:.5rem 0} nav{background:#f4f7f9;padding:.6rem 1rem;border-radius:5px} nav a{margin-right:1rem}
"""


def inline(text: str) -> str:
    """Code spans first (as placeholders, so that bold text may contain code), then emphasis, images and links."""
    codes: list[str] = []

    def keep(m):
        codes.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    s = _emph(html.escape(re.sub(r"`([^`]+)`", keep, text)))
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


def _emph(s: str) -> str:
    s = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", lambda m: f'<img alt="{m.group(1)}" src="{m.group(2)}">', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*([^*\s][^*]*)\*(?!\*)", r"<em>\1</em>", s)
    return s


def cells(row: str) -> list[str]:
    """The cells of a table row; a "|" inside `code` belongs to the cell (regular expressions in the technical manual)."""
    out, cur, code = [], "", False
    for ch in row.strip().strip("|"):
        if ch == "`":
            code = not code
        if ch == "|" and not code:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return out + [cur.strip()]


def convert(md: str, toc_levels=(2,)) -> str:
    lines = md.splitlines()
    out: list[str] = []
    toc: list[tuple[int, str, str]] = []
    i = 0
    para: list[str] = []

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para.clear()

    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            flush()
            j = i + 1
            block = []
            while j < len(lines) and not lines[j].startswith("```"):
                block.append(lines[j])
                j += 1
            out.append("<pre><code>" + html.escape("\n".join(block)) + "</code></pre>")
            i = j + 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", ln)
        if m:
            flush()
            level, title = len(m.group(1)), m.group(2).strip()
            slug = f"h{len(out)}"  # unique per heading (position in the output)
            if level in toc_levels:
                toc.append((level, title, slug))
            out.append(f'<h{level} id="{slug}">{inline(title)}</h{level}>')
            i += 1
            continue
        if ln.strip() == "---":
            flush()
            out.append("<hr>")
            i += 1
            continue
        if ln.startswith(">"):
            flush()
            block = []
            while i < len(lines) and lines[i].startswith(">"):
                block.append(lines[i][1:].strip())
                i += 1
            inner, items = [], []

            def close_list():
                if items:
                    inner.append("<ol>" + "".join(items) + "</ol>")
                    items.clear()

            for b in block:
                if re.match(r"^\d+\.\s", b):
                    items.append("<li>" + inline(re.sub(r"^\d+\.\s", "", b)) + "</li>")
                elif b:
                    close_list()
                    inner.append(f"<p>{inline(b)}</p>")
            close_list()
            out.append("<blockquote>" + "".join(inner) + "</blockquote>")
            continue
        if ln.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1]):
            flush()
            head = cells(ln)
            rows = []
            i += 2
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            out.append("<table><tr>" + "".join(f"<th>{inline(h)}</th>" for h in head) + "</tr>" + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table>")
            continue
        if re.match(r"^(\s*)([-*]|\d+\.)\s+", ln):
            flush()
            ordered = bool(re.match(r"^\s*\d+\.", ln))
            items = []
            while i < len(lines) and re.match(r"^(\s*)([-*]|\d+\.)\s+", lines[i]):
                items.append(inline(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i])))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{tag}>")
            continue
        if not ln.strip():
            flush()
        else:
            para.append(ln.strip())
        i += 1
    flush()
    if len(toc_levels) == 1:
        nav = "<nav>" + "".join(f'<a href="#{slug}">{html.escape(title)}</a>' for _, title, slug in toc) + "</nav>"
    else:  # one line per chapter, its sections after it
        rows: list[str] = []
        for level, title, slug in toc:
            link = f'<a href="#{slug}">{inline(title)}</a>'
            if level == toc_levels[0] or not rows:
                rows.append(f"<div><strong>{link}</strong> ")
            else:
                rows[-1] += f'<small>{link}</small> '
        nav = "<nav>" + "".join(r + "</div>" for r in rows) + "</nav>"
    body = "\n".join(out)
    body = body.replace("</h1>", "</h1>\n" + nav, 1)
    h1 = re.search(r"^# (.+)$", md, re.M)
    title = h1.group(1).strip() if h1 else "EEG 工作台 2.0"
    return f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>{CSS}</style></head><body>\n{body}\n</body></html>'


def build(src: Path = HERE / "使用手册.md", dst: Path = HERE / "index.html", toc_levels=(2,)) -> Path:
    dst.write_text(convert(src.read_text(encoding="utf-8"), toc_levels), encoding="utf-8")
    return dst


def assemble_tech() -> Path:
    """技术手册.md = tech/00_preface.md + the chapters tech/01_… – 09_… (the chapters are edited, the whole file is written here)."""
    parts = [f.read_text(encoding="utf-8").strip() + "\n" for f in sorted((HERE / "tech").glob("[0-9][0-9]_*.md"))]
    dst = HERE / "技术手册.md"
    dst.write_text("\n".join(parts), encoding="utf-8")
    return dst


MANUALS = [("使用手册.md", "index.html", (2,)), ("技术手册.md", "技术手册.html", (2, 3))]


def build_all() -> list[Path]:
    if (HERE / "tech").exists():
        assemble_tech()
    return [build(HERE / src, HERE / dst, levels) for src, dst, levels in MANUALS if (HERE / src).exists()]


if __name__ == "__main__":
    for p in build_all():
        print(p)
    sys.exit(0)
