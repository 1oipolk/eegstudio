"""The export page: the rows of the picked records are buttons, a click leaves one out of the file."""
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.app import make_store  # noqa: E402
from eegstudio.ui.export_backend import ExportBackend  # noqa: E402
from test_timeline_state import project  # noqa: E402,F401  (E0, E2 processed; S1 raw only)


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def test_the_buttons_are_the_rows_of_the_picked_records_and_a_click_leaves_one_out(project):
    be = ExportBackend(project, make_store, "tester")
    be.refresh()
    state = be.channelState
    names = [s["name"] for s in state]
    assert names and all(s["on"] for s in state) and be.channels == ""  # nothing chosen: every row is written
    be.toggleChannel(names[2])
    assert [s["on"] for s in be.channelState] == [n != names[2] for n in names] and be.channels == ", ".join(n for n in names if n != names[2])
    be.toggleChannel(names[2])  # put back: all of them again is "all" (an empty list)
    assert be.channels == "" and all(s["on"] for s in be.channelState)
    be.toggleChannel(names[0])
    be.allChannels()
    assert be.channels == ""
    be.pickAll(False)
    assert be.channelState == []  # no record picked: no rows to offer
    be.pickAll(True)
    be.toggleChannel(names[1])
    assert be.channels.count(",") == len(names) - 2 and names[1] not in be.channels  # all the others are going to be written
