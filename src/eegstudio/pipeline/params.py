"""Saving and loading the whole parameter table as a file (Qt-free): the steps that are on, every parameter, the order. It is how a setting travels to another
work folder or another machine, and how a good setting is kept. Not part of it: the channel list (a property of the record), the person's decisions on bad
stretches and the confirmations (they belong to the data).
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

from .config import defaults

FORMAT = "eegstudio_params_v1"


def export_params(cfg: dict, path: str | Path, by: str = "", note: str = "") -> None:
    table = copy.deepcopy(cfg)
    table["processing"].pop("channels", None)
    doc = dict(format=FORMAT, exported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), by=by, note=note, config=table)
    Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")


def read_params(path: str | Path) -> dict:
    """The parameter table of a file, completed with defaults; ValueError with a readable reason when it is not one."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"读不了这个文件：{e}")
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("config"), dict):
        raise ValueError("这不是参数文件（应是“导出参数”保存的 .json）")
    return doc["config"]


def merged(base: dict, loaded: dict) -> tuple[dict, list[str]]:
    """``base`` with the file's values laid over it. Returns (table, ignored keys): keys this version does not know, or whose value has the wrong kind, are
    ignored (listed) instead of being put into the table."""
    out = copy.deepcopy(base)
    ref = defaults()
    ignored: list[str] = []
    for section, values in loaded.items():
        if section not in ref or not isinstance(values, dict):
            ignored.append(section)
            continue
        for key, value in values.items():
            if key == "channels" and section == "processing":
                continue
            if key not in ref[section]:
                ignored.append(f"{section}.{key}")
                continue
            want = ref[section][key]
            numeric = isinstance(want, (int, float)) and not isinstance(want, bool) and isinstance(value, (int, float)) and not isinstance(value, bool)
            if type(value) is type(want) or numeric or (isinstance(want, list) and isinstance(value, list)):
                out[section][key] = copy.deepcopy(value)
            else:
                ignored.append(f"{section}.{key}")
    return out, ignored
