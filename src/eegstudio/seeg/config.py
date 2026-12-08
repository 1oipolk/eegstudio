"""The sEEG branch's parameter table (Qt-free): one table per patient, in sections that follow the steps of the page (``seeg/cards.py``), and its translation to the
processing chain's ``ProcessParams`` (``seeg/process.py``) and back (an older record's ``params.json`` becomes the patient's table the first time).

Sections (the four steps since 2026-12-07): ``correlation`` (① the neighbour correlation and the negative gain), ``quality`` (② the bad stretches: saturation / flat,
short bursts, several features out together), ``stim`` (② the stimulation: windows, reach, handling), ``stretch`` (② the short bad stretches' handling),
``contacts`` (the contacts removed for the whole timeline: ``remove_corr`` ticked in ①, ``remove_bad`` in ②; the thresholds of ②'s suggestions; the records'
exceptions), ``filter`` and ``hfo`` (③ every filter: main band and HFO band, each with its decimation), ``reference`` (④). (An older table's ``audit`` section is dropped: the step is gone.)

The handling of a marked stretch is one of three (2026-12-07): ``exclude`` 掩码 (the default: the signal kept, out of the average reference, masked), ``zero`` 置零,
``neighbours`` 插值 (from the shaft's neighbours); every one keeps the mask. Older tables are brought to these by ``migrate`` (keep -> exclude, hold -> zero, linear
-> neighbours; the old list of removed contacts is step ②'s).
"""
from __future__ import annotations

import copy

from . import marks
from .montage import MontageSpec
from .process import HFO_PRESETS, PRESETS, ProcessParams

DEFAULTS: dict = {
    "correlation": dict(z_limit=6.0, share_max=0.5, neg_min_segments=20, neg_share=0.8, auto=False),
    "stim": dict(margin_before_s=marks.STIM_MARGIN[0], margin_after_s=marks.STIM_MARGIN[1], open_s=marks.STIM_OPEN, scope="marked", handling="exclude"),
    "quality": dict(z_limit=6.0, min_soft=2, nbcorr_stretch=False, fine_s=1.0, jump_z=8.0, rail_count=marks.RAIL_COUNT, rail_gap_s=marks.RAIL_GAP_S,
                    rail_min_samples=marks.RAIL_MIN_SAMPLES, flat_min_s=marks.FLAT_MIN_S),
    # remove_corr / remove_bad: ticked by the person in ① / ② (or by the threshold when its switch is on: auto_bad, correlation.auto)
    "contacts": dict(bad_share_max=0.5, hard_share_max=0.05, auto_bad=False, remove_corr=[], remove_bad=[], exceptions={}),
    "stretch": dict(handling="exclude", ref_pad_s=0.5, merge_gap_s=1.0),
    "filter": dict(highpass_enabled=True, highpass_hz=0.5, notch_enabled=False, notch_hz=50, notch_harmonics=False, main_filter="iir", lowpass_hz=120.0, out_fs=500),
    "reference": dict(kind="bipolar", scope="shaft", pairs=None, groups=None),
    "hfo": dict(enabled=False, preset="ripple", lo=80.0, hi=240.0, out_fs=1000, filter="fir_causal"),
}
HANDLINGS = ("exclude", "zero", "neighbours")  # 掩码 / 置零 / 插值: the three a stretch can be given (each keeps the mask)
HANDLING_MIGRATION = {"keep": "exclude", "hold": "zero", "linear": "neighbours", "bridge": "neighbours"}


def defaults() -> dict:
    return copy.deepcopy(DEFAULTS)


def migrate(cfg: dict, raw: dict | None = None) -> bool:
    """Bring an older table to the five steps (in place): the handlings to the three of 2026-12-07, the old single list of removed contacts to step ②'s. True when
    something changed (the caller saves it; a result made with the old handling becomes stale, as its key says)."""
    changed = False
    for sec in ("stim", "stretch"):
        h = cfg[sec].get("handling")
        if h in HANDLING_MIGRATION:
            cfg[sec]["handling"] = HANDLING_MIGRATION[h]
            changed = True
    old = (raw or {}).get("contacts", {}) if isinstance((raw or {}).get("contacts"), dict) else {}
    if "remove" in old and "remove_bad" not in old:
        cfg["contacts"]["remove_bad"] = list(dict.fromkeys(old["remove"]))
        changed = True
    if "remove" in cfg["contacts"]:
        cfg["contacts"].pop("remove")
        changed = True
    return changed


