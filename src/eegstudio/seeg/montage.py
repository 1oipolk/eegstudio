"""References of the sEEG branch: average (global or per shaft) and bipolar, each editable by hand (Qt-free).

``MontageSpec`` says what the person wants; ``build`` turns it into a matrix over the contacts that are kept (contacts the person removed from the record
are not in it: they are neither averaged nor paired). The reference is applied to the electrode signals at the END of the chain (the filters are linear, so it
could sit anywhere; the quality aids and the removal of contacts work on electrodes), as in the EEG branch (P20).

* ``average``  a contact minus the mean of its group (all kept contacts = ``global``, the kept contacts of its shaft = ``shaft``). A manual grouping
  (``groups``: contact -> group name) replaces the scope; a group with one contact has no reference and gives no row.
* ``bipolar``  ``contact n - contact n+1`` of every shaft (rows named ``A'1-A'2``); a manual list of pairs (``pairs``) replaces the adjacent ones. A pair with
  a removed contact gives no row; a contact with no neighbour has none.
* ``laplacian``  a contact minus the mean of its two neighbours on the shaft, ``x[n] - (x[n-1] + x[n+1]) / 2`` (rows named like the contact). Both neighbours must be
  there (numbers n-1 and n+1, neither removed: a removed contact leaves a gap that is not bridged), so the two end contacts of a shaft and the contacts next to a removed one
  have no row. A local reference: it keeps what the contact sees that its neighbours do not. Li 2018 found the cross-channel correlation 0.31 (monopolar) -> 0.06 (Laplacian) but
  states that its data support no conclusion about epileptic activity. Not editable by hand (the neighbours are the shaft's geometry).
* ``monopolar``  the contacts as recorded (the recording reference of the system, which is not known for these files).

No literature found says which of these is better for seizure detection or HFO (``docs/p23_seeg_survey.md`` section 2); the default is the person's choice.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from .shafts import Shaft, adjacent_pairs, pair_name, shaft_of

KINDS = ("monopolar", "average", "bipolar", "laplacian")
SCOPES = ("global", "shaft")


@dataclass
class MontageSpec:
    kind: str = "bipolar"
    scope: str = "shaft"  # average only
    pairs: list[list[str]] | None = None  # bipolar only: None = adjacent contacts of every shaft
    groups: dict[str, str] | None = None  # average only: contact -> group name; None = by ``scope``

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"montage kind must be one of {KINDS}, not {self.kind!r}")
        if self.scope not in SCOPES:
            raise ValueError(f"average scope must be one of {SCOPES}, not {self.scope!r}")

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict | None) -> "MontageSpec":
        return cls(**(d or {}))

    def label(self) -> str:
        if self.kind == "monopolar":
            return "单极（原样）"
        if self.kind == "laplacian":
            return "Laplacian：触点减同轴两邻点的平均"
        if self.kind == "average":
            return "平均：" + ("手动分组" if self.groups else "全部触点" if self.scope == "global" else "同轴")
        return "双极：" + ("手动配对" if self.pairs is not None else "同轴相邻")


@dataclass
class Montage:
    names: list[str]  # rows of the result
    matrix: np.ndarray  # (rows, input contacts) float64
    inputs: list[str]  # the input contacts (kept ones, in record order)
    dropped: list[str] = field(default_factory=list)  # what gave no row, and why (text)
    groups: dict[str, list[str]] = field(default_factory=dict)  # average: group -> members (those that were used)
    kind: str = ""
    member_rows: dict[str, list[int]] = field(default_factory=dict)  # average: group -> indices of its members among the inputs (rows are in this order)

    def apply(self, x: np.ndarray, treated: np.ndarray | None = None, excluded: np.ndarray | None = None) -> np.ndarray:
        """``x``: (inputs, samples). ``treated`` (bool, same shape): moments at which an input contact is zeroed (``zero``): a row that needs such a contact is 0 there, and an
        average does not contain it (the mean is over the contacts that are there; a contact with nothing to be averaged against is 0). ``excluded``: moments at which an
        input is out of the reference but its signal kept (``exclude``): an average leaves it out of the mean (its own row is still its signal minus the others' mean; if
        every member of a group is out, the mean of all of them is used), a bipolar or Laplacian row keeps its value (the export's masks say it)."""
        zero = treated is not None and treated.any()
        out_ = excluded is not None and excluded.any()
        if not zero and not out_:
            return self.matrix @ x
        if self.kind == "average":
            tz = treated if zero else np.zeros(x.shape, bool)
            tx = (excluded | tz) if out_ else tz
            res = np.empty((len(self.names), x.shape[1]))
            r = 0
            for idx in self.member_rows.values():
                ok = (~tx[idx]).astype(float)
                n_ok = ok.sum(axis=0)
                mean = (x[idx] * ok).sum(axis=0) / np.maximum(n_ok, 1.0)
                if out_:  # (every member out at once: the plain mean of those not zeroed)
                    nz = (~tz[idx]).astype(float)
                    alt = (x[idx] * nz).sum(axis=0) / np.maximum(nz.sum(axis=0), 1.0)
                    mean = np.where(n_ok > 0, mean, alt)
                res[r:r + len(idx)] = (x[idx] - mean) * (~tz[idx])
                r += len(idx)
            return res
        y = self.matrix @ x
        if zero:
            y[((np.abs(self.matrix) > 0).astype(float) @ treated.astype(float)) > 0] = 0.0
        return y


def build(spec: MontageSpec, contacts: list[str], shafts: list[Shaft], left_out: set[str] | frozenset[str] = frozenset()) -> Montage:
    """``contacts``: all contacts of the record in file order. Returns the montage over the kept ones."""
    left = set(left_out)
    inputs = [c for c in contacts if c not in left]
    at = {c: i for i, c in enumerate(inputs)}
    n = len(inputs)
    dropped = [f"{c}（已去掉的触点）" for c in contacts if c in left]
    if spec.kind == "monopolar":
        return Montage(list(inputs), np.eye(n), inputs, dropped, kind="monopolar")
    if spec.kind == "laplacian":
        around = laplacian_neighbours(shafts, left)
        rows, names = [], []
        for c in inputs:
            if c not in around:
                dropped.append(f"{c}（没有两个邻点）")
                continue
            a, b = around[c]
            r = np.zeros(n)
            r[at[c]], r[at[a]], r[at[b]] = 1.0, -0.5, -0.5
            rows.append(r)
            names.append(c)
        return Montage(names, np.array(rows).reshape(len(rows), n), inputs, dropped, kind="laplacian")
    if spec.kind == "bipolar":
        pairs = [tuple(p) for p in spec.pairs] if spec.pairs is not None else adjacent_pairs(shafts, left)
        rows, names = [], []
        for a, b in pairs:
            if a in left or b in left:
                dropped.append(f"{pair_name(a, b)}（含已去掉的触点）")
                continue
            if a not in at or b not in at:
                dropped.append(f"{pair_name(a, b)}（触点不在记录里）")
                continue
            r = np.zeros(n)
            r[at[a]], r[at[b]] = 1.0, -1.0
            rows.append(r)
            names.append(pair_name(a, b))
        used = {c for p in pairs for c in p}
        dropped += [f"{c}（没有邻点，不成对）" for c in inputs if c not in used and spec.pairs is None]
        return Montage(names, np.array(rows).reshape(len(rows), n), inputs, dropped, kind="bipolar")
    # average
    groups: dict[str, list[str]] = {}
    for c in inputs:
        g = spec.groups.get(c) if spec.groups else None
        if g is None and not spec.groups:
            g = "all" if spec.scope == "global" else (shaft_of(c) or "other")
        if g is None:
            dropped.append(f"{c}（不在任何分组里）")
            continue
        groups.setdefault(g, []).append(c)
    rows, names, used = [], [], {}
    for g, members in groups.items():
        if len(members) < 2:
            dropped.append(f"{members[0]}（分组“{g}”只有一个触点，没有参考）")
            continue
        used[g] = members
        for c in members:
            r = np.zeros(n)
            r[[at[m] for m in members]] = -1.0 / len(members)
            r[at[c]] += 1.0
            rows.append(r)
            names.append(c)
    return Montage(names, np.array(rows).reshape(len(rows), n), inputs, dropped, used, "average", {g: [at[m] for m in members] for g, members in used.items()})


def laplacian_neighbours(shafts: list[Shaft], left_out: set[str] | frozenset[str] = frozenset()) -> dict[str, tuple[str, str]]:
    """contact -> (contact n-1, contact n+1) of the same shaft, for the contacts that have both (neither removed)."""
    out = {}
    for s in shafts:
        have = {k: n for k, n in zip(s.numbers, s.contacts) if n not in left_out}
        for k, c in have.items():
            if k - 1 in have and k + 1 in have:
                out[c] = (have[k - 1], have[k + 1])
    return out


def neighbours_of(shafts: list[Shaft], contact: str) -> list[str]:
    """The contacts with the numbers n-1 and n+1 on the shaft of ``contact`` (whichever exist), removed or not."""
    for s in shafts:
        if contact in s.contacts:
            k = s.numbers[s.contacts.index(contact)]
            by = dict(zip(s.numbers, s.contacts))
            return [by[j] for j in (k - 1, k + 1) if j in by]
    return []


# ---------------------------------------------------------------------------------------------------- manual editing (the window's point-and-click)
def toggle_pair(spec: MontageSpec, a: str, b: str, shafts: list[Shaft], left_out=frozenset()) -> MontageSpec:
    """Add the pair (a, b) to the bipolar list, or take it out when it is in it. The first edit starts from the adjacent pairs."""
    pairs = [list(p) for p in (spec.pairs if spec.pairs is not None else adjacent_pairs(shafts, left_out))]
    key = {tuple(p) for p in pairs}
    if (a, b) in key:
        pairs = [p for p in pairs if tuple(p) != (a, b)]
    elif (b, a) in key:
        pairs = [p for p in pairs if tuple(p) != (b, a)]
    else:
        if a == b:
            raise ValueError("a pair needs two different contacts")
        pairs.append([a, b])
    return MontageSpec("bipolar", spec.scope, pairs, spec.groups)


def set_group(spec: MontageSpec, contacts: list[str], group: str | None, all_contacts: list[str], shafts: list[Shaft]) -> MontageSpec:
    """Put ``contacts`` into the group ``group`` (None: out of every group). The first edit starts from the grouping of the scope."""
    if spec.groups:
        cur = dict(spec.groups)
    else:
        cur = {c: ("all" if spec.scope == "global" else (shaft_of(c) or "other")) for c in all_contacts}
    for c in contacts:
        if group is None:
            cur.pop(c, None)
        else:
            cur[c] = group
    return MontageSpec("average", spec.scope, spec.pairs, cur)


# ---------------------------------------------------------------------------------------------------- masks of pair rows
def split_pair(name: str) -> tuple[str, str] | None:
    """``A'1-A'2`` -> (``A'1``, ``A'2``); None when the row is not a pair (contact names contain no hyphen)."""
    parts = name.split("-")
    return (parts[0], parts[1]) if len(parts) == 2 and parts[0] and parts[1] else None


def pair_masks(masks: list[dict], rows: list[str]) -> list[dict]:
    """The masks of contacts as the masks of the pair rows that use them (a pair is bad where either contact is); masks of rows that are not pairs are kept."""
    by_contact: dict[str, list[str]] = {}
    for r in rows:
        for c in split_pair(r) or ():
            by_contact.setdefault(c, []).append(r)
    out = []
    for m in masks:
        out += [dict(m, channel=r, derived_from=m["channel"]) for r in by_contact.get(m.get("channel"), [])]
        if m.get("channel") in rows and split_pair(m["channel"]) is None:
            out.append(m)
    return out
