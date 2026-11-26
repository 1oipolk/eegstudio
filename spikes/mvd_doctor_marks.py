"""The doctor's marks of the six cases (read only): how many of each category, how many records have seizure words, pairs and single marks.

    .venv/Scripts/python.exe -X utf8 spikes/mvd_doctor_marks.py

Cases: ``d-example/eegstudio/test`` (one case) and ``d-example/eegstudio/prep6/p2 .. p6`` (five cases); every case is a folder with ``records/<id>/``.
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.labels import doctor as dc  # noqa: E402
from eegstudio.labels import rules as rl  # noqa: E402

ROOT = Path(__file__).resolve().parents[2] / "d-example" / "eegstudio"
CASES = {"T": ROOT / "test", **{f"p{i}": ROOT / "prep6" / f"p{i}" for i in range(2, 7)}}
rules = rl.default_rules()


def load(case_dir: Path):
    for d in sorted((case_dir / "records").iterdir()):
        if not d.is_dir():
            continue
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        ev = json.loads((d / "doctor_events.json").read_text(encoding="utf-8"))
        yield d.name, meta, ev


if __name__ == "__main__":
    total = Counter()
    for name, case in CASES.items():
        cats, recs, with_words, pairs, singles, hours = Counter(), 0, 0, 0, 0, 0.0
        keys = set()
        for rid, meta, ev in load(case):
            keys |= set(ev)
            recs += 1
            hours += meta["samples"] / meta["fs"] / 3600
            start_local = meta.get("start_local", "")
            lines = dc.doctor_lines(ev.get("log", []), rules, dc.cmt_marks(ev.get("cmt"), start_local))
            for d in lines:
                cats[d.category] += 1
            marks = rl.markers_from_log(ev.get("log", []), rules)
            cands = rl.doctor_candidates(marks, rules, [(0.0, meta["samples"] / meta["fs"])])
            if any(d.category in ("onset", "end") for d in lines):
                with_words += 1
            pairs += sum(1 for c in cands if c.kind == "span")
            singles += sum(1 for c in cands if c.kind != "span")
        shown = {k: v for k, v in sorted(cats.items(), key=lambda kv: -kv[1]) if k not in ("device",)}
        print(f"{name}: {recs} records, {hours:.0f} h; records with onset/end words {with_words}; candidates: {pairs} paired spans, {singles} single marks; event-file keys {sorted(keys)}")
        print("    categories:", shown)
        total.update(cats)
    print("all:", dict(total))
