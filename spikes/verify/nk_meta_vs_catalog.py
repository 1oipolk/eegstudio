"""Compare the new LOG/CMT/PNT parsers with the old catalog for all 374 records (read-only)."""
import sys, json, collections
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
from eegstudio.ingest.nk_meta import read_cmt, read_log, read_pnt
recs = json.load(open(r"D:/Projects/Motion/Epilepsy/disk_reports/5-6_4856B3B9/records.json", encoding="utf-8"))
bad = collections.Counter(); n = 0; keys = {}; cat = {}
for x in recs:
    base = "Z:/5-6/" + x["record_key"]
    n += 1
    log = read_log(base + ".LOG")
    if [(e["text"], round(e["time_seconds"], 3)) for e in log] != [(e["text"], round(e["time_seconds"], 3)) for e in x["log_events"]]: bad["log"] += 1
    cmt = read_cmt(base + ".CMT")
    if cmt["active_count"] != x["cmt"]["active_count"] or cmt["slot_count"] != x["cmt"]["slot_count"]: bad["cmt"] += 1
    pnt = read_pnt(base + ".PNT")
    p = x["patient"]
    if pnt["start_local"].replace("-", "").replace(":", "").replace("T", "") != p["start_time"]: bad["start"] += 1
    if pnt["model"] != p["model"]: bad["model"] += 1
    keys.setdefault(pnt["patient_key"], set()).add(x["patient_key"])
    cat.setdefault(x["patient_key"], set()).add(pnt["patient_key"])
same_partition = len(keys) == len(cat) and all(len(v) == 1 for v in keys.values()) and all(len(v) == 1 for v in cat.values())
print(f"patient groups: new {len(keys)} vs catalog {len(cat)}; identical partition: {same_partition}")
print(f"{n} records; mismatches vs catalog: {dict(bad) or 'none'}")
