"""Every parameter of a step card says what it does (2026-12-10: the step page writes the explanation under every parameter, not only under the folded-away ones)."""
from eegstudio.pipeline import cards as eeg_cards
from eegstudio.seeg import cards as seeg_cards


def test_every_parameter_of_both_branches_has_an_explanation():
    missing = [(name, c.name, p.key) for name, cards in (("eeg", eeg_cards.CARDS), ("seeg", seeg_cards.CARDS)) for c in cards for p in c.params if len(p.help.strip()) < 8]
    assert not missing, missing


def test_the_step_page_writes_the_explanation_under_the_main_parameters_too():
    from pathlib import Path
    qml = (Path(eeg_cards.__file__).resolve().parents[1] / "ui" / "qml" / "StepWorkbench.qml").read_text(encoding="utf-8")
    rows = [ln for ln in qml.splitlines() if "ParamRow {" in ln]
    assert len(rows) == 2 and all("showHelp: true" in ln for ln in rows)
