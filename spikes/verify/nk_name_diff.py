import sys, json
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
from eegstudio.ingest.nk import read_header
recs = json.load(open(r"D:/Projects/Motion/Epilepsy/disk_reports/5-6_4856B3B9/records.json", encoding="utf-8"))
x = next(r for r in recs if r["modality"] == "EEG"); path = "Z:/5-6/" + x["record_key"] + ".EEG"
h = read_header(path)
d = [(i, a, b) for i, (a, b) in enumerate(zip(h.channel_names, x["channel_names"][:-1])) if a != b]
print("diff count", len(d)); print(d[:12])
import os; print("21E exists:", os.path.exists(path[:-4] + ".21E"), "| indices", h.physical_channel_indices[:6])
