"""The manual must not drift from the program: every command and option it shows exists, every picture exists, the HTML builds."""
import importlib.util
import re
from pathlib import Path

import pytest

from eegstudio.cli import main

MANUAL = Path(__file__).resolve().parents[1] / "docs" / "manual"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_manual", MANUAL / "build_manual.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def text():
    return (MANUAL / "使用手册.md").read_text(encoding="utf-8")


def test_pictures_exist(text):
    imgs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text)
    assert len(imgs) >= 8
    for rel in imgs:
        assert (MANUAL / rel).is_file(), rel


def test_every_command_and_option_in_the_manual_exists(text, capsys):
    blocks = re.findall(r"```\n(.*?)```", text, re.S)
    seen = 0
    for block in blocks:
        for line in block.splitlines():
            m = re.match(r"^eegstudio[ ]+([a-z-]+)[ ]*(.*)", line.strip())
            if not m:
                continue
            sub, rest = m.groups()
            with pytest.raises(SystemExit):
                main([sub, "--help"])
            helptext = capsys.readouterr().out
            assert f"eegstudio {sub}" in helptext
            for opt in re.findall(r"(--[a-z][a-z-]*)", rest):
                assert opt in helptext, f"{sub} {opt}"
            seen += 1
    assert seen >= 5
    inline = set(re.findall(r"`eegstudio ([a-z-]+)", text))
    for sub in inline:
        with pytest.raises(SystemExit):
            main([sub, "--help"])
        capsys.readouterr()


def test_html_builds_and_has_the_sections(text, tmp_path):
    mod = load_builder()
    out = mod.build(MANUAL / "使用手册.md", tmp_path / "m.html")
    html = out.read_text(encoding="utf-8")
    assert html.count("<h2") >= 10 and "<table>" in html and "<img" in html and "**" not in html and "```" not in html and "<title>EEG 工作台 2.0 使用手册</title>" in html
    for title in ("记录", "预处理", "检查", "分析页", "判读页", "标签页", "自动模型", "导出", "消融台", "已知限制"):
        assert title in html
    assert len(re.findall(r"<nav>", html)) == 1
