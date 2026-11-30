"""Electrode shafts of an sEEG record: which contact is on which shaft, in which order, and which contacts are neighbours.

A contact is named ``<shaft>'<number>`` (``A'1`` ... ``H'12``; the prime is the left-hemisphere naming). Shafts are as long as the implant made them
(8-18 contacts in the 5-6 data); whether number 1 is the deep or the shallow end is not in the data (it needs the implant record).

**Identity**: a channel is identified by ``(branch, source index)``, never by its name: the same names occur in the scalp part of the same file
(``F'3`` the contact against ``F3`` the scalp electrode, ``D'1`` against the unused input ``D1``). ``uid`` makes that string.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CONTACT = re.compile(r"^([A-Za-z]{1,3})'(\d{1,2})$")
BRANCH_EEG, BRANCH_SEEG = "eeg", "seeg"


def uid(branch: str, source_index: int) -> str:
    return f"{branch}:{int(source_index)}"


def parse_contact(name: str) -> tuple[str, int] | None:
    m = CONTACT.match(name.strip())
    return (m.group(1), int(m.group(2))) if m else None


@dataclass(frozen=True)
class Shaft:
    name: str
    contacts: tuple[str, ...]  # names, in the order of the file
    numbers: tuple[int, ...]

    @property
    def complete(self) -> bool:
        """Numbers run 1..n without a gap."""
        return list(self.numbers) == list(range(1, len(self.numbers) + 1))

    def to_json(self) -> dict:
        return dict(name=self.name, contacts=list(self.contacts), numbers=list(self.numbers), complete=self.complete)

    @classmethod
    def from_json(cls, d: dict) -> "Shaft":
        return cls(d["name"], tuple(d["contacts"]), tuple(d["numbers"]))


def group_shafts(names: list[str]) -> list[Shaft]:
    """Shafts in order of first appearance; the contacts of one shaft in the order they have in ``names``. Names that are not contacts are ignored."""
    order: list[str] = []
    by: dict[str, list[tuple[int, str]]] = {}
    for n in names:
        p = parse_contact(n)
        if p is None:
            continue
        if p[0] not in by:
            order.append(p[0])
            by[p[0]] = []
        by[p[0]].append((p[1], n))
    return [Shaft(s, tuple(n for _, n in by[s]), tuple(k for k, _ in by[s])) for s in order]


def shaft_of(name: str) -> str:
    p = parse_contact(name)
    return p[0] if p else ""


def pair_name(a: str, b: str) -> str:
    return f"{a}-{b}"


def adjacent_pairs(shafts: list[Shaft], left_out: set[str] | frozenset[str] = frozenset()) -> list[tuple[str, str]]:
    """Bipolar pairs ``(contact n, contact n+1)`` of every shaft. A pair needs both contacts present, neither left out, and consecutive numbers (a left-out
    contact leaves a gap that is not bridged: the two contacts around it are not neighbours any more)."""
    out = []
    for s in shafts:
        have = {k: n for k, n in zip(s.numbers, s.contacts) if n not in left_out}
        for k in sorted(have):
            if k + 1 in have:
                out.append((have[k], have[k + 1]))
    return out

