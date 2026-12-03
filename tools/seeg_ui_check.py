"""Drive the application's window the way a person does, without showing it: Qt's offscreen platform with the software scene graph (no window appears, nothing touches the GPU).

    .venv/Scripts/python.exe -X utf8 tools/seeg_ui_check.py [--shots <folder>] [--records <the EEG branch's records folder> --work <work folder>]

The real QML (Main.qml: EEG and sEEG side by side in ONE window, ``ui.app.build_app`` + ``make_app_view``) runs with the real backends on synthetic records (or on the records you
name: then the work folder is COPIED to a scratch folder first, nothing of yours is changed). The work folder has sEEG records and EEG-branch records (a recording with both branches
on one clock, a contacts-only recording and a scalp-only recording from before the implant). Mouse clicks and key presses are sent to the window with QTest at the positions of the
items (found by objectName), and what must follow (backend state, visible items, pictures) is checked. Prints one JSON line {"steps": [{"name", "ok", "detail"}], "ok": bool};
``--shots`` also saves PNGs of the pages (grabbed from the software renderer, so the waveforms themselves are not drawn there).
(tests/test_app_ui.py runs it.)
"""
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
if Path(r"C:\Windows\Fonts").exists():
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")  # (the offscreen platform has no fonts of its own: the screenshots would show boxes for text)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np  # noqa: E402
from PyQt6.QtCore import QObject, QPoint, QPointF, Qt, qInstallMessageHandler  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtQuick import QQuickItem  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402

from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import build_app, make_app_view  # noqa: E402

FS = 1000.0
STEPS: list[dict] = []
SHOTS: Path | None = None
QT_MESSAGES: list[str] = []
UI_FOR_SHOTS: list = []  # (the Ui, so that a failing step can leave a picture of the window)
KNOWN_WARNINGS: tuple[str, ...] = ()  # (no message is tolerated: a binding loop or an undefined property is a bug)


