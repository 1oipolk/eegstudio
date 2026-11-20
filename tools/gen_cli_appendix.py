"""Write the command-line reference of the technical manual (appendix A) from the program's own argparse definitions.

    .venv/Scripts/python.exe -X utf8 tools/gen_cli_appendix.py      -> docs/manual/tech/09_appendix_cli.md
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio import cli  # noqa: E402


def parser() -> argparse.ArgumentParser:
    got = {}

    def grab(self, argv=None, ns=None):
        got["p"] = self
        raise SystemExit

    orig = argparse.ArgumentParser.parse_args
    argparse.ArgumentParser.parse_args = grab
    try:
        cli.main([])
    except SystemExit:
        pass
    finally:
        argparse.ArgumentParser.parse_args = orig
    return got["p"]


def cell(text) -> str:
    return str(text or "").replace("|", "/").replace("\n", " ")


def main() -> int:
    p = parser()
    sub = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction))
    out = ["## 附录 A. 命令行参考", "",
           "入口 `eegstudio`（`src/eegstudio/cli.py`；没有安装命令时 `python -m eegstudio.cli`）。下表由程序自己的参数定义生成（`tools/gen_cli_appendix.py`）。", ""]
    helps = {c.dest: c.help for c in sub._choices_actions}
    for name, sp in sub.choices.items():
        out += [f"### `{name}`", "", cell(helps.get(name, "")), "", "| 参数 | 说明 | 默认 |", "|---|---|---|"]
        for a in sp._actions:
            if isinstance(a, argparse._HelpAction):
                continue
            flag = ", ".join(a.option_strings) if a.option_strings else a.dest
            req = "（必填）" if getattr(a, "required", False) and a.option_strings else ""
            d = "" if a.default in (None, argparse.SUPPRESS, False) else a.default
            out.append(f"| `{flag}`{req} | {cell(a.help)} | {cell(d)} |")
        out.append("")
    dst = ROOT / "docs" / "manual" / "tech" / "09_appendix_cli.md"
    dst.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(dst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
