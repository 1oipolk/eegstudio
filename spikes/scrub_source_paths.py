"""One-off: remove the source folder path from already extracted records (meta.json source.path, seeg_registry.json source) and keep only the file name.

    .venv/Scripts/python.exe -X utf8 spikes/scrub_source_paths.py out/ingest/records
"""
import hashlib
import json
import sys
from pathlib import Path, PureWindowsPath

for rec in sorted(Path(sys.argv[1]).iterdir()):
    mp, rp = rec / "meta.json", rec / "seeg_registry.json"
    if not mp.exists():
        continue
    meta = json.loads(mp.read_text(encoding="utf-8"))
    src = meta.get("source", {})
    if "path" in src:
        full = PureWindowsPath(src.pop("path"))
        src["name"] = full.name
        src["root_id"] = hashlib.sha1(str(full.parent).encode("utf-8")).hexdigest()[:10]
        mp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        changed = True
    else:
        changed = False
    if rp.exists():
        reg = json.loads(rp.read_text(encoding="utf-8"))
        if "\\" in str(reg.get("source", "")) or "/" in str(reg.get("source", "")):
            reg["source"] = PureWindowsPath(reg["source"]).name
            rp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
            changed = True
    print(rec.name, "scrubbed" if changed else "already clean")