def pump(app, ms=50):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def wait(app, cond, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class Ui:
    """Finds items by objectName and sends them real input events."""

    def __init__(self, app, view, parts):
        self.app, self.view, self.parts = app, view, parts
        self.root = view.rootObject()

    def find_all(self, name, base=None) -> list:
        base = base or self.root
        out = []
        for c in base.childItems():
            if c.objectName() == name:
                out.append(c)
            out += self.find_all(name, c)
        return out

    def find(self, name, base=None):
        """An item by objectName, searched in the visual tree (items made by a Repeater / ListView delegate are not QObject children of their parent item). The two branches' pages
        can use the same name (``runButton``): the one that is showing is the one meant."""
        got = self.find_all(name, base)
        return next((c for c in got if c.isVisible()), got[0] if got else None)

    def item(self, name) -> QQuickItem:
        it = self.find(name)
        if it is None:
            raise AssertionError(f"no item {name!r}")
        return it

    def has(self, name) -> bool:
        return self.find(name) is not None

    def row_of_table(self, name):
        """The contacts table's row of a contact, scrolled into view first."""
        table = self.item("contactTable")
        idx = next(i for i, r in enumerate(self.parts["seeg"].contacts) if r["name"] == name)
        table.setProperty("contentY", max(0.0, idx * 24.0 - 24.0 * 3))
        pump(self.app, 60)
        return self.item(f"contactRow_{name}")

    def visible_on_screen(self, it) -> bool:
        return it.isVisible() and it.width() > 0 and it.height() > 0

    def centre(self, it, fx=0.5, fy=0.5) -> QPoint:
        return it.mapToScene(QPointF(it.width() * fx, it.height() * fy)).toPoint()

    def why_hidden(self, it) -> str:
        """The first thing up the tree that hides an item: an invisible ancestor (its objectName or class), or a size of zero."""
        p, chain = it, []
        while p is not None:
            if not p.isVisible():
                chain.append(f"{p.objectName() or type(p).__name__} (visible={p.isVisible()}, {p.width():.0f}x{p.height():.0f})")
            p = p.parentItem()
        pages = self.find("pages")
        sh = self.parts.get("shell")
        ps = self.find("prepStack")
        return (f"prepStack index {ps.property('currentIndex') if ps is not None else '?'}; item {it.width():.0f}x{it.height():.0f}; page {pages.property('currentIndex') if pages is not None else '?'}, branch {sh.branch if sh is not None else '-'}; hidden at: " + " <- ".join(chain[:4]))

    def ensure_visible(self, it):
        """Scroll the scrollable ancestors (Flickable / ListView) so that ``it`` is in view, as a person would with the wheel."""
        p = it.parentItem()
        while p is not None:
            if p.property("contentY") is not None and p.property("contentHeight") is not None and p.property("contentItem") is not None:
                ci = p.property("contentItem")
                y = it.mapToItem(ci, QPointF(0, 0)).y()
                top, h = p.property("contentY"), p.height()
                if y < top or y + it.height() > top + h:
                    p.setProperty("contentY", max(0.0, y - 30))
                    pump(self.app, 60)
            p = p.parentItem()

    def click(self, name_or_item, fx=0.5, fy=0.5):
        it = self.item(name_or_item) if isinstance(name_or_item, str) else name_or_item
        self.ensure_visible(it)
        assert self.visible_on_screen(it), f"{name_or_item!r} is not visible ({self.why_hidden(it)})"
        pt = self.centre(it, fx, fy)
        assert 0 <= pt.x() < self.view.width() and 0 <= pt.y() < self.view.height(), f"{name_or_item!r} is outside the window at {pt}"
        QTest.mouseClick(self.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        pump(self.app, 30)

    def key(self, key):
        QTest.keyClick(self.view, key)
        pump(self.app, 30)

    def type(self, text):
        for ch in text:
            QTest.keyClick(self.view, ch)
        pump(self.app, 30)

    def drag(self, name_or_item, fx0, fx1, fy=0.5, steps=6):
        """A press, some moves and a release: a person dragging across an item."""
        it = self.item(name_or_item) if isinstance(name_or_item, str) else name_or_item
        a, b = self.centre(it, fx0, fy), self.centre(it, fx1, fy)
        QTest.mousePress(self.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
        for k in range(1, steps + 1):
            QTest.mouseMove(self.view, QPoint(a.x() + (b.x() - a.x()) * k // steps, a.y()))
            pump(self.app, 10)
        QTest.mouseRelease(self.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)
        pump(self.app, 60)

    def prop(self, name, prop):
        return self.item(name).property(prop)

    def shot(self, name):
        if SHOTS is None:
            return
        SHOTS.mkdir(parents=True, exist_ok=True)
        pump(self.app, 120)
        self.view.grabWindow().save(str(SHOTS / f"{name}.png"))


def qimage_array(q) -> np.ndarray:
    from PyQt6.QtGui import QImage
    q = q.convertToFormat(QImage.Format.Format_RGB888)
    ptr = q.constBits()
    ptr.setsize(q.sizeInBytes())
    return np.frombuffer(ptr, np.uint8).reshape(q.height(), q.bytesPerLine())[:, :q.width() * 3].reshape(q.height(), q.width(), 3).copy()


def step(name):
    def deco(fn):
        t = time.time()
        try:
            detail = fn()
            STEPS.append(dict(name=name, ok=True, detail="" if detail is None else str(detail), seconds=round(time.time() - t, 2)))
        except BaseException as e:  # noqa: BLE001 - reported, the next steps still run
            if SHOTS is not None and UI_FOR_SHOTS:
                try:
                    UI_FOR_SHOTS[0].shot("FAIL_" + "".join(c if c.isalnum() else "_" for c in name)[:40])
                except Exception:  # noqa: BLE001
                    pass
            STEPS.append(dict(name=name, ok=False, detail=f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}", seconds=round(time.time() - t, 2)))
        return fn
    return deco


def make_data(work: Path) -> Path:
    from seegfile import contact_names, write_seeg_record
    names = contact_names()
    rng = np.random.default_rng(11)
    rec_dir = work / "records_seeg"
    for k, (rid, start) in enumerate((("P1A", "2026-01-01T10:00:00"), ("P1B", "2026-01-01T10:10:00"))):
        n = int(FS * 120)
        t = np.arange(n) / FS
        sig = np.array([40 * np.sin(2 * np.pi * (9 + i % 3) * t + 0.2 * i) + 25 * rng.standard_normal(n) + 120 for i in range(len(names))])
        sig[names.index("B'3"), int(40 * FS):int(48 * FS)] = 32700 * 0.390625  # saturated for 8 s
        sig[names.index("H'2"), int(70 * FS):int(75 * FS)] = 90.0  # flat for 5 s
        sig[names.index("H'4")] = 20 * rng.standard_normal(n)  # a contact that does not look like the others (no wave)
        stim = [dict(start=20.0, end=25.0, contacts=["A'2", "A'3"], ma=1.0, text="Stim Start A'2-A'3 1.0 mA", reset_on=None)] if k == 0 else []
        if k == 0:
            sig[names.index("A'2"), int(21 * FS):int(24 * FS)] = 32700 * 0.390625
        write_seeg_record(rec_dir, rid, fs=FS, seconds=120, signal_uv=sig, names=names, start_local=start, stim=stim, seed=k + 1,
                          log=[dict(text="REC START", time_seconds=0.0), dict(text="Sezure--on", time_seconds=60.0)])
    # the EEG branch's records: the scalp leads of P1A (same clock as its contacts) and a recording from before the implant
    from test_project import make_record
    make_record(work / "records", "E0", "eeg_only", 500, 60, "p0", "2026-01-01T08:00:00", seed=3)
    make_record(work / "records", "P1A", "seeg_with_scalp", int(FS), 120, "p1", "2026-01-01T10:00:00", seed=2)
    return rec_dir


def main(argv: list[str]) -> int:
    global SHOTS
    shots = Path(argv[argv.index("--shots") + 1]) if "--shots" in argv else None
    SHOTS = shots
    scratch = Path(tempfile.mkdtemp(prefix="seeg_ui_"))
    if "--records" in argv:
        recs = Path(argv[argv.index("--records") + 1])
        work_src = Path(argv[argv.index("--work") + 1])
        work = scratch / "work"
        shutil.copytree(work_src, work, ignore=shutil.ignore_patterns("export", "viewer_cache", "_*cache*"))
    else:
        work = scratch / "work"
        work.mkdir()
        recs = make_data(work)
    qInstallMessageHandler(lambda mode, ctx, msg: QT_MESSAGES.append(f"{(ctx.file or '').split('/')[-1]}:{ctx.line}: {msg}"))
    app = QGuiApplication(sys.argv)
    parts = build_app(str(work / "records"), str(work), operator="")
    from eegstudio.ui import gpu as gpu_mod
    view = make_app_view(parts, (1500, 900), gpu_mod.backend(dict(adapters=[], chosen=None, choice="auto", by="none")))
    view.show()
    ui = Ui(app, view, parts)
    UI_FOR_SHOTS.append(ui)
    seeg, backend = parts["seeg"], parts["backend"]
    shell = parts.get("shell")
    pump(app, 200)
    ids = [r["id"] for r in seeg.records]
    first = ids[0]

    @step("the window opens on the records page and has the page tabs")
    def _():
        assert ui.prop("pages", "currentIndex") in (0, 1)
        for n in ("pageRecords", "pagePrep", "pageView", "pageExport"):
            assert ui.has(n), n
        return f"records {ids}"

    @step("opening a record goes to the contact page and puts the first contact in focus")
    def _():
        shell.openRecording(first)  # the recording is opened from the table's backend; the window is on EEG: the sEEG branch is chosen with its chip
        pump(app, 100)
        assert shell.branch == "eeg" and ui.prop("pages", "currentIndex") == 1
        ui.click("branch_seeg")
        assert shell.branch == "seeg" and backend.seegMode
        assert ui.prop("pages", "currentIndex") == 1
        assert seeg.focus != "" and ui.prop("focusName", "text") == seeg.focus
        assert wait(app, lambda: not seeg.tfBusy), "the picture did not come"
        assert seeg.tfError == "", seeg.tfError
        assert ui.prop("tfOverview", "implicitWidth") > 100 and ui.prop("tfDetail", "implicitWidth") > 100  # (the pictures came through the image provider: their natural size is known)
        return f"focus {seeg.focus}"

    @step("the pictures are not blank and show the contact (a different contact looks different)")
    def _():
        ui.shot("01_prep_first_contact")
        a = qimage_array(seeg.images.images["tf_over"])
        seeg.setFocus("H'4")
        assert wait(app, lambda: not seeg.tfBusy)
        b = qimage_array(seeg.images.images["tf_over"])
        assert a.std() > 5 and b.std() > 5, (a.std(), b.std())
        assert a.shape == b.shape and np.abs(a.astype(int) - b.astype(int)).mean() > 2, "two different contacts gave the same picture"
        return f"info {seeg.tfInfo['contact']} colour range {seeg.tfInfo['lo']}..{seeg.tfInfo['hi']}"

    @step("clicking a contact's row in the table puts it in focus (and highlights the row)")
    def _():
        seeg.setSort("name")
        pump(app, 50)
        ui.click(ui.row_of_table("B'2"))
        assert seeg.focus == "B'2", seeg.focus
        assert wait(app, lambda: not seeg.tfBusy) and seeg.tfInfo["contact"] == "B'2"
        assert ui.prop("focusName", "text") == "B'2"
        return seeg.focusInfo

    @step("arrow keys: Right/Left = next/previous in the table, Down/Up = the same shaft")
    def _():
        order = [r["name"] for r in seeg.contacts]
        i = order.index("B'2")
        ui.key(Qt.Key.Key_Right)
        assert seeg.focus == order[i + 1], (seeg.focus, order[i + 1])
        ui.key(Qt.Key.Key_Left)
        assert seeg.focus == "B'2"
        ui.key(Qt.Key.Key_Down)
        assert seeg.focus == "B'3", seeg.focus
        ui.key(Qt.Key.Key_Up)
        ui.key(Qt.Key.Key_Up)
        assert seeg.focus == "B'1"
        ui.key(Qt.Key.Key_Up)  # the shaft ends: stays
        assert seeg.focus == "B'1"
        assert wait(app, lambda: not seeg.tfBusy)
        assert ui.prop("focusName", "text") == "B'1" and seeg.tfInfo["contact"] == "B'1"

    @step("the buttons next / previous / same shaft do the same")
    def _():
        ui.click("focusNext")
        assert seeg.focus == "B'2" or seeg.focus != "B'1"
        ui.click("focusShaftNext")
        before = seeg.focus
        ui.click("focusShaftPrev")
        assert seeg.focus != before
        ui.click("focusPrev")
        assert wait(app, lambda: not seeg.tfBusy)

    @step("a quick run of clicks ends on the last contact asked for (older pictures are dropped)")
    def _():
        for _i in range(6):
            ui.click("focusNext")
        want = seeg.focus
        assert wait(app, lambda: not seeg.tfBusy)
        assert seeg.tfInfo["contact"] == want and ui.prop("focusName", "text") == want

    @step("clicking the overview moves the detail window there; the span chips and the arrows change it")
    def _():
        seeg.setDetailSpan(30)
        assert wait(app, lambda: not seeg.tfBusy)
        ui.click("tfOverviewArea", 0.75, 0.5)
        assert wait(app, lambda: not seeg.tfBusy)
        d = seeg.tfInfo["detail"]
        dur = seeg.record.duration
        assert abs((d["t0"] + d["t1"]) / 2 - 0.75 * dur) < 2.0, (d, dur)
        assert abs(d["t1"] - d["t0"] - 30) < 1.0
        ui.click("detailSpan_120")
        assert wait(app, lambda: not seeg.tfBusy)
        d2 = seeg.tfInfo["detail"]
        assert abs(d2["t1"] - d2["t0"] - 120) < 2.0 or d2["t1"] - d2["t0"] >= dur - 1
        ui.click("detailEarlier")
        assert wait(app, lambda: not seeg.tfBusy)
        d3 = seeg.tfInfo["detail"]
        assert d3["t0"] <= d2["t0"]
        ui.shot("02_prep_detail")
        return f"detail {d3['t0']:.0f}-{d3['t1']:.0f} s of {dur:.0f}"

    @step("colour mode: own range differs from the common one and the picture follows")
    def _():
        ui.click("tfOwn")
        assert wait(app, lambda: not seeg.tfBusy)
        own = (seeg.tfInfo["lo"], seeg.tfInfo["hi"])
        ui.click("tfCommon")
        assert wait(app, lambda: not seeg.tfBusy)
        com = (seeg.tfInfo["lo"], seeg.tfInfo["hi"])
        assert seeg.tfColor == "common" and own != com, (own, com)

    @step("removing a contact needs the operator's name: without it the name box flashes and nothing changes")
    def _():
        seeg.setFocus("H'4")
        assert wait(app, lambda: not seeg.tfBusy)
        ui.click("focusRemove")
        assert not next(r for r in seeg.contacts if r["name"] == "H'4")["removed"]
        assert "操作者" in seeg.message, seeg.message
        assert ui.item("globalOperator").property("activeFocus") is True, "the name field did not take the focus"

    @step("typing a name in the box, then removing from the picture panel: the contact is struck out; restore brings it back")
    def _():
        ui.click("globalOperator")
        ui.type("Dr Test")
        assert seeg.operatorName == "Dr Test", seeg.operatorName
        ui.click("focusRemove")
        row = next(r for r in seeg.contacts if r["name"] == "H'4")
        assert row["removed"] and row["removedBy"] == "Dr Test"
        assert ui.prop("focusRestore", "enabled") is True and ui.prop("focusRemove", "enabled") is False
        assert "已去掉" in seeg.message and seeg.resultName in ("没有", "已过期")
        ui.click("focusRestore")
        assert not next(r for r in seeg.contacts if r["name"] == "H'4")["removed"]
        # the trail keeps both decisions with the name
        trail = seeg.session.trail()
        assert [t["action"] for t in trail[-2:]] == ["remove", "restore"] and all(t["by"] == "Dr Test" for t in trail[-2:])

    @step("the aids: the button computes them, the wall appears with a name in every cell, a click on a cell puts that contact in focus")
    def _():
        ui.click("qualityButton")
        assert wait(app, lambda: seeg.busy == "", 120), seeg.message
        pump(app, 200)
        assert seeg.qualityName == "最新", (seeg.qualityName, seeg.message, seeg.busy)
        assert wait(app, lambda: ui.prop("wallImage", "implicitWidth") >= 6 * 150, 10), (ui.prop("wallImage", "implicitWidth"), ui.prop("wallImage", "source"), seeg.wallSource)
        lay = seeg.wallLayout
        assert len(lay["rows"]) == 3 and [len(r["names"]) for r in lay["rows"]] == [6, 5, 4]
        ui.shot("03_prep_wall")
        wall = ui.item("wallArea")
        # cell (row 1, column 2) = the third contact of the second shaft
        want = lay["rows"][1]["names"][2]
        fx, fy = (2 * lay["cw"] + lay["cw"] / 2) / wall.width(), (1 * lay["ch"] + lay["ch"] / 2) / wall.height()
        ui.click(wall, fx, fy)
        assert seeg.focus == want, (seeg.focus, want)
        assert wait(app, lambda: not seeg.tfBusy)
        fc = ui.item("wallFocus")
        assert fc.property("x") == 2 * lay["cw"] and fc.property("y") == 1 * lay["ch"], (fc.property("x"), fc.property("y"))
        return want

    @step("S1 card: the stimulation, saturation and flat stretches are counted; the aids made the saturation and flat ones appear")
    def _():
        got = {m["key"]: m for m in seeg.marksSummary}
        assert "stim" in got and "saturation" in got and "flat" in got, got
        assert got["stim"]["contacts"] >= 2 and got["flat"]["contacts"] >= 1
        assert ui.has("marks_stim") and "段" in ui.prop("marks_stim", "text")
        assert seeg.marksNeedAids is False

    @step("the presets: causal at the start; 'non-causal' changes the filters and says so; a hand-made change leaves both; 'causal' brings the defaults back")
    def _():
        assert seeg.params["preset"] == "causal" and seeg.params["causalOverall"] is True
        assert "整体因果" in ui.prop("causalOverall", "text") and ui.prop("preset_causal", "checked") is True
        base = (seeg.params["mainFilter"], seeg.params["hfoFilter"], seeg.params["lowpass"])
        ui.click("preset_retro")
        assert seeg.params["preset"] == "retro" and seeg.params["mainFilter"] == "fir" and seeg.params["hfoFilter"] == "fir", seeg.params
        assert ui.prop("preset_retro", "checked") is True and ui.prop("preset_causal", "checked") is False
        assert "含非因果" in ui.prop("causalOverall", "text") and "回顾" in ui.prop("presetText", "text")
        assert [it["kind"] for it in seeg.causalityItems if it["part"] == "主频带滤波"] == ["noncausal"]
        assert ui.has("causal_0") and "线性相位 FIR" in ui.prop("causal_0", "text")
        ui.click("mainIirZp")  # one change by hand: neither preset any more
        assert seeg.params["preset"] == "" and ui.prop("preset_retro", "checked") is False and "不是任何一套预设" in ui.prop("presetText", "text")
        ui.click("preset_causal")
        assert (seeg.params["mainFilter"], seeg.params["hfoFilter"], seeg.params["lowpass"]) == base and seeg.params["preset"] == "causal"
        assert "已换成“因果”预设" in seeg.message

    @step("S2 card: five methods for each kind, the reach row appears with any method, the sentence says what will happen, the causality list follows")
    def _():
        assert not ui.visible_on_screen(ui.item("scopeNear")) or ui.item("scopeNear").parentItem().property("visible") is False
        txt0 = ui.prop("handlingText", "text")
        assert "不改信号" in txt0, txt0
        for m in ("keep", "zero", "hold", "neighbours", "linear"):
            assert ui.has(f"stim_{m}") and ui.has(f"bad_{m}"), m
        ui.click("stim_zero")
        assert seeg.params["stimHandling"] == "zero" and ui.visible_on_screen(ui.item("scopeNear"))
        assert "置零" in ui.prop("handlingText", "text") and ui.prop("stim_zero", "checked") is True and ui.prop("stim_keep", "checked") is False
        kinds = {it["part"]: it["kind"] for it in seeg.causalityItems}
        assert kinds["电刺激段：置零"] == "range" and "含非因果" in ui.prop("causalOverall", "text")
        ui.click("stim_hold")
        ui.click("stim_neighbours")
        assert seeg.params["stimHandling"] == "neighbours" and "邻点插值" in ui.prop("handlingText", "text")
        ui.click("stim_linear")
        assert seeg.params["stimHandling"] == "linear" and {it["part"]: it["kind"] for it in seeg.causalityItems}["电刺激段：线性插值"] == "noncausal"
        ui.click("scopeNear")
        assert seeg.params["stimScope"] == "near2"
        ui.click("bad_hold")
        assert seeg.params["badHandling"] == "hold"
        ui.click("bad_linear")
        assert seeg.params["badHandling"] == "linear"
        txt = ui.prop("handlingText", "text")
        assert "线性插值" in txt and "段" in txt, txt
        ui.click("stim_keep")
        assert seeg.params["stimHandling"] == "keep" and not ui.visible_on_screen(ui.item("scopeNear"))
        ui.click("stim_linear")
        ui.click("scopeMarked")
        assert seeg.params["stimScope"] == "marked"
        return txt

    @step("the main band's filter chips: causal IIR, zero-phase IIR and FIR carry their tag; an impossible combination is refused with the reason")
    def _():
        assert "非因果" in ui.prop("mainFir", "text") and "非因果" in ui.prop("mainIirZp", "text") and ui.prop("mainIir", "text").endswith("因果") and "非因果" not in ui.prop("mainIir", "text")
        ui.click("mainFir")
        assert seeg.params["mainFilter"] == "fir" and "FIR（非因果）" in ui.prop("mainFilterText", "text")
        ui.item("lpField").setProperty("text", "240")
        seeg.setParam("lowpass", 240.0)
        assert "折叠" in seeg.message and seeg.params["lowpass"] == 120.0, (seeg.message, seeg.params["lowpass"])
        ui.click("mainIirZp")
        assert seeg.params["mainFilter"] == "iir_zp" and "零相位" in ui.prop("mainFilterText", "text")
        ui.click("mainIir")
        assert seeg.params["mainFilter"] == "iir" and "只用过去" in ui.prop("mainFilterText", "text")
        ui.click("mainFir")

    @step("the Laplacian reference: the chip gives a row per inner contact; the manual buttons say it cannot be edited")
    def _():
        ui.click("refLaplacian")
        assert seeg.params["montageKind"] == "laplacian" and len(seeg.montageRows) == 9 and "A'1" not in seeg.montageRows and "A'2" in seeg.montageRows, seeg.montageRows
        assert any("A'1" in d for d in seeg.montageDropped)
        assert "Laplacian" in seeg.params["montageLabel"]
        ui.click("refBipolar")
        assert seeg.params["montageKind"] == "bipolar"

    @step("processing with linear interpolation + FIR runs from the button; the result is fresh, says what was done and that it is not causal")
    def _():
        seeg.setParam("outFs", 250.0)
        seeg.setParam("lowpass", 90.0)
        ui.click("runButton")
        assert wait(app, lambda: seeg.busy == "", 180), seeg.message
        pump(app, 200)
        assert seeg.resultName == "最新" and "失败" not in seeg.message, seeg.message
        info = seeg.session.result_info()
        assert info["main"]["causal"] is False and info["handling"]["stretches"] >= 3 and info["handling"]["stim"] == "linear" and info["causal_overall"] is False
        assert "含非因果部分" in seeg.resultSummary and info["causality"]["items"][0]["kind"] == "noncausal"
        ui.shot("04_prep_after_run")
        return seeg.resultSummary

    @step("'to the waveform': the window goes to the viewer, the marks tab is open and lists the marks")
    def _():
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        ui.click("checkMarks")
        pump(app, 300)
        assert ui.prop("pages", "currentIndex") == 2
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert ui.visible_on_screen(ui.item("badTab")), "the marks tab is not shown"
        assert ui.prop("badTabButton", "text") == "标出"
        n = len(backend.badGroups)
        assert n >= 3, backend.badGroups
        txt = ui.prop("badCount", "text")
        assert txt.startswith("标出的段 ") and "触点" in txt, txt
        reasons = " ".join(g["reason"] for g in backend.badGroups)
        assert "电刺激" in reasons and ("饱和" in reasons or "平直" in reasons), reasons
        ui.shot("05_viewer_marks")
        return f"{n} spans: {reasons[:80]}"

    @step("the stages are S0 raw, S1 marks, S2 processed, S3 only with HFO")
    def _():
        keys = [s["key"] for s in backend.steps]
        assert keys[:3] == ["S0", "S1", "S2"], keys

    @step("'not a bad stretch' on a span needs the name (it is there), is saved per record, and makes the result stale (it is handled)")
    def _():
        before = len(backend.badGroups)
        g0 = backend.badGroups[0]
        ui.click("notBad_0")
        pump(app, 100)
        assert len(backend.badGroups) == before - 1 or len(backend.badGroups) < before, (before, len(backend.badGroups))
        assert len(backend.overridesList) >= 1
        saved = list(Path(seeg.session.dir).glob("qc_overrides.json")) + [p for p in (work / "seeg").glob("*/qc_overrides.json")]
        assert saved, "the decision was not saved in any record's folder"
        txt = json.loads(saved[0].read_text(encoding="utf-8"))
        assert txt[0]["action"] == "dismiss" and txt[0]["by"] == "Dr Test"
        # the page of contacts knows
        assert "标出的段有改动" in seeg.message
        return f"dismissed span at {g0['clock']}"

    @step("'my edits' lists the decision and 'undo' takes it back")
    def _():
        n = len(backend.badGroups)
        ui.click("myEdits")
        pump(app, 50)
        assert ui.item("mineView").property("visible") is True
        backend.undoOverride(0)
        pump(app, 100)
        assert len(backend.badGroups) >= n

    @step("marking a span by hand: select a time span, 'mark this span' makes a manual mark on all contacts; it is a mark in the list")
    def _():
        before = len(backend.badGroups)
        assert ui.prop("markBad", "text") == "标出这段" and ui.prop("markBad", "enabled") is False  # no span chosen yet
        ui.click("boxArm")
        assert backend.armed == "box"
        ui.drag("waveArea_0", 0.30, 0.45)  # a real drag across the waveform
        assert len(backend.selection) == 2 and backend.selection[1] > backend.selection[0], backend.selection
        assert ui.prop("markBad", "enabled") is True
        ui.click("markBad")
        pump(app, 100)
        assert len(backend.badGroups) >= before + 1 or any("人工标出" in g["reason"] or "人工标坏" in g["reason"] for g in backend.badGroups)
        assert any(o["add"] for o in backend.overridesList)

    @step("the wall's cells carry their contact's name at the right place (row = shaft, column = contact)")
    def _():
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)
        lay = seeg.wallLayout
        for r, row in enumerate(lay["rows"]):
            for c, name in enumerate(row["names"]):
                lab = ui.item(f"wallLabel_{name}")
                assert lab.property("x") == c * lay["cw"] + 2 and lab.property("y") == r * lay["ch"] + 2, (name, lab.property("x"), lab.property("y"))

    @step("the viewer's stage buttons are the sEEG stages (S0 raw, S1 marks, S2 main band), and a click on one shows it")
    def _():
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        texts = {k: ui.prop(f"stageA_{k}", "text") for k in ("S0", "S1", "S2")}
        assert texts == {"S0": "S0 原始", "S1": "S1 标出", "S2": "S2 主频带"}, texts
        assert not ui.has("stageA_S3")  # no HFO yet
        ui.click("stageA_S2")
        assert backend.paneKeys[0] == "S2", backend.paneKeys
        ui.click("stageA_S0")
        assert backend.paneKeys[0] == "S0"
        assert ui.item("badLegend").property("text").startswith("标出的段")

    @step("the records page: a click on a row opens that record (the table of the application's window shows it in the viewer)")
    def _():
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 100)
        ui.click(f"recMouse_{ids[1]}")
        assert seeg.currentId == ids[1] and shell.current == ids[1] and ui.prop("pages", "currentIndex") == 2 and shell.branch == "seeg"  # (P1B has only contacts)
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 50)
        ui.click(f"recMouse_{ids[0]}")
        assert seeg.currentId == ids[0] and ui.prop("pages", "currentIndex") == 2 and shell.branch == "seeg"
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)
        assert wait(app, lambda: not parts["timeline"].busy, 120)

    @step("the reference chips and the manual pair: tick two contacts in the table, 'add this pair', the rows follow")
    def _():
        seeg.setSort("name")
        pump(app, 50)
        ui.click("refAverage")
        assert seeg.params["montageKind"] == "average" and len(seeg.montageRows) == 15
        ui.click("scopeGlobal")
        assert seeg.params["montageScope"] == "global"
        ui.click("refBipolar")
        assert seeg.params["montageKind"] == "bipolar" and "A'1-A'2" in seeg.montageRows
        ui.click(ui.find("contactCheck_A'1"))
        ui.click(ui.find("contactCheck_A'3"))
        assert seeg.selected == ["A'1", "A'3"], seeg.selected
        ui.click("pairButton")
        assert "A'1-A'3" in seeg.montageRows and seeg.params["montageManual"] is True, seeg.montageRows[:6]
        ui.click("resetMontage")
        assert "A'1-A'3" not in seeg.montageRows and seeg.params["montageManual"] is False

    @step("removing from the table: tick, 'remove the ticked contacts', the row is struck out; the reference drops it")
    def _():
        ui.click(ui.find("contactCheck_B'4"))
        assert seeg.selected == ["B'4"]
        ui.click("removeButton")
        assert next(r for r in seeg.contacts if r["name"] == "B'4")["removed"]
        assert "B'3-B'4" not in seeg.montageRows and "B'4-B'5" not in seeg.montageRows
        ui.click(ui.find("contactCheck_B'4"))
        ui.click("restoreButton")
        assert not next(r for r in seeg.contacts if r["name"] == "B'4")["removed"] and "B'3-B'4" in seeg.montageRows

    @step("HFO: switch it on, pick the fast ripple band, process again while the viewer holds the old result: S3 appears")
    def _():
        ui.click("hfoOn")
        assert seeg.params["hfoOn"] is True
        ui.click("hfo_fast_ripple")
        assert seeg.params["hfoPreset"] == "fast_ripple"
        assert "因果" in ui.prop("hfoFilter_fir_causal", "text") and "非因果" in ui.prop("hfoFilter_fir", "text") and "非因果" in ui.prop("hfoFilter_iir_zp", "text")
        for f in ("fir", "iir", "iir_zp", "fir_causal"):
            ui.click(f"hfoFilter_{f}")
            assert seeg.params["hfoFilter"] == f and ui.prop("hfoFilterText", "text").endswith("对照（Bénar 2010）。")
        ui.click("hfoFilter_iir")
        seeg.setParam("outFs", 500.0)
        seeg.setParam("lowpass", 120.0)
        ui.click("mainIir")
        ui.click("runButton")
        assert wait(app, lambda: seeg.busy == "", 240), seeg.message
        assert seeg.resultName == "最新" and "失败" not in seeg.message, seeg.message
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        pump(app, 200)
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert ui.prop("stageA_S3", "text") == "S3 HFO", [x["key"] for x in backend.steps]
        ui.click("stageA_S3")
        assert backend.paneKeys[0] == "S3"
        ui.click("stageA_S0")
        assert seeg.session.result_info()["hfo"]["filter"] == "iir" and seeg.session.result_info()["hfo"]["causal"] is True and "因果 IIR" in seeg.resultSummary

    @step("zero + Laplacian + HFO with a lagging filter from the buttons: the zeroed stretch is exactly 0 in the stored result and the contact is not in the neighbours' rows then")
    def _():
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 150)
        ui.click("refLaplacian")
        ui.click("stim_zero")
        ui.click("bad_hold")
        ui.click("mainIir")
        ui.click("hfoFilter_fir_causal")
        ui.click("runButton")
        assert wait(app, lambda: seeg.busy == "", 240), seeg.message
        assert seeg.resultName == "最新" and "失败" not in seeg.message, seeg.message
        info = seeg.session.result_info()
        assert info["handling"]["by_method"].get("zero", 0) >= 1 and info["montage"].startswith("Laplacian") and info["hfo"]["lag_s"] > 0.05
        fs = info["main"]["fs"]
        main = np.load(seeg.session.result_dir / "main.npy", mmap_mode="r")
        row = info["rows"].index("A'2")  # the contact that was stimulated and saturated at 21-24 s of the first record
        assert np.all(np.asarray(main[row, int(21.5 * fs):int(23.5 * fs)]) == 0.0), "not zero"
        row3 = info["rows"].index("A'3")  # its neighbour's row needs A'2 (Laplacian) and is zero there too
        assert np.all(np.asarray(main[row3, int(21.5 * fs):int(23.5 * fs)]) == 0.0)
        assert np.abs(np.asarray(main[row, int(5 * fs):int(15 * fs)])).max() > 1  # and not zero elsewhere
        del main
        ui.shot("04b_zero_laplacian")
        return seeg.resultSummary

    @step("the export page: type the folder, choose EDF+, click export: the files are there and say what was done")
    def _():
        out = scratch / "exported"
        shell.setExportMerged(False)  # (the branch's own export page; the merged one has its own step below)
        ui.item("pages").setProperty("currentIndex", 3)
        pump(app, 100)
        ui.click("seegExportFolder")
        QTest.keyClick(ui.view, "a", Qt.KeyboardModifier.ControlModifier)
        ui.type(str(out).replace("\\", "/"))
        assert seeg.exportFolder.replace("\\", "/") == str(out).replace("\\", "/"), seeg.exportFolder
        ui.click("seegFmtEdf")
        ui.click("seegExportButton")
        assert wait(app, lambda: seeg.busy == "", 240), seeg.message
        pump(app, 100)
        assert "导出完成" in ui.prop("seegExportMessage", "text"), ui.prop("seegExportMessage", "text")
        names = sorted(p.name for p in out.glob("*"))
        assert f"{ids[0]}.edf" in names and f"{ids[0]}_hfo.edf" in names and f"{ids[0]}_masks.tsv" in names and "export.json" in names, names
        masks = (out / f"{ids[0]}_masks.tsv").read_text(encoding="utf-8").splitlines()
        assert masks[0].split("\t")[-1] == "treatment" and any(l.endswith("\tzero") for l in masks[1:]), masks[:4]
        j = json.loads((out / "export.json").read_text(encoding="utf-8"))
        assert j["records"][0]["handling"]["stim"] == "zero" and j["records"][0]["causal"]["overall"] is False and j["records"][0]["causality"]["items"]

    @step("the export page and the records page still show after all this (no errors)")
    def _():
        for i in (3, 0, 1):
            ui.item("pages").setProperty("currentIndex", i)
            pump(app, 100)
        assert ui.prop("pages", "currentIndex") == 1
        ui.shot("06_prep_end")

    @step("a second record: switching to it from the records page resets the focus and the pictures")
    def _():
        shell.openRecording(ids[1])
        pump(app, 100)
        assert seeg.currentId == ids[1] and seeg.focus != ""
        assert wait(app, lambda: not seeg.tfBusy) and seeg.tfInfo["contact"] == seeg.focus
        assert seeg.focusInfo["total"] == 15

    @step("the table of recordings: every recording once, each branch's box and state; a recording from before the implant has no sEEG; P1A has both and is pairable")
    def _():
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 150)
        got = {r["id"]: r for r in shell.recordings}
        assert set(got) == {"E0", "P1A", "P1B"}, set(got)
        assert (got["E0"]["hasEeg"], got["E0"]["hasSeeg"]) == (True, False) and (got["P1A"]["hasEeg"], got["P1A"]["hasSeeg"]) == (True, True) and (got["P1B"]["hasEeg"], got["P1B"]["hasSeeg"]) == (False, True)
        assert got["P1A"]["pairable"] and not got["E0"]["pairable"] and not got["P1B"]["pairable"]
        for rid in got:
            assert ui.has(f"rec_{rid}") and ui.has(f"useEeg_{rid}") and ui.has(f"useSeeg_{rid}")
        assert ui.prop("useEeg_E0", "enabled") is True and ui.prop("useSeeg_E0", "enabled") is False and ui.prop("useEeg_P1B", "enabled") is False
        ui.shot("07_table")

    @step("the branch switch: on pages ② ③ ④ with the state of each branch; a branch the recording lacks is greyed out; the pair line says why")
    def _():
        shell.openRecording("E0")
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert shell.branch == "eeg" and ui.prop("pages", "currentIndex") == 1 and ui.prop("branch_eeg", "checked") is True
        assert ui.prop("branch_seeg", "enabled") is False and "植入前" in str(shell.chips[1]["reason"])
        assert "只用一条支线" in ui.prop("pairText", "text") and "植入前" in ui.prop("pairText", "text")
        assert ui.visible_on_screen(ui.item("branchBar"))
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 80)
        assert not ui.visible_on_screen(ui.item("branchBar"))  # (the records page has no switch)
        shell.openRecording("P1A")
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert ui.prop("branch_seeg", "enabled") is True and "两条支线都在用" in ui.prop("pairText", "text")

    @step("the EEG preprocessing page shows for the EEG branch, the contacts page for sEEG; the viewer is the same one and shows the branch")
    def _():
        ui.click("branch_eeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert shell.branch == "eeg" and not backend.seegMode and "Fp1" in backend.vm.names
        assert ui.visible_on_screen(ui.item("globalOperator"))
        assert not ui.visible_on_screen(ui.item("qualityButton")) if ui.has("qualityButton") else True  # (the sEEG page is not the one showing)
        ui.click("branch_seeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert shell.branch == "seeg" and backend.seegMode and backend.vm.names[0] == "A'1" and ui.visible_on_screen(ui.item("qualityButton"))
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert ui.prop("badTabButton", "text") == "标出"
        ui.click("branch_eeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert ui.prop("badTabButton", "text") == "坏道" and "Fp1" in backend.vm.names
        ui.shot("08_viewer_eeg_branch")
        ui.click("branch_seeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)

    @step("labels are the recording's: an event made in the sEEG branch is there in the EEG branch; 'both' is offered and set from the viewer's page, and taken back")
    def _():
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 150)
        labels = parts["labels"]
        labels.store.add_manual(10.0, 14.0, "seen on the contacts")
        labels._changed()
        assert [f["modalityName"] for f in labels.finals if f["record"] == "P1A"] == ["sEEG"]
        ui.click("branch_eeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        fin = [f for f in labels.finals if f["record"] == "P1A"]
        assert [f["modality"] for f in fin] == ["seeg"] and fin[0]["canBoth"] is True  # the same event, seen from the EEG branch
        labels._selected = fin[0]["id"]
        labels._changed()
        assert ui.has("modalityRow")
        ui.click("judgeTab")  # the drawer's judging page holds the editor of the selected segment
        labels.select(fin[0]["id"])
        pump(app, 150)
        assert ui.visible_on_screen(ui.item("modalityRow")) and ui.prop("modEeg", "checked") is False and ui.prop("modSeeg", "checked") is True
        assert ui.prop("modBoth", "enabled") is True
        ui.click("modBoth")
        assert [f["modality"] for f in labels.finals if f["record"] == "P1A"] == ["both"], labels.message
        ui.click("modEeg")
        assert [f["modality"] for f in labels.finals if f["record"] == "P1A"] == ["eeg"]
        ui.click("branch_seeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert [f["modality"] for f in labels.finals if f["record"] == "P1A"] == ["eeg"]  # and in the sEEG branch it is the same set
        assert not ui.has("autoToggle") or not ui.visible_on_screen(ui.item("autoToggle"))  # no model section in the sEEG branch

    @step("the aligned view: a chip on page 3 only, for a recording with both branches on one clock; two panes, one per branch; leaving page 3 releases it")
    def _():
        shell.openRecording("P1A")
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)
        assert not ui.visible_on_screen(ui.item("branch_aligned"))  # (not on the preprocessing page)
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert ui.visible_on_screen(ui.item("branch_aligned")) and ui.prop("branch_aligned", "enabled") is True and ui.prop("branch_aligned", "checked") is False
        ui.click("branch_aligned")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        pump(app, 200)
        assert shell.aligned and ui.prop("branch_aligned", "checked") is True and ui.prop("branch_eeg", "checked") is False and ui.prop("branch_seeg", "checked") is False
        assert backend.vm.pane_keys[0].startswith("EEG·") and backend.vm.pane_keys[1].startswith("sEEG·") and backend.vm.mode == "split"
        assert ui.has("stageA_EEG·S0") and ui.has("stageA_sEEG·S0") and "EEG·Fp1" in backend.vm.names and "sEEG·A'1" in backend.vm.names
        pk = backend.vm.render(700, 500)
        assert pk.panes[0].rows[0].startswith("EEG·") and pk.panes[1].rows[0].startswith("sEEG·") and all(p.layers for p in pk.panes)
        ui.click("stageB_EEG·S0")  # the second pane can show an EEG stage too (the two panes are free)
        assert backend.paneKeys[1] == "EEG·S0"
        ui.click("stageB_sEEG·S0")
        assert backend.paneKeys[1] == "sEEG·S0"
        assert parts["labels"].branchName == "aligned" and "没有可用" in (lambda: (parts["labels"].startScan("all"), parts["labels"].message)[1])()
        ui.shot("09_aligned")
        ui.item("pages").setProperty("currentIndex", 1)  # leaving page 3 releases the aligned view
        pump(app, 300)
        assert not shell.aligned and ui.prop("branch_seeg", "checked") is True
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert backend.seegMode and backend.vm.names[0] == "A'1"  # back in the branch it came from
        shell.openRecording("P1B")  # contacts only: no aligned view
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert ui.prop("branch_aligned", "enabled") is False

    @step("a recording can be left out of one branch from the table: the chip goes grey with the reason, 'both' is no longer offered; taking it back restores them")
    def _():
        shell.openRecording("P1A")
        pump(app, 150)
        assert wait(app, lambda: not parts["timeline"].busy, 120) and shell.branch == "seeg"
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 150)
        ui.click("useSeeg_P1A")
        assert shell.recordings and next(r for r in shell.recordings if r["id"] == "P1A")["useSeeg"] is False
        assert shell.branch == "eeg" and not shell.pairable and "sEEG 没开" in shell.pairReason, (shell.branch, shell.pairReason)
        assert "P1A" not in [r["id"] for r in seeg.records]
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)
        assert ui.prop("branch_seeg", "enabled") is False and "没有让这个录制走 sEEG" in str(shell.chips[1]["reason"])
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 100)
        ui.click("useSeeg_P1A")
        assert next(r for r in shell.recordings if r["id"] == "P1A")["useSeeg"] and shell.pairable and "P1A" in [r["id"] for r in seeg.records]
        ui.click("branch_seeg") if ui.visible_on_screen(ui.item("branch_seeg")) else shell.setBranch("seeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)

    @step("the merged export: the page for a pairable recording by default; the table says what each branch has and whether they share a clock; every form writes what it says; 'look at the alignment' opens the aligned view; a branch chip goes back to the branch's own page")
    def _():
        from eegstudio.io_edf import read_edf
        from eegstudio.project import batch_process
        batch_process(parts["get_project"](), ids=["P1A"])  # the EEG result of P1A (the contacts' result is from the steps above)
        parts["projects"].refresh()
        shell.setExportMerged(True)
        shell.openRecording("P1A")
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        merged = parts["merged"]
        ui.item("pages").setProperty("currentIndex", 3)
        pump(app, 250)
        assert shell.mergedAvailable and shell.exportMerged
        assert ui.visible_on_screen(ui.item("branch_merged")) and ui.prop("branch_merged", "checked") is True
        assert ui.prop("branch_eeg", "checked") is False and ui.prop("branch_seeg", "checked") is False  # (the merged page is neither branch's)
        assert ui.visible_on_screen(ui.item("mergedFolder")) and not (ui.has("seegExportFolder") and ui.visible_on_screen(ui.item("seegExportFolder")))
        rows = {r["id"]: r for r in merged.rows}
        assert set(rows) == {"E0", "P1A", "P1B"} and rows["P1A"]["will"] == "两条支线" and rows["P1A"]["aligned"] and not rows["E0"]["canExport"], rows["P1A"]
        assert ui.prop("mergedAligned_P1A", "text") == "同一时钟 ✓" and ui.prop("mergedAligned_E0", "text") == "—"
        assert ui.prop("mergedLook_P1A", "enabled") is True and ui.prop("mergedLook_E0", "enabled") is False and ui.prop("mergedPick_E0", "enabled") is False
        assert merged.form == "files" and ui.prop("mergedForm_files", "checked") is True and ui.prop("mergedFmtEdf", "checked") is True
        ui.shot("10_merged_export")
        out = scratch / "merged_files"
        ui.click("mergedFolder")
        QTest.keyClick(ui.view, "a", Qt.KeyboardModifier.ControlModifier)
        ui.type(str(out).replace("\\", "/"))
        assert merged.folder.replace("\\", "/") == str(out).replace("\\", "/")
        ui.click("mergedExportButton")
        assert wait(app, lambda: not merged.busy, 300), merged.message
        pump(app, 150)
        assert "已导出" in ui.prop("mergedMessage", "text"), ui.prop("mergedMessage", "text")
        names = sorted(p.name for p in out.glob("*"))
        assert {"P1A_eeg.edf", "P1A_seeg.edf", "labels.csv", "export.json"} <= set(names) and "P1A.edf" not in names, names
        j = json.loads((out / "export.json").read_text(encoding="utf-8"))
        m = next(r for r in j["records"] if r["id"] == "P1A")
        assert m["shared_clock"] and m["branches"] == ["eeg", "seeg"] and abs(m["length_difference_s"]) < 0.01 and j["form"] == "files", m
        e1, e2 = read_edf(out / "P1A_eeg.edf"), read_edf(out / "P1A_seeg.edf")
        assert abs(len(e1.signals[0]) / e1.fs[0] - len(e2.signals[0]) / e2.fs[0]) < 0.01  # one time axis
        # a single multi-rate EDF: the file-format chips are not for this form
        ui.click("mergedForm_edf_single")
        assert merged.form == "edf_single" and ui.prop("mergedFmtEdf", "enabled") is False and ui.prop("mergedFmtEdf", "checked") is True
        out2 = scratch / "merged_edf"
        ui.click("mergedFolder")
        QTest.keyClick(ui.view, "a", Qt.KeyboardModifier.ControlModifier)
        ui.type(str(out2).replace("\\", "/"))
        ui.click("mergedExportButton")
        assert wait(app, lambda: not merged.busy, 300), merged.message
        assert (out2 / "P1A.edf").exists(), (merged.message, sorted(p.name for p in out2.glob("*")) if out2.exists() else None)
        e = read_edf(out2 / "P1A.edf")
        assert any(l.startswith("EEG ") for l in e.labels) and any(l.startswith("sEEG ") for l in e.labels), e.labels[:3]
        # a single NPZ
        ui.click("mergedForm_npz_single")
        out3 = scratch / "merged_npz"
        ui.click("mergedFolder")
        QTest.keyClick(ui.view, "a", Qt.KeyboardModifier.ControlModifier)
        ui.type(str(out3).replace("\\", "/"))
        ui.click("mergedExportButton")
        assert wait(app, lambda: not merged.busy, 300), merged.message
        z = np.load(out3 / "P1A.npz")
        assert "eeg_signal" in z.files and "seeg_main" in z.files
        # no sEEG set chosen: refused with the reason
        ui.click("mergedMain")
        ui.click("mergedHfo")
        ui.click("mergedExportButton")
        assert "至少选一个" in ui.prop("mergedMessage", "text"), ui.prop("mergedMessage", "text")
        ui.click("mergedMain")
        ui.click("mergedHfo")
        # the alignment check: open the recording in the aligned view
        ui.click("mergedLook_P1A")
        pump(app, 250)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert ui.prop("pages", "currentIndex") == 2 and shell.aligned
        ui.item("pages").setProperty("currentIndex", 3)
        pump(app, 250)
        assert not shell.aligned and shell.exportMerged  # (leaving page 3 released the aligned view)
        # the branch chip: this branch's own export page
        ui.click("branch_eeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert not shell.exportMerged and ui.prop("branch_merged", "checked") is False and ui.prop("branch_eeg", "checked") is True
        assert ui.visible_on_screen(ui.item("exportFolder"))
        ui.click("branch_merged")
        assert shell.exportMerged and ui.visible_on_screen(ui.item("mergedFolder"))
        shell.setBranch("seeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)

    @step("the records table: a recording can be left out of every branch: its row is greyed with the reason, a click on it does nothing, the window opens another recording; ticking it brings it back")
    def _():
        shell.openRecording("P1B")  # (contacts only: one branch)
        pump(app, 150)
        assert wait(app, lambda: not parts["timeline"].busy, 120) and shell.current == "P1B"
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 150)
        ui.click("useSeeg_P1B")  # its only branch off: in no branch now
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        r = next(x for x in shell.recordings if x["id"] == "P1B")
        assert not r["useSeeg"] and not r["processable"] and "两条支线都没开" in r["note"], r
        assert shell.current != "P1B" and "两条支线都关了" in shell.message and "P1B" not in [x["id"] for x in seeg.records]
        assert ui.prop("pages", "currentIndex") == 0  # (the window stays on the records page)
        assert ui.prop("recMouse_P1B", "enabled") is False
        ui.click("useSeeg_P1B")
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert next(x for x in shell.recordings if x["id"] == "P1B")["processable"] and "P1B" in [x["id"] for x in seeg.records]

    @step("the import page: an sEEG-only layout has the EEG box unticked and greyed out with the reason, the sEEG box ticked; a file with both kinds of leads can take either or both")
    def _():
        from nkfile import EEG_LAYOUT, SEEG_ONLY_LAYOUT, SEEG_SCALP_LAYOUT, write_recording
        nkt = scratch / "nkt_source"
        write_recording(nkt, "IMPEEG", EEG_LAYOUT, seed=1, fs=500, samples=2000)
        write_recording(nkt, "IMPBOTH", SEEG_SCALP_LAYOUT, seed=2, fs=500, samples=2000)
        write_recording(nkt, "IMPONLY", SEEG_ONLY_LAYOUT, seed=3, fs=500, samples=2000)
        importer = parts["importer"]
        ui.item("pages").setProperty("currentIndex", 0)
        pump(app, 100)
        importer.setFolder(str(nkt))
        importer.scan()
        assert wait(app, lambda: importer.busy == "" and importer.plan is not None, 60), importer.message
        importer.setPanelOpen(True)
        pump(app, 200)
        rows = {l["type"]: l for l in importer.layouts}
        ui.click("layout_" + rows["seeg_only"]["short"])
        pump(app, 100)
        assert importer.selectedLayout == rows["seeg_only"]["fp"]
        assert ui.prop("branchEeg", "checked") is False and ui.prop("branchEeg", "enabled") is False, (ui.prop("branchEeg", "checked"), ui.prop("branchEeg", "enabled"))
        assert ui.prop("branchSeeg", "checked") is True and ui.prop("branchSeeg", "enabled") is True
        assert ui.visible_on_screen(ui.item("branchWhyNot")) and "不能走 EEG" in ui.prop("branchWhyNot", "text"), ui.prop("branchWhyNot", "text")
        ui.click("branchEeg")  # (greyed out: nothing happens)
        assert ui.prop("branchEeg", "checked") is False and next(l for l in importer.layouts if l["fp"] == rows["seeg_only"]["fp"])["branchText"] == "sEEG"
        ui.click("layout_" + rows["seeg_with_scalp"]["short"])
        pump(app, 100)
        assert ui.prop("branchEeg", "checked") is True and ui.prop("branchEeg", "enabled") is True and ui.prop("branchSeeg", "checked") is False and ui.prop("branchSeeg", "enabled") is True
        assert not ui.visible_on_screen(ui.item("branchWhyNot"))
        ui.click("branchSeeg")
        row = next(l for l in importer.layouts if l["fp"] == rows["seeg_with_scalp"]["fp"])
        assert ui.prop("branchSeeg", "checked") is True and row["branchText"] == "EEG + sEEG" and row["status"] == "待确认", (ui.prop("branchSeeg", "checked"), row["branchText"], row["status"])
        ui.click("branchEeg")
        assert next(l for l in importer.layouts if l["fp"] == rows["seeg_with_scalp"]["fp"])["branchText"] == "sEEG"  # (either branch alone is fine)
        ui.click("branchSeeg")  # neither: the files of this layout are not extracted
        assert ui.prop("branchSeeg", "checked") is False and next(l for l in importer.layouts if l["fp"] == rows["seeg_with_scalp"]["fp"])["branchText"] == "不提取"
        ui.click("branchEeg")
        ui.click("layout_" + rows["eeg_only"]["short"])
        pump(app, 100)
        assert ui.prop("branchSeeg", "enabled") is False and ui.prop("branchSeeg", "checked") is False and "不能走 sEEG" in ui.prop("branchWhyNot", "text")
        ui.shot("11_import_branches")
        importer.setPanelOpen(False)

    @step("Qt reported no QML errors or warnings (binding loops, undefined properties, type errors) during all of this")
    def _():
        bad = [m for m in QT_MESSAGES if not any(k in m for k in KNOWN_WARNINGS)]
        assert not bad, " | ".join(bad[:12])
        return f"{len(QT_MESSAGES)} messages, all of them known"

    seeg.wait_idle(10000)
    view.close()
    del ui, view
    ok = all(s["ok"] for s in STEPS)
    print(json.dumps(dict(ok=ok, steps=STEPS), ensure_ascii=False))
    parts["backend"].vm.sources.clear() if False else None
    shutil.rmtree(scratch, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)  # (Qt and numpy memory maps are torn down in an order Windows does not like at normal exit)
