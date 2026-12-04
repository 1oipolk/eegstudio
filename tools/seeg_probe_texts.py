"""(A probe, not a test) Opens the window on the synthetic sEEG data, offscreen, goes to page ③ with the sEEG branch and prints every visible text that mentions a
model, so it can be checked that the sEEG branch shows no detector. Optional ``--shots <folder>``: screenshots of page ② and ③.

    .venv/Scripts/python.exe -X utf8 tools/seeg_probe_texts.py [--shots out/probe]
"""
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import seeg_ui_check as u  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402

PAT = re.compile(r"EventNet|DINO|模型|自动判别|S8|概率")


def texts(item, out, only_visible=True):
    for ch in item.childItems():
        if only_visible and not ch.isVisible():
            continue
        t = ch.property("text")
        if isinstance(t, str) and t and PAT.search(t):
            out.append((ch.objectName() or type(ch).__name__, t[:140]))
        texts(ch, out, only_visible)


def main(argv):
    work = Path(tempfile.mkdtemp(prefix="seeg_probe_")) / "work"
    work.mkdir(parents=True)
    u.make_data(work)
    u.SHOTS = Path(argv[argv.index("--shots") + 1]) if "--shots" in argv else None
    app = QGuiApplication(sys.argv)
    parts = u.build_app(str(work / "records"), str(work), operator="T", branch="seeg")
    from eegstudio.ui import gpu as gpu_mod
    view = u.make_app_view(parts, (1500, 900), gpu_mod.backend(dict(adapters=[], chosen=None, choice="auto", by="none")))
    view.show()
    ui = u.Ui(app, view, parts)
    u.pump(app, 300)
    parts["shell"].openRecording("P1A")
    u.pump(app, 200)
    parts["shell"].setBranch("seeg")
    u.pump(app, 300)
    u.wait(app, lambda: not parts["seeg"].tfBusy, 60)
    for page in (1, 2):
        ui.item("pages").setProperty("currentIndex", page)
        u.pump(app, 400)
        u.wait(app, lambda: not parts["timeline"].busy, 120)
        u.pump(app, 300)
        ui.shot(f"probe_page{page + 1}")
        for tab in ("badTabButton", "judgeTab", "doctorTab") if page == 2 else ():
            if ui.has(tab):
                ui.click(tab)
                u.pump(app, 200)
                ui.shot(f"probe_page3_{tab}")
        out = []
        texts(view.contentItem(), out)
        print(f"--- page {page + 1}: {len(out)} texts")
        for name, t in out:
            print(f"  {name}: {t}")
    view.close()
    return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)
