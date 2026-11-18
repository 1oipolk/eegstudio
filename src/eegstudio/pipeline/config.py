"""Pipeline configuration: the legacy ``default.toml`` structure (sections quality / repair / processing) is kept on purpose so
the numerical engine, the parameter names and the frozen golden outputs stay comparable."""
from __future__ import annotations

import copy
import tomllib
from importlib.resources import files


def defaults() -> dict:
    return tomllib.loads(files("eegstudio.pipeline").joinpath("default.toml").read_text(encoding="utf-8"))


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
    if p["reference"] not in ("preserve", "average", "robust"):
        raise ValueError("reference must be preserve, average or robust (linked_ears of the legacy software is not ported)")
    return cfg
