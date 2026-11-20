"""Which graphics adapter draws the window (Windows, Direct3D 11).

Qt's D3D11 backend takes the first adapter DXGI lists unless ``QT_D3D_ADAPTER_INDEX`` says otherwise; on a machine with an integrated GPU first that is
the integrated one, even when a discrete GPU is there. ``adapters()`` lists them the same way Qt does (``IDXGIFactory1::EnumAdapters1``, so the index is
the one Qt understands); ``apply()`` sets the choice before the first window is created. The person's choice ("auto" = the discrete GPU if there is one) is
kept in the user's folder (``~/.eegstudio/settings.json``) and takes effect at the next start.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
from pathlib import Path

SETTINGS = Path.home() / ".eegstudio" / "settings.json"
KIND_NAMES = {"discrete": "独立显卡", "integrated": "核显", "software": "软件渲染"}


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _DESC1(ctypes.Structure):
    _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint), ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", _LUID),
                ("Flags", ctypes.c_uint)]


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


_IID_FACTORY1 = _GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
_ENUM_ADAPTERS1, _GET_DESC1, _RELEASE = 12, 10, 2  # vtable slots: IDXGIFactory1::EnumAdapters1, IDXGIAdapter1::GetDesc1, IUnknown::Release


def _call(obj, slot, restype, argtypes, *args):
    """A COM method by its vtable slot (``argtypes`` after the object pointer)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[slot])
    return fn(obj, *args)


def adapters() -> list[dict]:
    """The graphics adapters in Qt's order: index, name, vendor, dedicated memory (MB), kind ("discrete" | "integrated" | "software"). [] where DXGI is not
    available (not Windows)."""
    if sys.platform != "win32":
        return []
    try:
        dxgi = ctypes.WinDLL("dxgi")
        factory = ctypes.c_void_p()
        if dxgi.CreateDXGIFactory1(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory)) != 0:
            return []
        out, i = [], 0
        while True:
            ad = ctypes.c_void_p()
            if _call(factory, _ENUM_ADAPTERS1, ctypes.c_long, (ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)), i, ctypes.byref(ad)) != 0:  # DXGI_ERROR_NOT_FOUND
                break
            d = _DESC1()
            _call(ad, _GET_DESC1, ctypes.c_long, (ctypes.POINTER(_DESC1),), ctypes.byref(d))
            _call(ad, _RELEASE, ctypes.c_ulong, ())
            software = bool(d.Flags & 2) or d.VendorId == 0x1414
            mb = d.DedicatedVideoMemory // (1 << 20)
            out.append(dict(index=i, name=d.Description, vendor=d.VendorId, dedicated_mb=int(mb), luid=(d.AdapterLuid.HighPart, d.AdapterLuid.LowPart), software=software))
            i += 1
        _call(factory, _RELEASE, ctypes.c_ulong, ())
    except (OSError, AttributeError, ValueError):
        return []
    best = max((a["dedicated_mb"] for a in out if not a["software"]), default=0)
    for a in out:
        a["kind"] = "software" if a["software"] else "discrete" if (a["vendor"] == 0x10DE or (a["dedicated_mb"] >= 2048 and a["dedicated_mb"] == best)) else "integrated"
        a["text"] = f"{a['name']}（{KIND_NAMES[a['kind']]}" + (f"，{round(a['dedicated_mb'] / 1024)} GB 显存" if a["dedicated_mb"] >= 1024 else "") + "）"
    return out


def unique(ads: list[dict]) -> list[dict]:
    """One entry per adapter for the person to choose from (DXGI may list the same GPU twice); the first index is kept, software rendering is left out."""
    seen, out = set(), []
    for a in ads:
        key = (a["name"], a["dedicated_mb"])
        if key not in seen and not a["software"]:
            seen.add(key)
            out.append(a)
    return out


def load_choice() -> str:
    try:
        return str(json.loads(SETTINGS.read_text(encoding="utf-8")).get("gpu", "auto"))
    except (OSError, ValueError):
        return "auto"


def save_choice(choice: str) -> None:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    except (OSError, ValueError):
        data = {}
    data["gpu"] = str(choice)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def pick(ads: list[dict], choice: str = "auto") -> dict | None:
    """The adapter for a choice: "auto" = a discrete GPU if there is one, else the first hardware adapter; a number = that index (if it exists)."""
    hw = [a for a in ads if not a["software"]]
    if choice not in ("auto", ""):
        for a in ads:
            if str(a["index"]) == str(choice):
                return a
    return next((a for a in hw if a["kind"] == "discrete"), hw[0] if hw else None)


def apply(choice: str | None = None) -> dict:
    """Before the first window: tell Qt which adapter to use. A ``QT_D3D_ADAPTER_INDEX`` set by the person (environment) wins. Returns what was decided:
    dict(adapters, chosen (adapter or None), choice, by ("environment" | "setting" | "auto" | "none"))."""
    ads = adapters()
    choice = load_choice() if choice is None else str(choice)
    if os.environ.get("QT_D3D_ADAPTER_INDEX"):
        idx = os.environ["QT_D3D_ADAPTER_INDEX"]
        return dict(adapters=ads, chosen=next((a for a in ads if str(a["index"]) == idx), None), choice=choice, by="environment")
    chosen = pick(ads, choice)
    if chosen is None:
        return dict(adapters=ads, chosen=None, choice=choice, by="none")
    os.environ.setdefault("QSG_RHI_BACKEND", "d3d11")
    if os.environ["QSG_RHI_BACKEND"].lower() in ("d3d11", "d3d12"):
        os.environ["QT_D3D_ADAPTER_INDEX"] = str(chosen["index"])
    return dict(adapters=ads, chosen=chosen, choice=choice, by="auto" if choice in ("auto", "") else "setting")


# ---------------------------------------------------------------------------------------------------- Qt side
def backend(info: dict):  # pragma: no cover - needs Qt
    """A QObject for the window: what draws it now, the choices, and the person's choice (saved; used at the next start)."""
    from PyQt6.QtCore import QObject, pyqtProperty, pyqtSignal, pyqtSlot

    class GpuBackend(QObject):
        changed = pyqtSignal()

        def __init__(self):
            super().__init__()
            self._info = info
            self._choice = load_choice()

        @pyqtProperty(str, notify=changed)
        def current(self):
            c = self._info.get("chosen")
            how = {"environment": "（环境变量指定）", "setting": "（你选的）", "auto": "（自动：有独显用独显）"}.get(self._info.get("by"), "")
            return (c["text"] + how) if c else "系统默认"

        @pyqtProperty("QVariantList", constant=True)
        def choices(self):
            return [dict(id="auto", text="自动（有独显用独显）")] + [dict(id=str(a["index"]), text=a["text"]) for a in unique(self._info.get("adapters", []))]

        @pyqtProperty(int, notify=changed)
        def choiceIndex(self):
            ids = [c["id"] for c in self.choices]
            return ids.index(self._choice) if self._choice in ids else 0

        @pyqtProperty(bool, notify=changed)
        def restartNeeded(self):
            c = self._info.get("chosen")
            want = pick(self._info.get("adapters", []), self._choice)
            return c is not None and want is not None and want["index"] != c["index"]

        @pyqtSlot(str)
        def setChoice(self, choice):
            try:
                save_choice(choice)
                self._choice = choice
            except OSError:
                pass
            self.changed.emit()

    return GpuBackend()
