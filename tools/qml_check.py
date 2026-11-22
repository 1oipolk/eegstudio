"""Compile every QML file of the application (no window, nothing is created or drawn): catches syntax errors and unknown types.

    .venv/Scripts/python.exe -X utf8 tools/qml_check.py

Runs on Qt's ``offscreen`` platform. Exit code 1 and the Qt messages when a file does not compile. (tests/test_qml_compile.py runs it.)
"""
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QUrl  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402

from eegstudio.ui import wave_item  # noqa: E402,F401  (registers the QML types)


def main() -> int:
    app = QGuiApplication(sys.argv)
    engine = QQmlEngine()
    qml = ROOT / "src" / "eegstudio" / "ui" / "qml"
    engine.addImportPath(str(qml))
    bad = 0
    for f in sorted(qml.glob("*.qml")):
        c = QQmlComponent(engine, QUrl.fromLocalFile(str(f)))
        while c.status() == QQmlComponent.Status.Loading:
            app.processEvents()
        ok = c.status() == QQmlComponent.Status.Ready
        print(("OK   " if ok else "FAIL ") + f.name)
        for e in c.errors():
            print("     ", e.toString())
        bad += 0 if ok else 1
    print("failed:", bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
