"""No-window preflight: assemble the real state and compile the QML (nothing is shown)."""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from PyQt6.QtCore import QUrl  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtQuick import QQuickView  # noqa: E402

from eegstudio.ingest.scalp_record import ScalpRecord  # noqa: E402
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import build_state  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402

app = QGuiApplication(sys.argv)
rec = ScalpRecord(sys.argv[1] if len(sys.argv) > 1 else ROOT / "out/ingest/records/DC0382IU")
t = time.time()
vm, steps = build_state(rec, sys.argv[2] if len(sys.argv) > 2 else ROOT / "out/process/DC0382IU", ROOT / "out/viewer_cache")
print(f"state built in {time.time()-t:.1f}s; steps {[k for k, _ in steps]}; channels {len(vm.names)}; duration {vm.duration/3600:.2f} h; labels {len(vm.labels)}")
t = time.time()
pk = vm.render(700, 560)
print(f"one render of the whole record: {(time.time()-t)*1000:.0f} ms; panes {[p.title for p in pk.panes]}; masks per pane {[len(p.masks) for p in pk.panes]}")
be = ViewerBackend(vm, steps)
view = QQuickView()
view.engine().rootContext().setContextProperty("backend", be)
view.setSource(QUrl.fromLocalFile(str(ROOT / "src/eegstudio/ui/qml/Viewer.qml")))
print("QML status:", view.status(), [e.toString() for e in view.errors()])
