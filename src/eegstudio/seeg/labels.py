"""Labels of the sEEG branch: the label store of a record (Qt-free).

The same ``LabelStore`` as the EEG branch (the doctor's LOG/CMT marks, the person's drafts and final segments, the audit trail, undo), with ``modality="seeg"`` so every
final event says what it is about; an event may also name the contacts / shaft it concerns (``LabelStore.set_event_contacts``). Final labels still come only from a
person. Detectors are not offered for sEEG: the models in the package are scalp models (``docs/p23_seeg_survey.md`` 2.4).
"""
from __future__ import annotations

from pathlib import Path

from ..labels.doctor import cmt_marks
from ..labels.store import LabelStore
from .record import SeegRecord

MODALITY = "seeg"


def make_store(record: SeegRecord, folder: str | Path) -> LabelStore:
    ev = record.doctor_events
    return LabelStore(folder, record.duration, ev.get("log", []), grid=1.0 / float(record.fs), doctor_comments=cmt_marks(ev.get("cmt"), record.start_local), modality=MODALITY)
