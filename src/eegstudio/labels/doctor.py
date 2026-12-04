"""The doctor's LOG lines as a list of *marks* (Qt-free): every line is classified into a category with a colour; nothing here is a seizure span.

The doctor does not write explicit start/end pairs, so the doctor track is drawn as vertical lines (one per mark), coloured by category, with the text.
The seizure-onset / end words still produce *candidates* for adjudication (``rules.doctor_candidates``); a line whose category is "onset" or "end" is the same
object as such a candidate's marker (same id), so the list, the lines and the queue refer to each other.

Categories were written from the vocabulary of the real 5-6 recordings (374 files, 11 539 lines, 2 098 distinct texts; see docs/p9_findings.md). The first matching
category wins (end and onset words come before artefact/stimulation so the candidate markers of ``rules`` and the lines agree), in the order of ``default_categories``. The set is saved with the labels and can be edited in ``labels.json`` (``rules.categories``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .rules import DEVICE_PATTERN, default_rules, marker_id


def default_categories(rules: dict | None = None) -> list[dict]:
    r = rules or default_rules()
    return [
        dict(id="device", name="设备/系统", color="#9aa7b4", hidden=True, pattern=r.get("device_pattern", DEVICE_PATTERN)),
        dict(id="end", name="终点词", color="#1f6fe0", hidden=False, pattern=r.get("end_pattern", "epc|end")),  # (the rules' end words: epc, end, off, over)
        dict(id="onset", name="发作起点词", color="#d0364a", hidden=False, pattern=r["onset_pattern"]),
        dict(id="artifact", name="伪迹", color="#8a8a8a", hidden=False, pattern=r"arti?fact|atifact|伪迹|干扰"),
        dict(id="stim", name="电刺激", color="#6a8caf", hidden=True, pattern=r"^Stim (Start|Stop)"),
        dict(id="start", name="通用起点", color="#e08a00", hidden=False, pattern=r"^-*start"),
        dict(id="iid", name="发作间期放电/HFO", color="#8b4fc4", hidden=False, pattern=r"\b(IID|IED)[as]?\b|^SW\b|HFO"),
        dict(id="fast", name="快活动 β", color="#1f8f8a", hidden=False, pattern=r"β"),
        dict(id="state", name="背景/状态", color="#5b8a72", hidden=False, pattern=r"^\"?(background|backgroud|awake|asleep|awakening|eyes (closed|open)|stage)"),
        dict(id="eventkey", name="事件键/备注", color="#d4709a", hidden=False, pattern=r"^(L?Event|P_COMMENT)$"),
        dict(id="location", name="触点/脑区标注", color="#7a6a3a", hidden=False, pattern=r"[A-Za-z]'|^R?F\d"),
        dict(id="clinical", name="临床描述", color="#c2701a", hidden=False, pattern=r"[一-鿿]"),
        dict(id="other", name="其他", color="#667789", hidden=False, pattern=r".*"),
    ]


@dataclass(frozen=True)
class DoctorLine:
    id: str
    time: float
    text: str
    category: str
    uncertain: bool = False

    @property
    def role(self) -> str:
        return "start" if self.category == "onset" else "end" if self.category == "end" else self.category


def categories_of(rules: dict | None) -> list[dict]:
    rules = rules or default_rules()
    return rules.get("categories") or default_categories(rules)


def classify(text: str, categories: list[dict]) -> str:
    for c in categories:
        if re.search(c["pattern"], text, re.I):
            return c["id"]
    return "other"


def cmt_marks(cmt: dict | None, start_local: str) -> list[dict]:
    """The doctor's comments (CMT sidecar) as marks in record time. A comment carries the time of day; the record start turns it into seconds from the start
    (a recording that passes midnight is handled). NUL padding is removed; comments without a time are left out."""
    if not cmt or not cmt.get("comments") or not start_local:
        return []
    from datetime import datetime
    st = datetime.fromisoformat(start_local)
    tod0 = st.hour * 3600 + st.minute * 60 + st.second
    out = []
    for c in cmt["comments"]:
        text = str(c.get("text", "")).replace("\x00", "").strip()
        if text and c.get("time_seconds") is not None:
            out.append(dict(text=text, time_seconds=float((c["time_seconds"] - tod0) % 86400), source="cmt"))
    return out


def doctor_lines(log: list[dict], rules: dict | None = None, cmt: list[dict] | None = None) -> list[DoctorLine]:
    """Every LOG line as a mark, in time order. The ids of onset / end lines equal the ids of ``rules.markers_from_log`` (so they are the candidates' markers)."""
    rules = rules or default_rules()
    cats = categories_of(rules)
    unc = re.compile(rules["uncertain_pattern"], re.I)
    out = []
    for e in log:
        text, t = str(e["text"]), float(e["time_seconds"])
        cat = classify(text, cats)
        role = "start" if cat == "onset" else "end" if cat == "end" else cat
        out.append(DoctorLine(marker_id(role, t, text), t, text, cat, bool(unc.search(text))))
    # comments: category "clinical" whatever they say (they are descriptions, not seizure-word candidates); the device's P_COMMENT line of the same moment is dropped
    cmt = cmt or []
    drop = {i for i, d in enumerate(out) if d.text.upper().startswith("P_COMMENT") and any(abs(d.time - c["time_seconds"]) <= 3.0 for c in cmt)}
    out = [d for i, d in enumerate(out) if i not in drop]
    for c in cmt:
        out.append(DoctorLine(marker_id("clinical", c["time_seconds"], c["text"]), c["time_seconds"], c["text"], "clinical", bool(unc.search(c["text"]))))
    return sorted(out, key=lambda d: (d.time, d.text))


def category_counts(lines: list[DoctorLine]) -> dict[str, int]:
    out: dict[str, int] = {}
    for d in lines:
        out[d.category] = out.get(d.category, 0) + 1
    return out
