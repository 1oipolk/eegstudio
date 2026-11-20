"""Keep the technical manual's code references true.

    .venv/Scripts/python.exe -X utf8 tools/manual_refs.py check      every excerpt (a ``path:a-b`` line followed by a code fence) equals those source lines;
                                                                   every ``path:n`` exists
    .venv/Scripts/python.exe -X utf8 tools/manual_refs.py remap      rewrite the line numbers of files changed since the last commit (git HEAD -> working tree),
                                                                   then check

References look like `src/eegstudio/ingest/nk.py:150-176`, `nk.py:150` (a file name that is unique under src/eegstudio, or the last full path with that name
mentioned before it in the chapter) or a bare `:280-293` (the last file referenced since the last heading).
"""
from __future__ import annotations

import difflib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TECH = ROOT / "docs" / "manual" / "tech"
SRC = ROOT / "src" / "eegstudio"
EXT = r"(?:py|qml|toml)"
REF = re.compile(r"(?P<path>(?:[\w.-]+/)*[\w.-]+\." + EXT + r")?:(?P<a>\d+)(?:-(?P<b>\d+))?")
BY_NAME: dict[str, list[Path]] = {}
for f in SRC.rglob("*"):
    if f.suffix in (".py", ".qml", ".toml") and "__pycache__" not in f.parts:
        BY_NAME.setdefault(f.name, []).append(f)


def resolve(token: str, last_full: dict[str, Path]) -> Path | None:
    if "/" in token:
        for base in (ROOT, SRC, SRC.parent):
            p = base / token
            if p.exists():
                return p
        return None
    if token in last_full:
        return last_full[token]
    c = BY_NAME.get(token, [])
    return c[0] if len(c) == 1 else None


def _blank_fences(text: str) -> str:
    """The text with the inside of code fences replaced by spaces (same length): bare ``:n`` there is code, not a reference."""
    out, fence = [], False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            fence = not fence
            out.append(line)
        else:
            out.append(" " * len(line) if fence else line)
    return "\n".join(out)


def refs(text: str, with_kind: bool = False):
    """(start, end, file, a, b) of every reference, in order (``b`` may be None). A bare `:a-b` (in backticks) belongs to the last file referenced
    since the last heading. ``with_kind``: a sixth item, True for the references an older version of this tool already recognised (a path, or a bare
    one right after another reference)."""
    out, last_full, prev_file, prev_end = [], {}, None, -10
    scan = _blank_fences(text)
    heads = [m.start() for m in re.finditer(r"^#{1,4} ", scan, re.M)]
    for m in REF.finditer(scan):
        tok = m.group("path")
        if any(prev_end < h < m.start() for h in heads):
            prev_file = None  # a new section: a bare reference needs a file named in it
        old = True
        if tok:
            f = resolve(tok, last_full)
            if f is not None and "/" in tok:
                last_full[f.name] = f
        else:
            if not (m.start() > 0 and scan[m.start() - 1] == "`" and scan[m.end():m.end() + 1] == "`"):
                continue
            gap = scan[prev_end:m.start()]
            old = len(gap) <= 4
            f = prev_file
        if f is None:
            continue
        a, b = int(m.group("a")), int(m.group("b")) if m.group("b") else None
        out.append((m.start("a"), m.end(), f, a, b, old) if with_kind else (m.start("a"), m.end(), f, a, b))
        prev_file, prev_end = f, m.end()
    return out


def fix_bare() -> None:
    """One-off (P19): the bare references the older version skipped had not been renumbered; map them from git HEAD to the working tree."""
    changed = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    maps = {}
    for rel in changed:
        p = ROOT / rel
        if p.suffix in (".py", ".qml", ".toml") and p.exists():
            old = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
            maps[p.resolve()] = line_map(old.split("\n"), p.read_text(encoding="utf-8").split("\n"))
    for md in sorted(TECH.glob("0[2-6]_*.md")):  # the chapters written against HEAD
        text = md.read_text(encoding="utf-8")
        parts, pos, n = [], 0, 0
        for s, e, f, a, b, old in refs(text, with_kind=True):
            mp = maps.get(f.resolve())
            if old or not mp:
                continue
            new = f"{mp.get(a, a)}" + (f"-{mp.get(b, b)}" if b is not None else "")
            if text[s:e] != new:
                parts += [text[pos:s], new]
                pos, n = e, n + 1
        if n:
            md.write_text("".join(parts) + text[pos:], encoding="utf-8")
            print(f"{md.name}: {n} bare references renumbered")


