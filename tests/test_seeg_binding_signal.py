"""The background envelopes' "done" signal (``ui/seeg_binding._StageSignal``): sent from another thread, delivered on the GUI thread to the viewer; when the viewer is
gone before it is delivered (a window closed, a test's application torn down), it is dropped, not delivered to a dead object (that crashed the test suite once,
2026-12-08)."""
import threading

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QObject

from eegstudio.ui.seeg_binding import _StageSignal


class Binding:  # (what the signal needs of the binding: whether it is active, and its viewer)
    def __init__(self, viewer):
        self.active, self.viewer = True, viewer


class Viewer(QObject):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def schedule(self):
        self.calls += 1


def emit_from_a_thread(sig, rid):
    t = threading.Thread(target=lambda: sig.done.emit(rid))
    t.start()
    t.join()


def test_done_reaches_the_viewer_and_a_queued_one_is_dropped_with_it(qapp):
    viewer = Viewer()
    binding = Binding(viewer)
    sig = _StageSignal(binding, viewer)
    emit_from_a_thread(sig, "R1")
    QCoreApplication.processEvents()
    assert viewer.calls == 1  # (queued to the GUI thread and delivered there)
    binding.active = False
    emit_from_a_thread(sig, "R1")
    QCoreApplication.processEvents()
    assert viewer.calls == 1  # (the binding is not active: nothing to schedule)
    binding.active = True
    emit_from_a_thread(sig, "R2")  # queued ...
    sip.delete(viewer)  # ... and the viewer (with its child, the signal object) is gone before it is delivered
    assert sip.isdeleted(sig)
    QCoreApplication.processEvents()  # (no crash: the queued call went with its receiver)
