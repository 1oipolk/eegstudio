"""Open the drop-down of the pane pickers (PaneCC.qml) off screen and print what is in its list: the text and the height of every item.

    .venv/Scripts/python.exe -X utf8 tools/qml_combo_check.py

Qt's offscreen platform with the software scene graph: no window appears. Prints one JSON line {"display": ..., "boxWidth": ..., "boxHeight": ..., "items": [{"text":..., "height":..., "width":...}]}.
(tests/test_qml_pane_combo.py runs it.)
"""
import json
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[1]

from PyQt6.QtCore import QMetaObject, QUrl  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402
from PyQt6.QtQuick import QQuickWindow  # noqa: E402

QML = ROOT / "src" / "eegstudio" / "ui" / "qml"


def pump(app, n=40):
    for _ in range(n):
        app.processEvents()


def main() -> int:
    app = QGuiApplication(sys.argv)
    engine = QQmlEngine()
    comp = QQmlComponent(engine)
    qml = """
import QtQuick
import QtQuick.Controls
Item {
    id: root
    width: 400; height: 300
    property string dump: ""
    PaneCC { id: c; x: 10; y: 10; implicitWidth: 138; currentIndex: 2
             model: ["原样", "平均参考", "双极（双香蕉）"] }
    function openList() { c.popup.open() }
    function fill() {
        var lv = c.popup.contentItem, out = []
        for (var i = 0; i < lv.count; i++) { var it = lv.itemAtIndex(i); out.push({ text: it ? it.text : null, height: it ? it.height : 0, width: it ? it.width : 0 }) }
        root.dump = JSON.stringify({ display: c.displayText, boxWidth: c.width, boxHeight: c.height, items: out })
    }
}
"""
    comp.setData(qml.encode("utf-8"), QUrl.fromLocalFile(str(QML / "inline.qml")))
    root = comp.create()
    if root is None:
        print(json.dumps(dict(error=[e.toString() for e in comp.errors()])))
        return 1
    win = QQuickWindow()
    win.resize(400, 300)
    root.setParentItem(win.contentItem())
    win.show()
    pump(app)
    QMetaObject.invokeMethod(root, "openList")
    pump(app, 80)
    QMetaObject.invokeMethod(root, "fill")
    print(root.property("dump"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
