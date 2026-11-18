"""Inspect the DINO-EEG checkpoint WITHOUT unpickling: list the classes it references and top-level dict keys."""
import pickletools, sys, zipfile, collections
path = r"D:/Projects/Motion/Epilepsy/DetectionModels/DINO_EEG/DINO_EEG.pth"
with zipfile.ZipFile(path) as z:
    name = next(n for n in z.namelist() if n.endswith("data.pkl")); data = z.read(name)
globals_, strings = collections.Counter(), []
prev = []
for op, arg, pos in pickletools.genops(data):
    if op.name in ("GLOBAL", "STACK_GLOBAL"):
        globals_[arg if op.name == "GLOBAL" else tuple(prev[-2:])] += 1
    if op.name in ("SHORT_BINUNICODE", "BINUNICODE", "UNICODE"):
        strings.append(arg)
    prev.append(arg)
    if len(prev) > 3: prev.pop(0)
print("classes referenced by the pickle:", dict(globals_))
top = [s for s in strings if not s.startswith(("transformer.", "backbone.", "input_proj.", "class_embed.", "bbox_embed.", "label_enc"))]
print("non-tensor-name strings (first 60):", top[:60])
