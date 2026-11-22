"""P20 on a copy of the test project (three records, all with a bipolar result): one small window (900 x 560, closes itself), screenshots of what changed.

    .venv/Scripts/python.exe -X utf8 -u spikes/p20_shots.py <sandbox records> <sandbox work> <out folder>

The source-folder field is emptied (its path carries a patient name). Nothing outside the sandbox is touched.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PyQt6.QtCore import QMetaObject  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402

RECORDS, WORK, OUT = (Path(a) for a in sys.argv[1:4])
OUT.mkdir(parents=True, exist_ok=True)
pump, pump_until, find, click = h.pump, h.pump_until, h.find, h.click


def main():
    app, view, be, prep, analysis = open_app(str(RECORDS), str(WORK), size=(900, 560))
    labels, importer, timeline = view._keep[4], view._keep[6], view._keep[7]
    root = view.rootObject()
    pages, tabs = find(root, "pages"), find(root, "tabs")
    importer.setFolder("")
    for o in (prep, be, labels):
        o.operatorName = "check"
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 600)
    tl = be.vm.timeline
    seg = tl.segments[0]

    def shot(name, wait=0.8):
        pump(app, wait)
        pump_until(app, lambda: not be._pending and not analysis.busy, 60)
        view.grabWindow().save(str(OUT / name))
        print("  ", name, flush=True)

    # 1 the viewer: raw electrodes | the stored pairs, each pane with its own montage / filter controls in its title bar
    pages.setProperty("currentIndex", 2)
    be.setMode("split")
    be.setStep(0, "S0")
    be.setStep(1, "S7")
    be.vm.jump_to(seg.offset + 3600.0, span=30.0)
    be.refresh()
    tabs.setProperty("currentIndex", 2)
    shot("1_split_electrodes_vs_pairs.png", 1.2)
    print("   panes:", [(p["title"][:12], p["active"], p["montageChoices"]) for p in be.panes])

    # 2 the montage list of the pane of pairs (only what makes sense), opened
    popup = find(root, "paneMontage_1").property("popup")
    QMetaObject.invokeMethod(popup, "open")
    shot("2_montage_list_of_the_pair_pane.png", 0.6)
    QMetaObject.invokeMethod(popup, "close")

    # 3 the more row (doctor pair boxes, probability switch), probability strip on
    click(view, find(root, "moreButton"))
    pump(app, 0.4)
    be.setShowProb(True)
    be.vm.jump_to(seg.offset + 8200.0, span=300.0)
    be.refresh()
    shot("3_more_and_probability_strip.png", 1.0)
    click(view, find(root, "moreButton"))
    be.setShowProb(False)

    # 4 the analysis page follows the pane in use
    be.setActivePane(1)
    be.vm.jump_to(seg.offset + 3600.0, span=60.0)
    be.refresh()
    tabs.setProperty("currentIndex", 2)
    shot("4_analysis_of_the_pair_pane.png", 1.0)

    # 5 preprocessing: the reference card shows the pairs and, for custom, a text field
    pages.setProperty("currentIndex", 1)
    prep.select("reref")
    shot("5_reference_card_bipolar.png", 1.0)
    prep.setParam("processing.bipolar_preset", "custom")
    pump(app, 0.5)
    prep.setParam("processing.bipolar_pairs", "Fp1-F3, F3-C3, Fp2-F4")
    shot("6_reference_card_custom_pairs.png", 1.0)
    prep.setParam("processing.bipolar_preset", "banana")
    prep.setParam("processing.reference", "preserve")
    view.close()
    print("done", flush=True)


main()
