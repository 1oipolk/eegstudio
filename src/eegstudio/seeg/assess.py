"""Step ② of the sEEG branch: the quality of every contact over the WHOLE patient timeline (Qt-free), from the aids of each record (``seeg/quality.py``: computed once per
record; this aggregation is instant, so thresholds can be changed freely).

Per record and contact, the bad stretches are the union of:

* **hard faults**, to the sample: saturation (|count| at the rail) and flat runs (``marks.npz`` of the aids);
* **soft outliers**, per 10 s segment: the contact is an outlier among all contacts (robust z beyond ``quality.z_limit``) for at least ``quality.min_soft`` of four
  kinds of evidence: amplitude (std or the 250-500 Hz level: both grow with the amplitude, so they are ONE vote), 50 Hz, spectral slope, neighbour correlation; or
  (``quality.nbcorr_alone``) for the neighbour correlation alone (it fits neither neighbour on its shaft: a broken or loose contact). **Amplitude alone never makes a
  stretch bad**: in a seizure a contact's amplitude can be 8 times its usual one (and its high frequencies with it), but it stays correlated with its neighbours;
* **short bursts**, per short window (1 s by default): the step between samples or the std is far above the contact's own usual level (robust z against its own
  windows beyond ``quality.jump_z``) AND the contact does not follow its neighbours in that window (its neighbour correlation is an outlier, below -``z_limit``/2, among
  the contacts).

Stimulation windows (step ①: from the log, with its margins) are left out: they are not a fault of the contact and do not count in its time. So are **events of the
whole recording**: moments when more than half of the contacts have a hard fault at once (in the 5-6 data every record begins with ~1 s in which all contacts are flat:
the amplifier starting); they are marked on every contact (``common``) for step ④, but count in no contact's share. A contact's **bad-time
share** is its bad seconds over its assessed seconds on every record of the timeline where it exists; contacts above ``contacts.bad_share_max`` (or with hard faults
above ``contacts.hard_share_max``) are the candidates for removal (step ③).
"""
from __future__ import annotations

import hashlib
import json
import warnings
from dataclasses import dataclass, field

import numpy as np

from . import marks as mk
from .quality import Quality, _neighbours, _rz
from .record import SeegRecord

SOFT_FEATURES = ("std", "line50", "slope", "hf", "nbcorr")
REASON_TEXT = {"saturation": "限幅", "flat": "平直", "soft": "多项特征离群", "nbcorr": "与邻点不相关", "burst": "短时突发", "common": "全部触点同时"}
COMMON_FRACTION = 0.5  # more than this share of the contacts with a hard fault at the same moment: an event of the recording, not of a contact
ASSESS_VERSION = 1
FINE_NB_FLOOR = 0.05  # the smallest spread of the neighbour correlations among contacts in a short window (with z_limit 6: a burst must drop its correlation by >= 0.15)


@dataclass
class RecordAssessment:
    id: str
    duration: float
    contacts: list[str]
    assessed_s: float  # seconds of the record outside stimulation windows and events of the whole recording (the same for every contact)
    spans: dict[str, list[tuple[float, float, str]]] = field(default_factory=dict)  # contact -> bad stretches (start, end in seconds, reasons ";"-joined), stimulation cut out
    seconds: dict[str, dict[str, float]] = field(default_factory=dict)  # contact -> {reason: seconds} (a stretch with two reasons counts for both)
    common: list[tuple[float, float]] = field(default_factory=list)  # events of the whole recording (every contact is marked there; no contact's share counts them)

    def bad_s(self, c: str) -> float:
        return sum(b - a for a, b, _ in self.spans.get(c, ()))

    def hard_s(self, c: str) -> float:
        return self.seconds.get(c, {}).get("_hard", 0.0)

    def to_json(self) -> dict:
        return dict(id=self.id, duration=self.duration, contacts=self.contacts, assessed_s=self.assessed_s, spans={c: [list(s) for s in v] for c, v in self.spans.items()},
                    seconds=self.seconds, common=[list(c) for c in self.common])

    @classmethod
    def from_json(cls, d: dict) -> "RecordAssessment":
        return cls(d["id"], d["duration"], d["contacts"], d["assessed_s"], {c: [tuple(s) for s in v] for c, v in d["spans"].items()}, d.get("seconds", {}),
                   [tuple(c) for c in d.get("common", [])])


