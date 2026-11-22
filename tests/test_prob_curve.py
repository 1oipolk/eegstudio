import numpy as np
import pytest

from eegstudio.viewer_core.prob_curve import ProbCurve


def test_window_keeps_peaks_when_zoomed_out_and_cuts_at_gaps():
    c = ProbCurve("EventNet")
    v = np.zeros(1000, np.float32)
    v[500] = 0.9  # one narrow peak in 1000 values
    c.add(0.0, 1.0, v)
    c.add(2000.0, 1.0, [0.5, 0.5, 0.5])  # another record, with a gap between
    lines = c.window(0.0, 3000.0, 100)
    assert len(lines) == 2 and max(y for _, y in lines[0]) == pytest.approx(0.9) and len(lines[0]) <= 100
    assert all(0 <= x <= 1 for line in lines for x, _ in line)
    zoom = c.window(498.0, 503.0, 300)  # zoomed in: every value, at its time
    assert len(zoom) == 1 and len(zoom[0]) == 5 and zoom[0][2][1] == pytest.approx(0.9) and zoom[0][2][0] == pytest.approx(2.5 / 5.0)
    assert c.window(1500.0, 1600.0, 100) == [] and c.window(10.0, 10.0, 100) == [] and bool(c) and not ProbCurve()


def test_nan_stretches_break_the_line():
    c = ProbCurve()
    c.add(0.0, 1.0, [0.1, 0.2, np.nan, np.nan, 0.3, 0.4])
    lines = c.window(0.0, 6.0, 100)
    assert [len(l) for l in lines] == [2, 2]
