"""What reference a signal is in, and which display montages still make sense for it (Qt-free).

A pipeline snapshot is in one of four reference states:

* ``system``   - the system (recording) reference: the steps before the re-reference, and after it when the reference is kept ("preserve");
* ``average``  - re-referenced to the average of the healthy channels;
* ``robust``   - re-referenced to the robust (causal, PREP-style) average;
* ``bipolar``  - the rows are bipolar pairs ("Fp1-F3"), not electrodes.

Which montages the display offers follows from that. A bipolar row is a difference of two electrodes, so a COMMON reference cancels in it: the bipolar montage of an
average-referenced signal equals the bipolar montage of the system-referenced one, and is offered. Averaging an average-referenced signal again does nothing useful, and
a signal that already consists of pairs can be neither re-averaged nor paired again. ICA works on any set of rows (without scalp maps for pair rows, which have no position).
"""
from __future__ import annotations

SYSTEM, AVERAGE, ROBUST, BIPOLAR = "system", "average", "robust", "bipolar"
SEEG = "seeg"  # the sEEG branch: the reference is part of its processing (seeg/montage.py), the display does not re-reference
OWN = "own"  # the aligned view (EEG and sEEG rows side by side, names with a branch prefix): each row keeps the reference its own branch gave it, the display does not re-reference
KINDS = (SYSTEM, AVERAGE, ROBUST, BIPOLAR, SEEG, OWN)

ALLOWED = {
    SYSTEM: ("as_recorded", "average", "bipolar", "ica", "ica_clean"),
    AVERAGE: ("as_recorded", "bipolar", "ica", "ica_clean"),
    ROBUST: ("as_recorded", "bipolar", "ica", "ica_clean"),
    BIPOLAR: ("as_recorded", "ica", "ica_clean"),
    SEEG: ("as_recorded",),
    OWN: ("as_recorded",),
}
NAMES = {SYSTEM: "系统参考", AVERAGE: "平均参考", ROBUST: "稳健平均参考", BIPOLAR: "双极（行是电极对）", SEEG: "sEEG（参考已在处理里做好）", OWN: "两条支线的行（各自的参考已在各自的处理里做好）"}
MONTAGE_NAMES = {"as_recorded": "原样", "average": "平均参考", "bipolar": "双极（双香蕉）", "ica": "ICA 成分", "ica_clean": "ICA 去除后"}


def allowed_montages(reference: str) -> tuple[str, ...]:
    return ALLOWED[reference if reference in ALLOWED else SYSTEM]


def why_not(reference: str, montage: str) -> str:
    """The reason a montage is not offered for a signal in this reference ("" when it is)."""
    if montage in allowed_montages(reference):
        return ""
    name = MONTAGE_NAMES.get(montage, montage)
    if reference == BIPOLAR:
        return f"这个阶段的行已经是电极对，不能再选“{name}”"
    return f"这个阶段已是{NAMES.get(reference, reference)}，再选“{name}”没有意义"


def snapshot_reference(key: str, config: dict) -> str:
    """The reference state of the snapshot ``key`` (S0 ... S7) of a run with this configuration.

    The re-reference step (S5) sits in ``processing.order``; the snapshots from it on (and the low-pass + decimation S6 and the final S7) carry its reference.
    ``preserve`` keeps the system reference. For a bipolar run the pairs are derived after the residual check, which the S5 / S6 snapshots show exactly as well
    (the low-pass, decimation and the pairing are all linear), and S7 is the stored pairs."""
    mode = config["processing"].get("reference", "preserve")
    ref = {"preserve": SYSTEM, "average": AVERAGE, "robust": ROBUST, "bipolar": BIPOLAR}.get(mode, SYSTEM)
    if ref == SYSTEM or key in ("S0", "S1"):
        return SYSTEM
    order = list(config["processing"].get("order", ("repair", "hp_notch", "asr", "reref")))
    taps = {"repair": "S2", "hp_notch": "S3", "asr": "S4", "reref": "S5"}
    if key in ("S6", "S7"):
        return ref
    after = order[order.index("reref"):] if "reref" in order else []
    return ref if key in {taps[s] for s in after} else SYSTEM