def to_params(cfg: dict) -> ProcessParams:
    """The processing chain's parameters for this table (the contacts, the stretches' extent and the assessment are not parameters of the chain)."""
    f, r, h, st = cfg["filter"], cfg["reference"], cfg["hfo"], cfg["stim"]
    return ProcessParams(highpass_hz=float(f["highpass_hz"]) if f["highpass_enabled"] else None, notch_hz=float(f["notch_hz"]) if f["notch_enabled"] else None,
                         notch_harmonics=bool(f["notch_harmonics"]), lowpass_hz=float(f["lowpass_hz"]), out_fs=float(f["out_fs"]),
                         montage=MontageSpec(r["kind"], r["scope"], copy.deepcopy(r["pairs"]), copy.deepcopy(r["groups"])),
                         hfo_enabled=bool(h["enabled"]), hfo_preset=h["preset"], hfo_band=(float(h["lo"]), float(h["hi"])) if h["preset"] == "custom" else None,
                         hfo_out_fs=float(h["out_fs"]), main_filter=f["main_filter"], hfo_filter=h["filter"], stim_handling=st["handling"], stim_scope=st["scope"],
                         bad_handling=cfg["stretch"]["handling"])


def from_params(p: ProcessParams, base: dict | None = None) -> dict:
    """A table with these chain parameters (the other sections from ``base`` or the defaults). Used for an older record's ``params.json`` the first time a patient's
    table is made (its handlings are then brought to the three of today by ``migrate``)."""
    cfg = copy.deepcopy(base) if base is not None else defaults()
    f, r, h = cfg["filter"], cfg["reference"], cfg["hfo"]
    f["highpass_enabled"] = p.highpass_hz is not None
    if p.highpass_hz is not None:
        f["highpass_hz"] = float(p.highpass_hz)
    f["notch_enabled"] = p.notch_hz is not None
    if p.notch_hz is not None:
        f["notch_hz"] = int(round(p.notch_hz))
    f.update(notch_harmonics=bool(p.notch_harmonics), lowpass_hz=float(p.lowpass_hz), out_fs=_num(p.out_fs), main_filter=p.main_filter)
    r.update(kind=p.montage.kind, scope=p.montage.scope, pairs=copy.deepcopy(p.montage.pairs), groups=copy.deepcopy(p.montage.groups))
    h.update(enabled=bool(p.hfo_enabled), preset=p.hfo_preset, out_fs=_num(p.hfo_out_fs), filter=p.hfo_filter)
    if p.hfo_band:
        h["lo"], h["hi"] = float(p.hfo_band[0]), float(p.hfo_band[1])
    cfg["stim"].update(handling=p.stim_handling, scope=p.stim_scope)
    cfg["stretch"]["handling"] = p.bad_handling
    migrate(cfg)
    return cfg


def _num(x: float):
    return int(x) if float(x).is_integer() else float(x)


# ---------------------------------------------------------------------------------------------------- the two presets (causal / retrospective)
PRESET_CFG_KEYS = ("filter.main_filter", "hfo.filter", "filter.highpass_hz", "filter.lowpass_hz", "filter.out_fs", "hfo.out_fs")


def apply_preset(cfg: dict, name: str) -> dict:
    """A copy of the table with the preset's filters, band and sampling (the reference, HFO on/off and band, the stretches' handling and the contacts stay as they are)."""
    if name not in PRESETS:
        raise ValueError(f"unknown preset {name!r}")
    d = PRESETS[name]
    out = copy.deepcopy(cfg)
    out["filter"].update(main_filter=d["main_filter"], highpass_enabled=True, highpass_hz=d["highpass_hz"], lowpass_hz=d["lowpass_hz"], out_fs=_num(d["out_fs"]),
                         notch_enabled=d["notch_hz"] is not None, notch_harmonics=d["notch_harmonics"])
    out["hfo"].update(filter=d["hfo_filter"], out_fs=_num(d["hfo_out_fs"]))
    return out


def preset_of(cfg: dict) -> str:
    for name, d in PRESETS.items():
        f, h = cfg["filter"], cfg["hfo"]
        if (f["main_filter"], h["filter"], f["highpass_enabled"], float(f["highpass_hz"]), float(f["lowpass_hz"]), float(f["out_fs"]), f["notch_enabled"], float(h["out_fs"])) == \
                (d["main_filter"], d["hfo_filter"], True, d["highpass_hz"], d["lowpass_hz"], d["out_fs"], d["notch_hz"] is not None, d["hfo_out_fs"]):
            return name
    return ""


HFO_CHOICES = (*HFO_PRESETS, "custom")
