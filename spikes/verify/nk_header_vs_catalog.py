import sys, json, time, collections
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
from eegstudio.ingest.nk import read_header
recs = json.load(open(r"D:/Projects/Motion/Epilepsy/disk_reports/5-6_4856B3B9/records.json", encoding="utf-8"))
bad = collections.Counter(); t = time.time(); n = 0; codes = collections.Counter(); errors = []
for x in recs:
    path = "Z:/5-6/" + x["record_key"] + ".EEG"
    try:
        h = read_header(path)
    except Exception as e:
        errors.append((x["record_key"].split("/")[-1], repr(e)[:90])); continue
    n += 1; c = x["header"]
    if h.n_channels + 1 != c["n_channels"]: bad["n_channels"] += 1
    if h.n_samples != c["n_samples"]: bad["n_samples"] += 1
    if h.fs != c["sfreq_hz"]: bad["fs"] += 1
    if h.data_offset != c["data_offset"]: bad["data_offset"] += 1
    if list(h.channel_names) != x["channel_names"][:-1]: bad["names"] += 1
    if x["channel_names"][-1] != "Events": bad["events_last"] += 1
    codes.update(h.sensitivity_codes)
print(f"headers parsed: {n}/{len(recs)} in {time.time()-t:.1f}s; mismatches vs catalog: {dict(bad) or 'none'}")
print("sensitivity codes over all channels of all files:", {hex(k): v for k, v in codes.items()})
print("errors:", errors[:5], len(errors))