def check() -> int:
    bad = 0
    n_ex = n_ref = 0
    for md in sorted(TECH.glob("0*.md")):
        text = md.read_text(encoding="utf-8")
        lines = text.split("\n")
        for _s, _e, f, a, b in refs(text):
            n_ref += 1
            size = len(f.read_text(encoding="utf-8").split("\n"))
            if a < 1 or (b or a) > size or (b is not None and b < a):
                bad += 1
                print(f"{md.name}: {f.relative_to(ROOT)}:{a}{'-' + str(b) if b else ''} outside the file ({size} lines)")
        for i, line in enumerate(lines):
            if line.strip() != "```" or i == 0:
                continue
            # an opening fence: the label is the previous non-empty line
            j = i - 1
            while j >= 0 and not lines[j].strip():
                j -= 1
            lab = lines[j].strip().strip("`")
            m = re.fullmatch(r"((?:[\w.-]+/)+[\w.-]+\." + EXT + r"):(\d+)-(\d+)", lab)
            if not m or sum(1 for k in range(i) if lines[k].strip().startswith("```")) % 2:
                continue
            f = resolve(m.group(1), {})
            if f is None:
                continue
            end = next(k for k in range(i + 1, len(lines)) if lines[k].strip() == "```")
            got = lines[i + 1:end]
            src = f.read_text(encoding="utf-8").split("\n")[int(m.group(2)) - 1:int(m.group(3))]
            n_ex += 1
            if [s.rstrip() for s in got] != [s.rstrip() for s in src]:
                bad += 1
                print(f"{md.name}:{j + 1}: excerpt {lab} differs from the source")
    print(f"{n_ref} references, {n_ex} excerpts, {bad} problems")
    return 1 if bad else 0


def line_map(old: list[str], new: list[str]) -> dict[int, int]:
    """1-based old line -> new line (a changed line maps to the start of what replaced it)."""
    mp = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        for k in range(i1, i2):
            mp[k + 1] = (j1 + (k - i1) + 1) if tag == "equal" else (j1 + 1)
    mp[len(old) + 1] = len(new) + 1
    return mp


BASE = ROOT / "out" / "manual_refs_base"  # the sources as the manual last matched them (so remapping twice does not shift twice)


def remap() -> int:
    changed = subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if BASE.exists():
        changed += [f.relative_to(BASE).as_posix() for f in BASE.rglob("*") if f.is_file()]
    maps = {}
    for rel in sorted(set(changed)):
        p = ROOT / rel
        if p.suffix not in (".py", ".qml", ".toml") or not p.exists():
            continue
        snap = BASE / rel
        old = snap.read_text(encoding="utf-8") if snap.exists() else subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True,
                                                                                    text=True, encoding="utf-8").stdout
        cur = p.read_text(encoding="utf-8")
        maps[p.resolve()] = line_map(old.split("\n"), cur.split("\n"))
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text(cur, encoding="utf-8")
    for md in sorted(TECH.glob("0*.md")):
        text = md.read_text(encoding="utf-8")
        parts, pos, n = [], 0, 0
        for s, e, f, a, b in refs(text):
            mp = maps.get(f.resolve())
            if not mp:
                continue
            na, nb = mp.get(a, a), (mp.get(b, b) if b is not None else None)
            new = f"{na}" + (f"-{nb}" if nb is not None else "")
            if text[s:e] != new:
                parts += [text[pos:s], new]
                pos, n = e, n + 1
        if n:
            md.write_text("".join(parts) + text[pos:], encoding="utf-8")
            print(f"{md.name}: {n} references renumbered")
    return check()


if __name__ == "__main__":
    sys.exit(remap() if sys.argv[1:2] == ["remap"] else check())