def stim_cuts(record: SeegRecord, cfg: dict) -> list[tuple[float, float]]:
    st = cfg["stim"]
    return mk.union([(w["start"], w["end"]) for w in mk.stim_windows(record, (st["margin_before_s"], st["margin_after_s"]), st["open_s"])])


def _merge(spans: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """Overlapping (or touching) stretches joined; their reasons together."""
    out: list[list] = []
    for a, b, r in sorted(spans):
        if out and a <= out[-1][1] + 1e-9:
            out[-1][1] = max(out[-1][1], b)
            out[-1][2] |= set(r.split(";"))
        else:
            out.append([a, b, set(r.split(";"))])
    order = list(REASON_TEXT)
    return [(a, b, ";".join(sorted(rs, key=lambda x: order.index(x) if x in order else 99))) for a, b, rs in out]


def _cut(spans, cuts):
    out = []
    for a, b, r in spans:
        out += [(pa, pb, r) for pa, pb in mk.subtract(a, b, cuts)]
    return out


def common_events(hard: dict[str, list[tuple[float, float]]], n_contacts: int, fraction: float = COMMON_FRACTION) -> list[tuple[float, float]]:
    """The moments when more than ``fraction`` of the contacts have a hard fault at once (a sweep over the fault runs, each contact counted once at a time)."""
    edges = []
    for v in hard.values():
        for a, b in mk.union(v):
            edges += [(a, 1), (b, -1)]
    out, n, start = [], 0, None
    need = fraction * n_contacts
    for t, d in sorted(edges, key=lambda e: (e[0], e[1])):
        n += d
        if start is None and n > need:
            start = t
        elif start is not None and n <= need:
            if t > start:
                out.append((start, t))
            start = None
    return mk.union(out)


def assess_record(record: SeegRecord, quality: Quality, cfg: dict) -> RecordAssessment:
    """The bad stretches of one record's contacts (see the module's description)."""
    q = cfg["quality"]
    contacts = quality.contacts
    cuts = stim_cuts(record, cfg)
    dur = record.duration
    spans: dict[str, list] = {c: [] for c in contacts}
    found = quality.marks()  # hard faults
    if found is not None:
        for r, a, b, k in zip(found["row"], found["start"], found["end"], found["kind"]):
            spans[contacts[int(r)]].append((float(a), float(b), mk.KINDS[int(k)]))
    common = common_events({c: [(a, b) for a, b, _ in _cut(v, cuts)] for c, v in spans.items()}, len(contacts))
    cuts = mk.union(cuts + common)  # (an event of the whole recording is left out like a stimulation)
    feats = quality.features
    seg_s = float(quality.info.get("seg_s", 10.0))
    nseg = int(quality.info["segments"])
    in_stim = np.zeros(nseg, bool)
    for a, b in cuts:
        in_stim[max(int(a // seg_s), 0):min(int(b // seg_s) + 1, nseg)] = True
    lim = float(q["z_limit"])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out_of = {}
        for f in SOFT_FEATURES:
            v = np.where(in_stim[None, :], np.nan, feats[f])  # (stimulation segments are not compared at all)
            z = _rz(f, v)
            out_of[f] = ({"nbcorr": -z, "slope": np.abs(z)}.get(f, z) > lim) & np.isfinite(z)
        votes = (out_of["std"] | out_of["hf"]).astype(int) + out_of["line50"] + out_of["slope"]  # (amplitude: one vote)
        burst = None
        fine = quality.fine
        if fine is not None:
            fs_ = float(fine["fine_s"])
            jump = fine["fine_jump"].astype(np.float32)
            std = fine["fine_std"].astype(np.float32)
            nbc = fine["fine_nbcorr"].astype(np.float32)
            nw = jump.shape[1]
            w_in_stim = np.zeros(nw, bool)
            for a, b in cuts:
                w_in_stim[max(int(a // fs_), 0):min(int(b // fs_) + 1, nw)] = True
            jump[:, w_in_stim] = np.nan
            std[:, w_in_stim] = np.nan
            nbc[:, w_in_stim] = np.nan

            def own_z(v):  # against the contact's own windows (its usual level)
                med = np.nanmedian(v, axis=1, keepdims=True)
                mad = 1.4826 * np.nanmedian(np.abs(v - med), axis=1, keepdims=True)
                return (v - med) / np.maximum(mad, 1e-3 + 0.05 * np.abs(med))

            loud = (own_z(jump) > float(q["jump_z"])) | (own_z(std) > float(q["jump_z"]))
            med = np.nanmedian(nbc, axis=0)
            mad = 1.4826 * np.nanmedian(np.abs(nbc - med), axis=0)
            znb = (nbc - med) / np.maximum(mad, FINE_NB_FLOOR)  # (in one short window the contacts' correlations are close together: a floor on the spread, so chance does not count)
            alone = znb < -lim / 2
            burst = loud & alone & np.isfinite(znb)
            for i, c in enumerate(contacts):
                for k in np.flatnonzero(burst[i]):
                    spans[c].append((k * fs_, min((k + 1) * fs_, dur), "burst"))
        per = None if burst is None else max(int(round(seg_s / float(fine["fine_s"]))), 1)
        # the neighbour correlation counts against a contact only where at least one of its neighbours is itself fine in that segment AND fits one of ITS neighbours:
        # then not fitting that neighbour is this contact's fault. A good contact next to a bad one (an end contact of a shaft has only one) does not fit it either, but
        # that neighbour fits nobody: the fault is the neighbour's, not this one's
        plain_bad = votes >= int(q["min_soft"])
        if per is not None:
            plain_bad |= burst[:, :nseg * per].reshape(len(contacts), nseg, per).any(axis=2) if burst.shape[1] >= nseg * per else plain_bad
        for c, v in spans.items():  # hard faults so far
            i = contacts.index(c)
            for a, b, _ in v:
                plain_bad[i, max(int(a // seg_s), 0):min(int(b // seg_s) + 1, nseg)] = True
        nbrs = _neighbours(contacts)
        fits_some = np.zeros_like(plain_bad)
        for i, ns in enumerate(nbrs):
            for j in ns:
                fits_some[i] |= ~plain_bad[j] & ~out_of["nbcorr"][j]
        nb_low = out_of["nbcorr"] & fits_some
        votes = votes + nb_low
        soft = (votes >= int(q["min_soft"])) | (nb_low if q["nbcorr_alone"] else False)
        for i, c in enumerate(contacts):
            for k in np.flatnonzero(soft[i]):
                if per is not None and burst[i, k * per:(k + 1) * per].any():
                    continue  # (a short burst made this segment an outlier: the burst's own seconds are marked, not the whole segment)
                why = "nbcorr" if nb_low[i, k] and votes[i, k] < int(q["min_soft"]) else "soft"
                spans[c].append((k * seg_s, min((k + 1) * seg_s, dur), why))
    out: dict[str, list] = {}
    seconds: dict[str, dict[str, float]] = {}
    for c in contacts:
        cut = _cut(spans[c], cuts)
        m = _merge(cut)
        if m:
            out[c] = m
            sec: dict[str, float] = {}  # per reason, before the reasons are merged (a stretch of one reason inside a longer one of another counts its own length)
            for r in {x for _, _, rs in cut for x in rs.split(";")}:
                sec[r] = sum(b - a for a, b in mk.union([(a, b) for a, b, rs in cut if r in rs.split(";")]))
            sec["_hard"] = sum(b - a for a, b in mk.union([(a, b) for a, b, rs in cut if {"saturation", "flat"} & set(rs.split(";"))]))
            seconds[c] = {k: round(v, 3) for k, v in sec.items()}
    assessed = dur - sum(b - a for a, b in cuts)
    return RecordAssessment(record.id, dur, list(contacts), round(assessed, 3), out, seconds, [(round(a, 4), round(b, 4)) for a, b in common])


def timeline(items: list[RecordAssessment], cfg: dict) -> dict:
    """The patient's contacts over all records: {contacts: [{name, share, hard_share, bad_s, hard_s, assessed_s, records, reasons{...}, per_record{id: share}, candidate,
    why}], candidates: [names, highest share first]}."""
    c = cfg["contacts"]
    names: list[str] = []
    for it in items:
        names += [n for n in it.contacts if n not in names]
    rows = []
    for n in names:
        have = [it for it in items if n in it.contacts]
        assessed = sum(it.assessed_s for it in have)
        bad, hard = sum(it.bad_s(n) for it in have), sum(it.hard_s(n) for it in have)
        reasons: dict[str, float] = {}
        for it in have:
            for k, v in it.seconds.get(n, {}).items():
                if not k.startswith("_"):
                    reasons[k] = reasons.get(k, 0.0) + v
        share = bad / assessed if assessed > 0 else 0.0
        hard_share = hard / assessed if assessed > 0 else 0.0
        cand = share > c["bad_share_max"] or hard_share > c["hard_share_max"]
        why = []
        if share > c["bad_share_max"]:
            why.append(f"坏时间 {share * 100:.0f} %")
        if hard_share > c["hard_share_max"]:
            why.append(f"硬故障 {hard_share * 100:.1f} %")
        rows.append(dict(name=n, share=round(share, 4), hard_share=round(hard_share, 4), bad_s=round(bad, 1), hard_s=round(hard, 1), assessed_s=round(assessed, 1),
                         records=len(have), reasons={k: round(v, 1) for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])},
                         per_record={it.id: round(it.bad_s(n) / it.assessed_s, 4) if it.assessed_s > 0 else 0.0 for it in have}, candidate=cand, why="，".join(why)))
    cands = [r["name"] for r in sorted((r for r in rows if r["candidate"]), key=lambda r: -r["share"])]
    return dict(contacts=rows, candidates=cands, records=[it.id for it in items], assessed_s=round(sum(it.assessed_s for it in items), 1))


def removed_contacts(tl: dict | None, cfg: dict) -> list[str]:
    """The contacts removed for the whole timeline: those the person ticked (``contacts.remove``). The candidates over the thresholds are suggestions only: they are
    never ticked for the person (2026-12-04: "the automatic judgement is an aid, the person's judgement matters most")."""
    return list(dict.fromkeys(cfg["contacts"]["remove"]))


def removed_in(rid: str, removed: list[str], cfg: dict, contacts: list[str]) -> list[str]:
    """The contacts removed in one record: the timeline's, minus the ones this record keeps, plus the ones only this record removes (``contacts.exceptions``)."""
    ex = cfg["contacts"]["exceptions"].get(rid, {})
    keep = set(ex.get("keep", []))
    out = [n for n in removed if n not in keep and n in contacts]
    return out + [n for n in ex.get("remove", []) if n in contacts and n not in out]


HARD_REASONS = frozenset({"saturation", "flat", "common"})  # faults of the signal itself (drawn dark red); the others are statistical (light red)


def draw_class(reason: str) -> str:
    """How a stretch is drawn: ``invalid`` (a hard fault among its reasons: saturation, flat, every contact at once) or ``soft`` (only statistical reasons)."""
    return "invalid" if set(reason.split(";")) & HARD_REASONS else "soft"


def stretch_marks(it: RecordAssessment, removed: list[str]) -> list[dict]:
    """The bad stretches left on the contacts that stay (step ②'s marks), as marks of the viewer (``reason``: every reason, ``;``-separated; ``draw``: the colour)."""
    out = []
    for c, v in it.spans.items():
        if c in removed:
            continue
        for a, b, r in v:
            out.append(dict(channel=c, start=a, end=b, status="invalid", reason=r, source="assess", draw=draw_class(r)))
    for a, b in it.common:  # events of the whole recording: on every contact that stays
        out += [dict(channel=c, start=a, end=b, status="invalid", reason="common", source="assess", draw="invalid") for c in it.contacts if c not in removed]
    return out


def key(items_keys: list[str], cfg: dict) -> str:
    """What the timeline's assessment depends on: the records' aids and the thresholds of steps ① and ②."""
    st = {k: cfg["stim"][k] for k in ("margin_before_s", "margin_after_s", "open_s")}  # (how the stimulation is handled does not change what is assessed: only its windows)
    return hashlib.sha1(json.dumps([ASSESS_VERSION, items_keys, st, cfg["quality"]], sort_keys=True, default=str).encode()).hexdigest()[:16]
