"""The translucent boxes the viewer draws (label blocks over the traces, the person's selection, the quality masks under them, the label lanes) must be told apart:
the colours AS DRAWN (blended with white at their opacity) differ by a CIELAB distance that a person sees. The numbers are in Python (viewmodel, quality_view) and in
Viewer.qml; this keeps the two together."""
import itertools
import re
from pathlib import Path

import numpy as np

from eegstudio.viewer_core import quality_view as qv
from eegstudio.viewer_core.viewmodel import LABEL_TINT, SELECTION_COLOR, SELECTION_TINT, TRACK_COLORS

QML = Path(__file__).resolve().parents[1] / "src" / "eegstudio" / "ui" / "qml" / "Viewer.qml"
JND = 2.3  # a just noticeable difference in CIELAB; a box next to another needs several times that to be told apart at a glance


def rgb(h):
    return np.array([int(h.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)], float) / 255


def blend(h, alpha):
    return alpha * rgb(h) + (1 - alpha) * np.ones(3)


def lab(c):
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    x, y, z = (0.4124 * c[0] + 0.3576 * c[1] + 0.1805 * c[2]) / 0.95047, 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2], (0.0193 * c[0] + 0.1192 * c[1] + 0.9505 * c[2]) / 1.08883
    f = lambda v: v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return np.array([116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)])


def delta_e(a, b):
    return float(np.linalg.norm(lab(a) - lab(b)))


def smallest(items):
    return min((delta_e(items[a], items[b]), a, b) for a, b in itertools.combinations(items, 2))


def test_the_label_blocks_over_the_traces_can_be_told_apart():
    blocks = {k: blend(c, LABEL_TINT["normal"]) for k, c in TRACK_COLORS.items()}
    d, a, b = smallest(blocks)
    assert d >= 9.0, f"{a} and {b} are only {d:.1f} apart"  # (doctor, model, manual, final as drawn over the waveform)
    selected = {k: blend(c, LABEL_TINT["selected"]) for k, c in TRACK_COLORS.items()}
    assert smallest(selected)[0] >= 12.0


def test_the_doctor_block_is_far_from_the_person_s_and_from_the_masks_and_the_selection():
    doctor = blend(TRACK_COLORS["doctor"], LABEL_TINT["normal"])
    for name in ("manual", "final", "model"):
        assert delta_e(doctor, blend(TRACK_COLORS[name], LABEL_TINT["normal"])) >= 9.0, name
    for status, color in qv.STATUS_COLORS.items():
        assert delta_e(doctor, blend(color, qv.MASK_TINT[status])) >= 6.0, status  # (the masks are a different kind of box: under the traces, in a channel's row)
    assert delta_e(doctor, blend(SELECTION_COLOR, SELECTION_TINT)) >= 8.0


def test_the_selection_and_the_label_blocks_and_masks_are_all_different_from_one_another():
    items = {"selection": blend(SELECTION_COLOR, SELECTION_TINT)}
    items.update({f"label:{k}": blend(c, LABEL_TINT["normal"]) for k, c in TRACK_COLORS.items()})
    items.update({f"mask:{k}": blend(c, qv.MASK_TINT[k]) for k, c in qv.STATUS_COLORS.items()})
    d, a, b = smallest(items)
    assert d >= 5.0, f"{a} and {b} are only {d:.1f} apart"  # (the closest pair left is grey "unknown" against another mask: a pale tint in the same row)


def test_the_label_lanes_and_the_bad_lane_are_distinct_bars():
    bars = {f"lane:{k}": blend(c, 0.8) for k, c in TRACK_COLORS.items()}
    bars.update({f"bad:{k}": blend(c, 0.85 if k == "invalid" else 0.6) for k, c in qv.STATUS_COLORS.items()})
    assert smallest(bars)[0] >= 15.0


def test_the_qml_draws_with_the_numbers_of_python():
    text = QML.read_text(encoding="utf-8")
    assert f'opacity: modelData.selected ? {LABEL_TINT["selected"]} : modelData.status === "rejected" || modelData.status === "covered" ? {LABEL_TINT["muted"]} : {LABEL_TINT["normal"]}' in text
    assert f'color: "{SELECTION_COLOR}"; opacity: {SELECTION_TINT}; border.color: "{SELECTION_COLOR}"' in text
    assert re.search(r"qv\.MASK_TINT", (QML.parents[1] / "viewer_backend.py").read_text(encoding="utf-8"))
