"""The two starts of a first-round mask (numpy-free, so the viewer, the detector worker and the quality contract can all use it).

A causal detector decides after it has seen a window, and the state it announces applies from the decision on ("no prediction-window decisions"): that is the
mask's ``start`` and it is what GATES the processing (repair, ASR, the filters' resets see the mask only from there). The evidence, though, lies BEFORE the decision
(a flat stretch began when its first sample was flat, an excursion somewhere in the window). A mask that is also an ANNOTATION (what the person looks at, what
the final quality masks, the export and the detectors' NaN-ing use) should cover the evidence: ``lead`` is how many seconds before ``start`` it begins
(0 when there is no earlier evidence: warm-ups, the hold after recovery, manual marks). ``annotated`` turns the one into the other.
"""
from __future__ import annotations

QC_VERSION = 4  # the rules of the first quality round (1: flat / saturation at the digital rails; 2: + clip level from the data, common-mode flag, lead; 3: clipping sample by sample; 4: uV gains corrected for the 198-contact sEEG files, results of the old gain are stale)


def annotated(masks: list[dict]) -> list[dict]:
    """Copies of the masks as annotations: ``start`` moved back by ``lead`` (never before 0), ``gate_start`` keeps the causal start, ``lead`` is then 0, so the
    result is final (a second call changes nothing)."""
    out = []
    for m in masks:
        lead = float(m.get("lead", 0.0) or 0.0)
        if lead > 0.0:
            out.append(dict(m, start=max(0.0, m["start"] - lead), gate_start=m["start"], lead=0.0))
        else:
            out.append(m)
    return out
