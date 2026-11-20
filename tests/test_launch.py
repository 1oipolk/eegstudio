"""The packaged start (work folder memory), the self check, and where the models are found (headless: no window is opened)."""
import json
import sys

import pytest

from eegstudio import launch
from eegstudio.detectors import paths, registry


@pytest.fixture
def models(tmp_path, monkeypatch):
    root = tmp_path / "models"
    monkeypatch.setenv("EEGSTUDIO_MODELS", str(root))
    monkeypatch.setenv("EEGSTUDIO_DETECT_PYTHON", sys.executable)
    return root


def test_packaged_model_locations_follow_the_environment(models):
    assert paths.eventnet_src() == models / "eventnet" / "src"
    assert paths.dino_repo() == models / "dino_eeg" / "code" and paths.dino_weights() == models / "dino_eeg" / "checkpoint.pth"
    from eegstudio.detectors.dino_eeg import DinoConfig
    assert DinoConfig().weights == str(models / "dino_eeg" / "checkpoint.pth")  # evaluated when a config is made, not at import


def test_available_names_what_is_missing_and_turns_true_when_the_files_are_there(models):
    ok, why = registry.available("EventNet")
    assert not ok and "model.pth" in why
    assert registry.display_names() == ["EventNet（未安装）", "DINO-EEG（未安装）"]
    for f in paths.required_files("EventNet"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
    assert registry.available("EventNet") == (True, str(models / "eventnet" / "src" / "eventnet"))
    assert registry.display_names()[0] == "EventNet"
    assert registry.available("NoSuchModel")[0] is False


def test_a_missing_detector_environment_makes_every_model_unavailable(models, tmp_path, monkeypatch):
    for f in paths.required_files("EventNet"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
    monkeypatch.setenv("EEGSTUDIO_DETECT_PYTHON", str(tmp_path / "detect" / "python.exe"))
    ok, why = registry.available("EventNet")
    assert not ok and "检测环境" in why


def test_model_defaults_come_from_one_table():
    assert registry.defaults("EventNet") == (0.44, 0) and registry.defaults("DINO-EEG") == (0.37, 1)
    assert set(registry.DEFAULTS) == set(registry.NAMES)


def test_work_folder_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "SETTINGS", tmp_path / "home" / "settings.json")
    monkeypatch.setattr(launch, "DEFAULT_WORK", tmp_path / "默认 工作区")
    assert launch.last_workspace() is None
    w = launch.choose_workspace()
    assert w == tmp_path / "默认 工作区" and w.is_dir()  # created on first start
    other = tmp_path / "项目A"
    other.mkdir()
    launch.remember_workspace(other)
    assert launch.choose_workspace() == other.resolve()
    assert json.loads(launch.SETTINGS.read_text(encoding="utf-8"))["last_workspace"] == str(other.resolve())
    other.rmdir()  # a remembered folder that is gone: back to the default
    assert launch.choose_workspace() == tmp_path / "默认 工作区"
    assert launch.choose_workspace(tmp_path / "given") == tmp_path / "given"


def test_selfcheck_reports_without_running_the_model(models, tmp_path, monkeypatch):
    monkeypatch.setenv("EEGSTUDIO_DETECT_PYTHON", str(tmp_path / "none" / "python.exe"))
    rep = launch.selfcheck(run_model=False)
    assert rep["packages"]["numpy"] and "没有检测环境" in rep["torch"] and set(rep["models"]) == set(registry.NAMES)
    assert "eventnet_run" not in rep
    assert launch.main_selfcheck(run_model=False) == 1  # EventNet is not installed here
