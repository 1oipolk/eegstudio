import json, collections, sys
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
from eegstudio.ingest.channels import classify_channels, record_type, layout_fingerprint, has_core_19
r = json.load(open(r"D:/Projects/Motion/Epilepsy/disk_reports/5-6_4856B3B9/records.json", encoding="utf-8"))
c = collections.Counter(); layouts = collections.defaultdict(set); kinds = collections.defaultdict(collections.Counter)
for x in r:
    infos = classify_channels(x["channel_names"]); t = record_type(infos)
    c[(x["modality"], t)] += 1; layouts[x["modality"]].add(layout_fingerprint(x["channel_names"]))
    if x["modality"] == "SEEG" and t == "seeg_with_scalp" and not kinds["SEEG_scalp"]:
        kinds["SEEG_scalp"] = collections.Counter(i.kind for i in infos)
        print("example seeg_with_scalp scalp channels:", [i.name for i in infos if i.kind == "scalp"])
        print("  unknown:", [i.original for i in infos if i.kind == "unknown"][:12], "... total", sum(i.kind == "unknown" for i in infos))
    if x["modality"] == "EEG" and not kinds["EEG"]:
        kinds["EEG"] = collections.Counter(i.kind for i in infos); print("EEG kinds:", dict(kinds["EEG"]), "| unknown:", [i.original for i in infos if i.kind == "unknown"], "| #2:", [i.name for i in infos if "#" in i.name])
print(dict(c)); print({k: len(v) for k, v in layouts.items()}, "layouts")
print("kinds in sEEG+scalp example:", dict(kinds["SEEG_scalp"]))
