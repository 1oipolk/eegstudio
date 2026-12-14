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
        base = base or self.view.contentItem()  # (the page and the window's overlay: menus and drop-down lists open in the overlay)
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
        """The contacts table's row of a contact, scrolled into view first (the table is folded by default: it is opened first)."""
        if not self.item("contactTable").isVisible():
            self.click("tableToggle")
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

    def choose(self, name, text_start: str):
        """A drop-down (ComboBox): click it, then click the entry of its list whose text starts with ``text_start``."""
        box = self.item(name)
        self.click(box)
        pump(self.app, 150)
        want = None
        for it in self._all(self.view.contentItem()):
            t = it.property("text")
            if isinstance(t, str) and t.startswith(text_start) and it.isVisible() and it.width() > 0 and it is not box and it.parentItem() is not box \
                    and type(it).__name__ != "QQuickText" and it.property("highlighted") is not None:
                want = it
                break
        assert want is not None, f"no entry starting with {text_start!r} in the list of {name!r}"
        pt = self.centre(want)
        QTest.mouseClick(self.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        pump(self.app, 150)

    def _all(self, base):
        for c in base.childItems():
            yield c
            yield from self._all(c)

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
        assert ui.prop("tfDetail", "implicitWidth") > 100 and not ui.has("tfOverview")  # (the picture came through the image provider; the whole record is step ①'s picture now)
        return f"focus {seeg.focus}"

    @step("the pictures are not blank and show the contact (a different contact looks different)")
    def _():
        ui.shot("01_prep_first_contact")
        a = qimage_array(seeg.images.images["tf_detail"])
        seeg.setFocus("H'4")
        assert wait(app, lambda: not seeg.tfBusy)
        b = qimage_array(seeg.images.images["tf_detail"])
        assert a.std() > 5 and b.std() > 5, (a.std(), b.std())
        assert a.shape == b.shape and np.abs(a.astype(int) - b.astype(int)).mean() > 2, "two different contacts gave the same picture"
        return f"info {seeg.tfInfo['contact']} colour range {seeg.tfInfo['lo']}..{seeg.tfInfo['hi']}"

    sp = parts["seeg_prep"]

    def sp_idle(seconds=240):
        assert wait(app, lambda: not sp.running and not sp.previewing, seconds), sp.message
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        pump(app, 150)

    @step("the step page: five steps in their order, step ① selected first; the panel on the right follows the selected step")
    def _():
        names = [c["name"] for c in sp.cards]
        assert names == ["s_corr", "s_bad", "s_filter", "s_ref"], names  # (the residual audit: dropped 2026-12-07)
        assert sp.selected == "s_corr" and ui.visible_on_screen(ui.item("seegWorkbench")) and ui.prop("cardTitle", "text") == "① 相关性与坏触点"
        for n in names:
            assert ui.has("step_" + n), n
        assert ui.visible_on_screen(ui.item("focusName")) and not ui.visible_on_screen(ui.item("checkMarks"))  # (① : the pictures; the marks belong to ②)
        assert ui.prop("runStepButton", "text") == "运行相关性评估（全部记录）"
        assert "病人时间线" in ui.prop("seegPrepTitle", "text") and "2 个记录" in ui.prop("seegPrepTitle", "text")
        ui.click("step_s_bad")
        assert sp.selected == "s_bad" and ui.prop("cardTitle", "text").startswith("② 坏段与坏道") and ui.visible_on_screen(ui.item("checkMarks"))
        ui.click("step_s_corr")
        ui.shot("01a_step_page")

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

    @step("the detail window: moved to a moment, the span chips and the arrows change it")
    def _():
        seeg.setDetailSpan(30)
        assert wait(app, lambda: not seeg.tfBusy)
        seeg.setDetailCentre(0.75)  # (what a click on step ①'s picture does: tested below, once the aids are there)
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

    @step("step ①: the assessments run from the step's button over every record; the list of shafts (folded) with their counts; unfolding a shaft lists its contacts with the two shares; a click on a contact draws its picture over both records, at once")
    def _():
        assert ui.prop("timelineHover", "text") == "" and "运行这一步之后" in seeg.timelineLayout.get("empty", "")  # (no aids yet)
        ui.click("runStepButton")
        sp_idle()
        assert sp.session.assessment() is not None and sp.session.corr_assessment() is not None and sp.cards[0]["ranState"] == "ran", sp.message
        assert seeg.qualityName == "最新", seeg.qualityName
        assert [x["shaft"] for x in sp.corrList["shafts"]] == ["A", "B", "H"] and "3 个电极轴" in ui.prop("corrListText", "text"), sp.corrList["text"]
        assert ui.has("shaft_B") and not ui.has("corrRow_B'2")  # (folded)
        ui.click("fold_B")
        assert ui.visible_on_screen(ui.item("corrRow_B'2")) and ui.has("corrTick_B'5")
        ui.click("corrRow_B'2")
        assert seeg.focus == "B'2" and seeg.timelineSel["kind"] == "contact"
        assert wait(app, lambda: seeg.timelineLayout.get("name") == "B'2", 5), seeg.timelineLayout
        lay = seeg.timelineLayout
        assert [r["id"] for r in lay["records"]] == ids and lay["records"][1]["x0"] > lay["records"][0]["x1"]  # (the records side by side, a gap between)
        box = ui.item("timelineBox")
        assert lay["width"] == int(box.width()) and lay["height"] <= box.height(), (lay["width"], box.width(), lay["height"], box.height())
        assert wait(app, lambda: ui.prop("timelineImage", "implicitWidth") == lay["width"], 5)
        assert [ln["key"] for ln in lay["lanes"]] == ["corr", "gain"] and lay["records"][0]["ticks"][0]["label"] == "10:00"
        assert lay["ms"] < 250, lay["ms"]  # (from the aids: no pass over the signal)
        assert ui.visible_on_screen(ui.item("seegRunAll"))
        ui.shot("03_step1_timeline")
        return f"B'2 over {len(ids)} records in {lay['ms']} ms; {lay['width']} x {lay['height']} px"

    @step("step ①'s picture: a click in the second record opens it, the contact stays in focus, the detail window goes there (and is drawn on the picture); hovering names the record, the time, the lane")
    def _():
        lay = seeg.timelineLayout
        rec = lay["records"][1]
        area = ui.item("timelineArea")
        ui.click(area, (rec["x0"] + 0.5 * (rec["x1"] - rec["x0"])) / area.width(), 20 / area.height())
        assert wait(app, lambda: not seeg.tfBusy)
        assert seeg.currentId == ids[1] and shell.current == ids[1] and seeg.focus == "B'2", (seeg.currentId, shell.current, seeg.focus)
        d = seeg.tfInfo["detail"]
        assert abs((d["t0"] + d["t1"]) / 2 - 60.0) < 15.0, d  # (the middle of the 120 s record, the window clamped to the record)
        pump(app, 50)
        assert ui.item("detailWindow").isVisible() and ui.prop("detailWindow", "x") >= rec["x0"]
        lay = seeg.timelineLayout
        corr = next(ln for ln in lay["lanes"] if ln["key"] == "corr")
        assert ids[1] in seeg.timelineInfo(rec["x0"] + 3, 10) and "相关" in seeg.timelineInfo(rec["x0"] + 3, corr["y"] + 2)
        r0 = lay["records"][0]
        ui.click(area, (r0["x0"] + 5) / area.width(), 20 / area.height())
        assert wait(app, lambda: not seeg.tfBusy)
        assert seeg.currentId == ids[0] and shell.current == ids[0] and seeg.focus == "B'2"

    @step("step ①'s list: a shaft draws its contacts stacked; the own colour range; a tick in the list is step ①'s list (and is taken back)")
    def _():
        ui.click("shaft_B")
        assert wait(app, lambda: seeg.timelineLayout.get("kind") == "shaft", 5)
        lay = seeg.timelineLayout
        assert [r["name"] for r in lay["rows"]] == ["B'1", "B'2", "B'3", "B'4", "B'5"] and lay["height"] == 5 * lay["strip_h"]
        assert "电极轴 B" in ui.prop("timelineTitle", "text")
        ui.shot("03a_step1_shaft")
        common = (lay["lo"], lay["hi"])
        ui.click("tfOwn")
        assert wait(app, lambda: seeg.timelineLayout.get("colour") == "own", 5) and (seeg.timelineLayout["lo"], seeg.timelineLayout["hi"]) != common
        ui.click("tfCommon")
        assert wait(app, lambda: seeg.timelineLayout.get("colour") == "common", 5)
        ui.click("corrTick_B'1")
        assert sp.session.proposed_removed("corr") == ["B'1"] and ui.prop("corrTick_B'1", "checked") is True
        ui.click("corrTick_B'1")
        assert sp.session.proposed_removed("corr") == []
        ui.click("corrRow_B'2")
        assert wait(app, lambda: seeg.timelineLayout.get("kind") == "contact", 5)

    @step("step ① found what is in the records: the saturation and the flat stretch, the stimulation (not a fault); the contact saturated for more than the limit is suggested")
    def _():
        got = {m["key"]: m for m in seeg.marksSummary}
        assert "stim" in got and "saturation" in got and "flat" in got, got
        tl = sp.session.assessment()["timeline"]
        rows = {r["name"]: r for r in tl["contacts"]}
        # B'3 is saturated 8 s in each record: 16 of 240 s = 6.7 % hard faults, over the 5 % limit; H'2's 5 s flat (2 %) is a stretch only
        assert tl["candidates"] == ["B'3"] and abs(rows["B'3"]["hard_share"] - 16 / 240) < 0.005, (tl["candidates"], rows["B'3"])
        assert not rows["H'2"]["candidate"] and rows["H'2"]["hard_s"] > 0
        assert rows["A'2"]["share"] < 0.05  # (saturated during the stimulation only: not its fault)

    @step("step ①: its own list (correlation only); confirmed with nothing ticked, nothing is removed")
    def _():
        ui.click("step_s_corr")
        assert sp.selected == "s_corr" and "B'3" not in sp.session.suggested("corr")  # (saturated 8 s: a bad stretch for ②, not a contact that fits none of its neighbours)
        assert sp.session.corr_assessment() is not None and all(r["name"] != "B'3" for r in sp.session.contact_candidates("corr"))

    @step("step ②'s statistics: every contact with bad time, the highest share first; a tick there is the step's list; a click opens the records' shares; the threshold switch ticks the suggestion")
    def _():
        ui.click("step_s_bad")
        assert ui.visible_on_screen(ui.item("badStatsList")), "the statistics are not on screen"
        st = sp.badStats
        names = [r["name"] for r in st["rows"]]
        assert names[0] == "B'3" and "H'2" in names and st["rows"][0]["candidate"] and "1 个超过阈值" in ui.prop("badStatsText", "text"), (names, st["text"])
        assert ui.prop("badTick_B'3", "checked") is False
        ui.click("badTick_B'3")
        assert "B'3" in sp.session.proposed_removed("bad") and ui.prop("cand_B'3", "checked") is True and ui.prop("badTick_B'3", "checked") is True
        ui.click("badTick_B'3")
        assert "B'3" not in sp.session.proposed_removed("bad")
        ui.click("bad_H'2", 0.5, 0.3)
        pump(app, 50)
        assert ui.item("badStatsList").property("open") == "H'2" and seeg.focus == "H'2" and ui.item("bad_H'2").height() > 30
        ui.click("param_contacts.auto_bad")
        assert sp.session.cfg["contacts"]["auto_bad"] is True and sp.session.proposed_removed("bad") == ["B'3"] and "自动勾选：开" in ui.prop("badStatsText", "text")
        ui.click("param_contacts.auto_bad")
        ui.click("badTick_B'3")  # (the switch off leaves the tick: the person takes it back)
        assert sp.session.cfg["contacts"]["auto_bad"] is False and sp.session.proposed_removed("bad") == []
        ui.shot("03a_step2_stats")

    @step("step ②: the contact over the threshold is suggested, NOT ticked; the person ticks it; the table's button ticks another; confirming needs the name (the box flashes); then they are removed in every record; a record's own exception")
    def _():
        ui.click("step_s_bad")
        assert sp.selected == "s_bad" and ui.has("cand_B'3") and ui.prop("cand_B'3", "checked") is False and "B'3" not in sp.proposed
        assert any("没有替你勾上" in i["text"] for i in sp.cards[1]["issues"]), sp.cards[1]["issues"]
        assert next(r for r in seeg.contacts if r["name"] == "B'3")["suggested"]
        ui.click("cand_B'3")
        assert "B'3" in sp.proposed and ui.prop("cand_B'3", "checked") is True
        ui.click("cand_B'3")
        assert "B'3" not in sp.proposed
        ui.click("cand_B'3")
        assert "B'3" in sp.proposed
        seeg.setSort("name")
        pump(app, 50)
        ui.click(ui.find("contactCheck_B'4"))
        ui.click("removeButton")
        assert "B'4" in sp.proposed and ui.has("cand_B'4") and "勾选剔除" in seeg.message, seeg.message
        assert next(r for r in seeg.contacts if r["name"] == "B'4")["proposed"] and not next(r for r in seeg.contacts if r["name"] == "B'4")["removed"]
        ui.click("confirmStepButton")
        assert "操作者" in sp.message and sp.session.removed_in(first) == [], sp.message
        assert ui.item("globalOperator").property("activeFocus") is True, "the name field did not take the focus"
        ui.type("Dr Test")
        assert sp.operatorName == "Dr Test" and seeg.operatorName == "Dr Test"
        ui.click("step_s_bad")
        ui.click("confirmStepButton")
        assert sp.session.removed_in(ids[0]) == ["B'3", "B'4"] and sp.session.removed_in(ids[1]) == ["B'3", "B'4"], sp.message
        assert next(r for r in seeg.contacts if r["name"] == "B'3")["removed"]
        ui.click("step_s_bad")
        seeg.setFocus("B'4")
        pump(app, 100)
        assert ui.visible_on_screen(ui.item("exceptionsRow"))
        ui.click(f"exKeep_{ids[1]}")  # the second record keeps B'4
        assert any(e["record"] == ids[1] and e["contact"] == "B'4" and e["action"] == "keep" for e in sp.exceptions)
        assert sp.cards[1]["confirmed"] is False  # (changed since the confirmation: to be confirmed again)
        ui.click("confirmStepButton")
        assert sp.session.removed_in(ids[1]) == ["B'3"] and sp.session.removed_in(ids[0]) == ["B'3", "B'4"]
        ui.click("step_s_bad")
        ui.click(f"exKeep_{ids[1]}")
        ui.click(ui.find("contactCheck_B'4"))
        ui.click("restoreButton")
        ui.click("confirmStepButton")
        assert sp.session.removed_in(ids[0]) == ["B'3"] and sp.session.removed_in(ids[1]) == ["B'3"], sp.message
        ui.shot("03b_step1_contacts")

    @step("step ②: the stimulation's reach and the three handlings (mask / zero / interpolation, each keeping the mask; the lists say what is decided afterwards); mask is the default")
    def _():
        ui.click("step_s_bad")
        card = next(c for c in sp.cards if c["name"] == "s_bad")
        p = next(p for p in card["key"] if p["key"] == "stim.handling")
        assert p["choices"] == ["exclude", "zero", "neighbours"] and p["value"] == "exclude" and p["choiceLabels"][0].startswith("掩码"), p
        assert all("范围事后定" in t for t in p["choiceLabels"]), p["choiceLabels"]
        ui.choose("param_stim.handling", "置零")
        assert sp.session.cfg["stim"]["handling"] == "zero", sp.session.cfg["stim"]
        ui.choose("param_stim.scope", "同轴")
        assert sp.session.cfg["stim"]["scope"] == "near2"
        ui.choose("param_stim.handling", "掩码")
        ui.choose("param_stim.scope", "被刺激")
        assert sp.session.cfg["stim"] == dict(sp.session.cfg["stim"], handling="exclude", scope="marked")
        card = next(c for c in sp.cards if c["name"] == "s_bad")
        p = next(p for p in card["key"] if p["key"] == "stretch.handling")
        assert p["choices"] == ["exclude", "zero", "neighbours"] and p["value"] == "exclude", p
        ui.choose("param_stretch.handling", "插值")
        assert sp.session.cfg["stretch"]["handling"] == "neighbours"
        ui.choose("param_stretch.handling", "掩码")
        assert sp.session.cfg["stretch"]["handling"] == "exclude" and ui.visible_on_screen(ui.item("checkMarks"))

    @step("a preview: the viewer shows the step against the one before it; the steps not reached yet are locked in the viewer")
    def _():
        ui.click("step_s_bad")
        ui.click("previewButton")
        sp_idle()
        assert sp.workActive and set(sp.lockedStages) == {"S3", "S4"}, sp.lockedStages  # (③ comes after ②, its HFO band with it; ④'s S5 / S6 are results: never locked)
        assert set(backend.lockedStages) == {"S3", "S4"} and backend.paneKeys == ["S1", "S2"], (backend.lockedStages, backend.paneKeys)
        assert [s["key"] for s in backend.steps] == ["S0", "S1", "S2", "S3", "S4", "S5", "S6"]  # (the HFO stages are there with the HFO switch off: view only)
        assert all(ui.item(f"stageA_{k}") is not None for k in ("S4", "S6"))
        ui.click("step_s_filter")
        ui.click("previewButton")
        sp_idle()
        assert backend.paneKeys == ["S2", "S3"] and not backend.lockedStages, (backend.paneKeys, backend.lockedStages)
        w = backend.vm.sources["S3"].window(30.0, 32.0)
        assert w.shape[1] == 1000 and np.isfinite(w[backend.vm.sources["S3"].names.index("A'1")]).all()

    @step("run up to a step (③): every record's stage is stored; the viewer draws it over the whole timeline at once")
    def _():
        ui.click("step_s_filter")
        assert ui.prop("runStepButton", "text") == "运行到此步"
        ui.click("runStepButton")
        sp_idle()
        c = next(c for c in sp.cards if c["name"] == "s_filter")
        assert c["ranState"] == "ran" and "2/2" in c["ranText"], c["ranText"]
        src = backend.vm.sources["S3"]
        assert src.pyramid_for(0.0, backend.vm.duration)
        lo, hi = src.envelope(0.0, backend.vm.duration, 300)
        assert np.isfinite(lo).any()

    @step("the presets in the parameters menu: 'non-causal' switches the filters and the header says so; 'causal' brings the defaults back")
    def _():
        assert sp.preset == "causal"
        ui.click("seegParamsButton")
        pump(app, 150)
        ui.click("preset_retro")
        assert sp.preset == "retro" and sp.session.cfg["filter"]["main_filter"] == "fir" and sp.session.cfg["hfo"]["filter"] == "fir", sp.session.cfg["filter"]
        assert "非因果" in ui.prop("seegStateText", "text") and "“非因果”这套" in ui.prop("seegStateText", "text")
        c = next(c for c in sp.cards if c["name"] == "s_filter")
        assert c["ranState"] == "stale"  # (the stored stage is for the other filter)
        ui.click("seegParamsButton")
        pump(app, 150)
        ui.click("preset_causal")
        assert sp.preset == "causal" and sp.session.cfg["filter"]["main_filter"] == "iir"

    @step("a value outside the step's rules is refused on the step's own row with the reason")
    def _():
        ui.click("step_s_filter")
        ui.click("param_filter.lowpass_hz")
        QTest.keyClick(ui.view, "a", Qt.KeyboardModifier.ControlModifier)
        ui.type("300")
        ui.key(Qt.Key.Key_Return)
        c = next(c for c in sp.cards if c["name"] == "s_filter")
        assert any(i["level"] == "error" and "一半" in i["text"] for i in c["issues"]), c["issues"]
        ui.click("param_filter.lowpass_hz")
        QTest.keyClick(ui.view, "a", Qt.KeyboardModifier.ControlModifier)
        ui.type("120")
        ui.key(Qt.Key.Key_Return)
        assert sp.session.cfg["filter"]["lowpass_hz"] == 120.0 and not any(i["level"] == "error" for i in next(c for c in sp.cards if c["name"] == "s_filter")["issues"])

    @step("step ④: the reference from the list; tick two contacts, 'add this pair' goes into the patient's table; reset")
    def _():
        ui.click("step_s_ref")
        assert ui.visible_on_screen(ui.item("pairButton"))
        ui.choose("param_reference.kind", "平均")
        assert sp.session.cfg["reference"]["kind"] == "average" and ui.has("param_reference.scope")
        ui.choose("param_reference.kind", "双极")
        assert "A'1-A'2" in seeg.montageRows
        ui.click(ui.find("refCheck_A'1"))
        ui.click(ui.find("refCheck_A'3"))
        assert seeg.selected == ["A'1", "A'3"], seeg.selected
        ui.click("pairButton")
        assert "A'1-A'3" in seeg.montageRows and sp.session.cfg["reference"]["pairs"] is not None, seeg.montageRows[:6]
        ui.click("resetMontage")
        assert sp.session.cfg["reference"]["pairs"] is None and "A'1-A'3" not in seeg.montageRows

    @step("step ③: the HFO band is switched on with its box on the filter step (every filter in one step); the fast ripple band chosen")
    def _():
        ui.click("step_s_filter")
        assert not sp.session.cfg["hfo"]["enabled"]
        ui.click("part_hfo.enabled")
        assert sp.session.cfg["hfo"]["enabled"] is True
        ui.choose("param_hfo.preset", "快涟波")
        assert sp.session.cfg["hfo"]["preset"] == "fast_ripple"

    @step("step ③ with the HFO band on, before any run: the viewer has ③'s HFO band (before the reference) and ④'s as a preview; a window of each is drawn")
    def _():
        ui.click("previewButton")
        sp_idle()
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        keys = [x["key"] for x in backend.steps]
        assert keys == ["S0", "S1", "S2", "S3", "S4", "S5", "S6"], keys
        assert ui.prop("stageA_S4", "text") == "S4 ③HFO" and ui.prop("stageA_S6", "text") == "S6 ④HFO"
        s4, s6 = backend.vm.sources["S4"], backend.vm.sources["S6"]
        assert s4.fs == 1000.0 and "预览" in s6.label
        w4, w6 = s4.window(30.0, 31.0), s6.window(30.0, 31.0)
        assert w4.shape[1] == 1000 and np.isfinite(w4[s4.names.index("A'1")]).all() and np.isfinite(w6).any()
        ui.click("stageA_S4")
        assert backend.paneKeys[0] == "S4"
        ui.click("stageA_S0")
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)

    @step("the whole run from the header: every record with the confirmed removal and the stretches out of the reference; the viewer has ④'s main band and HFO band")
    def _():
        ui.click("seegRunAll")
        sp_idle(300)
        assert sp.state == "fresh" and "失败" not in sp.message, sp.message
        info = seeg.session.result_info()
        assert "B'3" in info["left_out"] and info["handling"]["bad"] == "exclude" and info["handling"]["stretches"] > 0 and info["hfo"]["passband"] == [250.0, 490.0], info["handling"]
        ui.item("pages").setProperty("currentIndex", 2)
        pump(app, 200)
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        keys = [x["key"] for x in backend.steps]
        assert keys == ["S0", "S1", "S2", "S3", "S4", "S5", "S6"], keys
        assert ui.prop("stageA_S5", "text") == "S5 ④参考" and ui.prop("stageA_S6", "text") == "S6 ④HFO" and "预览" not in backend.vm.sources["S6"].label
        ui.click("stageA_S6")
        assert backend.paneKeys[0] == "S6"
        ui.click("stageA_S0")
        ui.shot("04_after_run")
        return seeg.resultSummary

    @step("'to the waveform' from step ②: the window goes to the viewer, the marks tab is open and lists the stretches")
    def _():
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)
        ui.click("step_s_bad")
        ui.click("checkMarks")
        pump(app, 300)
        assert ui.prop("pages", "currentIndex") == 2
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert ui.visible_on_screen(ui.item("badTab")) and ui.prop("badTabButton", "text") == "标出"
        reasons = " ".join(g["reason"] for g in backend.badGroups)
        assert "电刺激" in reasons and ("饱和" in reasons or "平直" in reasons), reasons
        ui.shot("05_viewer_marks")
        return f"{len(backend.badGroups)} spans"

    @step("the marks: the stimulation is blue on a lane of its own, the bad stretches red on theirs; the list filters 'bad stretches' / 'stimulation' and names every reason of a row")
    def _():
        assert [l["id"] for l in backend.lanes][:2] == ["stim", "bad"] and backend.lanes[1]["name"] == "坏段", backend.lanes
        kinds = {g["kind"] for g in backend.badGroups}
        assert kinds == {"stim", "bad"}, kinds
        counts = {f["id"]: f["count"] for f in backend.marksFilters}
        assert counts["all"] == counts["bad"] + counts["stim"] and counts["stim"] >= 1 and counts["bad"] >= 1, counts
        ui.click("marksFilter_stim")
        assert backend.marksFilter == "stim" and {g["kind"] for g in backend.badGroups} == {"stim"} and len(backend.badGroups) == counts["stim"]
        assert all(g["color"] == "#3d8bff" for g in backend.badGroups)
        ui.click("marksFilter_bad")
        rows = backend.badGroups
        assert {g["kind"] for g in rows} == {"bad"} and len(rows) == counts["bad"]
        hard = next(g for g in rows if "平直" in g["reasons"] or "饱和" in g["reasons"])  # (H'2's flat stretch; B'3's saturation went with the contact)
        assert hard["color"] == "#d0364a" and ui.has("reasonChip_0")
        assert ui.item("badView").width() <= ui.item("badTab").width() + 1  # (the legend and the filter wrap: the list keeps the panel's width)
        ui.shot("05b_viewer_marks_bad")
        ui.click("marksFilter_all")
        assert len(backend.badGroups) == counts["all"]
        return f"{counts}; first bad row reasons {rows[0]['reasons']}"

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

    @step("step ①'s list follows step ②'s decisions: B'3, removed in ②, is shown as such and cannot be ticked again in ①")
    def _():
        ui.item("pages").setProperty("currentIndex", 1)
        pump(app, 100)
        ui.click("step_s_corr")
        b3 = next(c for sh in sp.corrList["shafts"] for c in sh["contacts"] if c["name"] == "B'3")
        assert b3["byBad"] and b3["removed"], b3
        assert ui.has("corrTick_B'3") and ui.prop("corrTick_B'3", "enabled") is False and ui.prop("corrTick_B'3", "checked") is True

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
        assert masks[0].split("\t")[-1] == "treatment" and any(l.endswith("\tkept, out of reference") for l in masks[1:]), masks[:4]
        j = json.loads((out / "export.json").read_text(encoding="utf-8"))
        r0 = next(r for r in j["records"] if r["id"] == ids[0])
        assert "B'3" in r0["contacts_removed"] and r0["handling"]["bad"] == "exclude" and r0["causality"]["items"]

    @step("the export page's raw stage: click 格式转换后: the signal sets and masks go away, the export writes every record's rows as imported (a removed contact too), lossless")
    def _():
        out = scratch / "exported_raw"
        seeg.setExportFolder(str(out))
        ui.click("seegStageRaw")
        pump(app, 100)
        assert seeg.exportStage == "raw" and not ui.visible_on_screen(ui.item("optMain")) and not ui.visible_on_screen(ui.item("optMasks"))
        assert "原始" in ui.prop("seegExportButton", "text")
        ui.shot("05b_seeg_export_raw")
        ui.click("seegExportButton")
        assert wait(app, lambda: seeg.busy == "", 240), seeg.message
        pump(app, 100)
        assert "原始信号" in ui.prop("seegExportMessage", "text"), ui.prop("seegExportMessage", "text")
        names = sorted(p.name for p in out.glob("*"))
        assert f"{ids[0]}.edf" in names and f"{ids[0]}_hfo.edf" not in names and f"{ids[0]}_masks.tsv" not in names and f"{ids[0]}_stim.tsv" in names, names
        j = json.loads((out / "export.json").read_text(encoding="utf-8"))
        r0 = next(r for r in j["records"] if r["id"] == ids[0])
        from eegstudio.io_edf import read_edf
        from eegstudio.seeg.record import SeegRecord
        rec0 = SeegRecord(seeg.records_dir / ids[0])
        e = read_edf(out / f"{ids[0]}.edf")
        assert j["stage"] == "raw" and "B'3" in r0["channels"] and r0["channels"] == rec0.names and e.fs[0] == rec0.fs and len(e.labels) == len(rec0.names)
        k = rec0.names.index("B'2")
        assert np.abs(e.signals[k][:rec0.samples] - rec0.read_uv(0, rec0.samples, ["B'2"])[0]).max() < 0.01
        ui.click("seegStageFinal")
        pump(app, 100)
        assert seeg.exportStage == "final" and ui.visible_on_screen(ui.item("optMain"))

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
        assert not ui.visible_on_screen(ui.item("seegWorkbench"))  # (the sEEG page is not the one showing)
        ui.click("branch_seeg")
        assert wait(app, lambda: not parts["timeline"].busy, 120)
        assert shell.branch == "seeg" and backend.seegMode and backend.vm.names[0] == "A'1" and ui.visible_on_screen(ui.item("seegWorkbench"))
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
        # the EEG branch's own page at the raw stage: a record without a result can go, the masks box is off
        ex = parts["exporter"]
        ex.refresh()
        pump(app, 100)
        assert ui.prop("pick_E0", "enabled") is False  # (no result: not at the final stage)
        ui.click("stageRaw")
        pump(app, 100)
        assert ex.stage == "raw" and ui.prop("pick_E0", "enabled") is True and ui.prop("optMasks", "enabled") is False
        ui.shot("10b_eeg_export_raw")
        ex.pickAll(True)
        ex.setFolder(str(scratch / "eeg_raw"))
        ui.click("exportButton")
        assert ex.wait_idle(240000)
        pump(app, 200)
        assert "原始信号" in ui.prop("exportMessage", "text"), ui.prop("exportMessage", "text")
        j = json.loads((scratch / "eeg_raw" / "export.json").read_text(encoding="utf-8"))
        assert j["stage"] == "raw" and "E0" in [r["id"] for r in j["records"]] and (scratch / "eeg_raw" / "E0.edf").exists(), j["skipped"]
        ui.click("stageFinal")
        pump(app, 100)
        assert ex.stage == "final" and ui.prop("pick_E0", "enabled") is False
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
