"""Where the models are: the package's ``models`` folder (``EEGSTUDIO_MODELS``, set by the launchers of the packaged program) or the development locations.

Packaged layout (see ``tools/build_package.py``):
    models/eventnet/src/eventnet/   EventNet code + model.pth (MIT, distributed)
    models/dino_eeg/code/           the contents of DINO-EEG-main/2_dino_eeg (not distributed: no licence)
    models/dino_eeg/checkpoint.pth  the DINO-EEG weights (not distributed)
A new model adds its folder here and a function like the ones below (see the technical manual, chapter 8).
"""
from __future__ import annotations

import os
from pathlib import Path

DEV_EVENTNET = r"D:/Projects/Motion/Epilepsy/DetectionModels/RobustSeiz-main/Model/EventNet/eventnet/src"
DEV_DINO_REPO = r"D:/Projects/Motion/Epilepsy/DetectionModels/DINO_EEG/DINO-EEG-main/2_dino_eeg"
DEV_DINO_WEIGHTS = r"D:/Projects/Motion/Epilepsy/DetectionModels/DINO_EEG/DINO_EEG.pth"


def models_root() -> Path | None:
    env = os.environ.get("EEGSTUDIO_MODELS")
    return Path(env) if env else None


def _pick(packaged: str, dev: str) -> Path:
    root = models_root()
    return root / packaged if root is not None else Path(dev)


def eventnet_src() -> Path:
    """The folder that contains the ``eventnet`` package (put on sys.path)."""
    return _pick("eventnet/src", DEV_EVENTNET)


def dino_repo() -> Path:
    """The folder that contains the official ``models/dino`` package (put on sys.path)."""
    return _pick("dino_eeg/code", DEV_DINO_REPO)


def dino_weights() -> Path:
    return _pick("dino_eeg/checkpoint.pth", DEV_DINO_WEIGHTS)


def required_files(name: str) -> list[Path]:
    """The files a model needs to run (checked without importing torch)."""
    if name == "EventNet":
        src = eventnet_src() / "eventnet"
        return [src / "utils.py", src / "architecture.py", src / "model.pth"]
    if name == "DINO-EEG":
        return [dino_repo() / "models" / "dino" / "dino.py", dino_weights()]
    raise KeyError(name)
