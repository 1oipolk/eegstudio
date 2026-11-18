from eegstudio.ingest.channels import (CORE_19, classify_channels, has_core_19, layout_fingerprint, record_type, scalp_names)


def kinds(names):
    return {c.original: c.kind for c in classify_channels(names)}


def test_scalp_names_are_case_insensitive_and_canonicalised():
    infos = classify_channels(["FP1", "fz", "CZ", "Pz", "T3", "PG1", "A2", "FPZ"])
    assert [c.name for c in infos] == ["Fp1", "Fz", "Cz", "Pz", "T3", "PG1", "A2", "Fpz"]
    assert {c.kind for c in infos} == {"scalp"}


def test_seeg_contacts_aux_and_unknown():
    k = kinds(["A'1", "H'12", "EKG", "L", "r", "E", "X2", "DC07", "Events", "", "C59", "D19", "CH76"])
    assert k["A'1"] == k["H'12"] == "seeg"
    assert k["EKG"] == k["L"] == k["r"] == k["E"] == k["X2"] == k["DC07"] == k["Events"] == "aux"
    assert k[""] == k["C59"] == k["D19"] == k["CH76"] == "unknown"


def test_case_only_duplicates_are_kept_apart_not_merged():
    infos = classify_channels(["EKG", "ekg", "L", "l", "R", "r"])
    assert [c.name for c in infos] == ["EKG", "EKG#2", "L", "L#2", "R", "R#2"]
    assert len({c.name for c in infos}) == 6
    assert all("same name" in c.evidence for c in infos if c.name.endswith("#2"))


def test_empty_names_get_unique_placeholders():
    infos = classify_channels(["", "", "Fp1"])
    assert infos[0].name == "ch0" and infos[1].name == "ch1" and infos[2].name == "Fp1"


def test_record_types():
    eeg = CORE_19 + ["T1", "T2", "PG1", "PG2", "A1", "A2", "E", "X1"]
    seeg = [f"A'{i}" for i in range(1, 13)] + [f"H'{i}" for i in range(1, 13)]
    scalp_upper = [n.upper() for n in CORE_19]
    assert record_type(classify_channels(eeg)) == "eeg_only"
    assert record_type(classify_channels(seeg + ["EKG", "DC01"])) == "seeg_only"
    assert record_type(classify_channels(seeg + scalp_upper)) == "seeg_with_scalp"
    assert record_type(classify_channels(["X1", "X2"])) == "unknown"
    partial = [n for n in CORE_19 if n != "O2"]
    assert not has_core_19(classify_channels(partial))
    assert record_type(classify_channels(seeg + partial)) == "seeg_only"


def test_fingerprint_depends_on_order_and_spelling():
    a = layout_fingerprint(["Fp1", "Fp2"])
    assert a == layout_fingerprint(["Fp1", "Fp2"])
    assert a != layout_fingerprint(["Fp2", "Fp1"]) and a != layout_fingerprint(["FP1", "Fp2"])


def test_scalp_names_helper():
    assert scalp_names(classify_channels(["Fp1", "A'1", "EKG"])) == {"Fp1"}
