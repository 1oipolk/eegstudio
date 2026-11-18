import sys, time, numpy as np
from PyQt6 import QtCore
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtQuick import QQuickView
app = QGuiApplication(sys.argv)
v = QQuickView(); v.setSource(QtCore.QUrl.fromLocalFile(sys.argv[1])); v.show()
sw = []; last = [None]
def swapped():
    n = time.perf_counter()
    if last[0]: sw.append((n - last[0]) * 1e3)
    last[0] = n
v.frameSwapped.connect(swapped, QtCore.Qt.ConnectionType.DirectConnection)
def done():
    a = np.array(sw[20:]); print(f"pure QML animation: frames={len(a)} median {np.median(a):.1f} ms  p95 {np.percentile(a,95):.1f} ms  -> {1e3/a.mean():.1f} fps"); app.quit()
QtCore.QTimer.singleShot(6000, done); app.exec()
