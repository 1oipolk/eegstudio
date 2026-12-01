"""What a label is about: the scalp EEG, the sEEG contacts, or both (Qt-free).

One label set per recording (``PLAN_SEEG.md``: the doctor's marks, the person's segments, the review state are the recording's, not a branch's), each final event carries its
modality. ``""`` is the value the store wrote before the sEEG branch existed (scalp EEG). An event can be *both* when it holds for both leads of the same recording (an onset seen
on the scalp and on the contacts): that is only offered for a recording whose two branches are both on (``recordings.Recording.pairable``), because it says "the same clock".
"""
from __future__ import annotations

EEG, SEEG, BOTH = "eeg", "seeg", "both"
MODALITIES = (EEG, SEEG, BOTH)
NAMES = {EEG: "EEG", SEEG: "sEEG", BOTH: "两者"}


def norm(m: str | None) -> str:
    """The modality of a stored event: the old empty value is the scalp EEG."""
    m = (m or "").strip().lower()
    return EEG if m in ("", "scalp", "eeg") else m


def applies(m: str | None, branch: str) -> bool:
    """Does an event of modality ``m`` belong to the export / view of ``branch``? Everything does when no branch is asked for."""
    if not branch:
        return True
    return norm(m) in (branch, BOTH)
