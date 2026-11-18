"""Offscreen (no screen, no GPU window) layout probe: sizes of the drawer and its contents."""
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from PyQt6.QtCore import QObject, QUrl  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtQuick import QQuickItem, QQuickView  # noqa: E402

from eegstudio.ingest.scalp_record import ScalpRecord  # noqa: E402
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import build_state  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402

app = QGuiApplication(sys.argv)
vm, steps = build_state(ScalpRecord(ROOT / "out/ingest/records/DC0382IU"), ROOT / "out/process/DC0382IU", ROOT / "out/viewer_cache")
be = ViewerBackend(vm, steps)
view = QQuickView()
view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
view.engine().rootContext().setContextProperty("backend", be)
view.setSource(QUrl.fromLocalFile(str(ROOT / "src/eegstudio/ui/qml/Viewer.qml")))
view.resize(1100, 680)
view.show()
app.processEvents()
root = view.rootObject()
print("root", root.width(), root.height())
for name in ("drawer", "tabs", "badView"):
    it = root.findChild(QQuickItem, name)
    print(name, it.width(), it.height(), "x", it.mapToItem(root, it.position()).x() if False else it.x())


def walk(it, depth=0):
    for c in it.childItems():
        w, iw = c.width(), c.implicitWidth()
        if iw > 250 and c.metaObject().className().startswith("QQuick") and "Rectangle" not in c.metaObject().className():
            print("  " * depth, type(c).__name__, c.metaObject().className(), "w", w, "implicit", iw)
        walk(c, depth + 1)


walk(root.findChild(QQuickItem, "drawer"))
