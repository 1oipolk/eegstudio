"""The step page works for any set of step cards (``pipeline.cards.CardSet``): the EEG branch's is unchanged, a second set (here a toy one) drives the same backend."""
import pytest
from PyQt6.QtCore import QCoreApplication

from eegstudio.pipeline import cards as cd

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.prep_backend import PrepBackend  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


class ToyCards(cd.CardSet):
    name = "toy"
    cards = (cd.Card("one", "① 一", "T1", (("t.one_on", "一"),), (cd.Param("t.a", "甲", "float", 0, 10, 1, "Hz"), cd.Param("t.mode", "方式", "choice", choices=("x", "y")))),
             cd.Card("two", "② 二", "T2", (), (cd.Param("t.b", "乙", "int", 0, 5, 1, "", advanced=True),)),
             cd.Card("three", "③ 三", "T3", (), ()))
    first, final, never_locked = "one", "three", frozenset({"T3"})

    def card_values(self, cfg, card):
        return [dict(key=p.key, label=p.label, kind=p.kind, lo=p.lo, hi=p.hi, step=p.step, unit=p.unit, choices=list(p.choices), advanced=p.advanced, help=p.help,
                     value=cfg[p.key]) for p in self.by_name[card].params]

    def part_values(self, cfg, card):
        return [dict(key=k, label=lab, on=cfg[k]) for k, lab in self.by_name[card].parts]

    def is_enabled(self, cfg, card):
        parts = self.part_values(cfg, card)
        return any(p["on"] for p in parts) if parts else True

    def get_value(self, cfg, key):
        return cfg[key]

    def choice_label(self, key, choice):
        return {"x": "叉", "y": "歪"}[choice]

    def work_text(self, w):
        return "玩具：" + w["qc"]


class ToySession:
    """The protocol the step page speaks (the EEG branch's PrepSession / GroupSession and the sEEG branch's sessions meet it)."""

    def __init__(self):
        self.cfg = {"t.one_on": True, "t.a": 3.0, "t.mode": "x", "t.b": 1}
        self.confirmed: dict = {}
        self.ran: set = set()

    def issues(self):
        return [cd.Issue("warning", "two", "注意乙")] if self.cfg["t.b"] > 3 else []

    def items(self):
        return []

    def state(self):
        return "none"

    def pending(self):
        return 0

    def work_status(self):
        return dict(qc="ok", asr="off", ready=True)

    def work_ready(self):
        return True

    def step_confirmation(self, card):
        return self.confirmed.get(card)

    def confirm_step(self, card, by):
        self.confirmed[card] = dict(by=by, at="2026-12-03T10:00:00")

    def stage_state(self, card):
        return "ran" if card in self.ran else "none"

    def stage_counts(self, card):
        return dict(ran=int(card in self.ran), total=1)

    def set_value(self, key, value):
        if key == "t.a" and not 0 <= float(value) <= 10:
            return "甲应在 0–10 Hz 之间"
        self.cfg[key] = type(self.cfg[key])(value)
        return ""

    def set_switch(self, card, on):
        self.cfg["t.one_on"] = bool(on)

    def set_part(self, key, on):
        self.cfg[key] = bool(on)

    def info(self):
        return "玩具记录"

    def channel_names(self):
        return []

    def final_rows(self):
        return []


def test_the_eeg_set_is_the_old_cards_unchanged():
    assert cd.EEG.cards is cd.CARDS and cd.EEG.first == "qc_mask" and cd.EEG.final == "residual" and cd.EEG.never_locked == {"S7"}
    assert cd.EEG.has_switch(cd.CARD_BY_NAME["reref"]) and not cd.EEG.has_switch(cd.CARD_BY_NAME["qc_mask"])
    assert cd.EEG.choice_label("processing.reference", "bipolar").startswith("双极") and cd.EEG.choice_label("processing.output_hz", 250) == "250 Hz"
    assert cd.EEG.run_label("qc_mask") == "运行质量检测" and cd.EEG.run_label("residual") == "运行到最后（全部）" and cd.EEG.run_label("asr") == "运行到此步"


def test_a_second_card_set_drives_the_same_step_page():
    s = ToySession()
    be = PrepBackend(s, "tester", cs=ToyCards())
    assert [c["name"] for c in be.cards] == ["one", "two", "three"] and be.selected == "one" and be.stepCount == 3 and be.workText == "玩具：ok"
    one = be.cards[0]
    assert one["hasSwitch"] and not be.cards[1]["hasSwitch"] and one["runLabel"] == "运行到此步" and be.cards[2]["runLabel"] == "运行到最后（全部）"
    assert [p["key"] for p in one["key"]] == ["t.a", "t.mode"] and one["key"][1]["choiceLabels"] == ["叉", "歪"] and be.cards[1]["advanced"][0]["key"] == "t.b"
    assert be.setParam("t.a", 20) != "" and be.cards[0]["key"][0]["error"] != ""  # refused, shown on the row
    be.setParam("t.a", 5)
    assert s.cfg["t.a"] == 5.0 and be.cards[0]["key"][0]["error"] == ""
    be.setParam("t.b", 4)
    assert be.cards[1]["issues"][0]["text"] == "注意乙" and be.issues[0]["card"] == "② 二"
    be.setSwitch("one", False)
    assert not be.cards[0]["enabled"]
    be.select("two")
    assert be.selected == "two"
    assert be.confirmStep("one") and be.cards[0]["confirmed"] and be.reviewed == 1 and "① 一" in be.message
    be.select("nonsense")
    assert be.selected == "two"


def test_the_stages_after_the_one_looked_at_are_locked_but_not_the_final_one():
    s = ToySession()
    be = PrepBackend(s, "tester", cs=ToyCards())
    be._work_active = True
    be._refresh()
    assert be.lockedStages == ["T2"]  # (T3 is the final stage: never locked)
