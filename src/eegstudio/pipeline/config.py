"""Pipeline configuration: the legacy ``default.toml`` structure (sections quality / repair / processing) is kept on purpose so
the numerical engine, the parameter names and the frozen golden outputs stay comparable."""
from __future__ import annotations

import copy
import tomllib
from importlib.resources import files


def defaults() -> dict:
    return tomllib.loads(files("eegstudio.pipeline").joinpath("default.toml").read_text(encoding="utf-8"))


def complete(cfg: dict) -> dict:
    """Fill in (in place) the parameters a saved table does not have yet: tables and results written by an older version lack the newer switches
    (``repair.enabled``, ``processing.notch_enabled`` ...), and every one of those means "as before". Returns ``cfg``."""
    for section, values in defaults().items():
        mine = cfg.setdefault(section, {})
        for key, value in values.items():
            if key not in mine:
                mine[key] = copy.deepcopy(value)
    return cfg


def make_config(channels: list[str], **sections) -> dict:
    """Defaults + the output channel list + per-section overrides, e.g. ``make_config(names, repair=dict(asr=True))``."""
    cfg = copy.deepcopy(defaults())
    cfg["processing"]["channels"] = list(channels)
    for section, values in sections.items():
        if section not in cfg:
            raise KeyError(f"unknown config section {section!r}")
        for key, value in values.items():
            if key not in cfg[section]:
                raise KeyError(f"unknown parameter {section}.{key}")
            cfg[section][key] = value
    p = cfg["processing"]
    if p["reference"] not in ("preserve", "average", "robust", "bipolar"):
        raise ValueError("reference must be preserve, average, robust or bipolar (linked_ears of the legacy software is not ported)")
    return cfg
