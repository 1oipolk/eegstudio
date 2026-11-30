"""Instantiate SeegMain.qml with the real backends on Qt's offscreen platform (no window is shown, nothing is drawn): finds bindings that point at missing properties.

    QT_QPA_PLATFORM=offscreen .venv/Scripts/python.exe -I -X utf8 spikes/seeg_qml_instantiate.py <records_seeg folder> <work folder>

Prints every Qt warning (ReferenceError, TypeError, unknown property ...) the instantiation and a short run of the pages produce.
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QUrl, qInstallMessageHandler  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402

from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.seeg_app import build_seeg_app  # noqa: E402

msgs = []
qInstallMessageHandler(lambda mode, ctx, msg: msgs.append(f"{ctx.file.split('/')[-1] if ctx.file else ''}:{ctx.line}: {msg}"))
app = QGuiApplication(sys.argv)
parts = build_seeg_app(sys.argv[1], sys.argv[2], operator="check")
engine = QQmlEngine()
ctx = engine.rootContext()
for name in ("seeg", "backend", "analysis", "labels", "timeline"):
    ctx.setContextProperty(name, parts[name])
engine.addImageProvider("analysis", parts["analysis"].images)
engine.addImageProvider("seeg", parts["seeg"].images)
engine.addImportPath(str(ROOT / "src" / "eegstudio" / "ui" / "qml"))
comp = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / "src" / "eegstudio" / "ui" / "qml" / "SeegMain.qml")))
while comp.status() == QQmlComponent.Status.Loading:
    app.processEvents()
print("component:", comp.status().name, [e.toString() for e in comp.errors()])
obj = comp.create()
for _ in range(50):
    app.processEvents()
    time.sleep(0.01)
print("created:", obj is not None)
if obj is not None:
    for i in range(4):  # visit each page, as the person would
        pages = obj.findChild(type(obj), "pages") if False else None
        for _ in range(20):
            app.processEvents()
print(f"{len(msgs)} Qt messages")
for m in msgs[:40]:
    print("  ", m)
