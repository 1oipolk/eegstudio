"""P0: can the released DINO-EEG checkpoint be built and loaded on torch 2.11 / RTX 5080 without touching the repo?

Run: envs/detect/.venv/Scripts/python.exe -I spikes/dino_load.py [cpu|cuda]
Workarounds (all inside this process, DetectionModels is not modified):
  * shim module `MultiScaleDeformableAttention` -> the repo's own pure-PyTorch implementation (no CUDA op build)
  * `torch.load` of the ImageNet Swin-L weights (not available, not needed: the full state dict overrides them) -> empty dict
  * the checkpoint is read with weights_only=True (only argparse.Namespace allowed)
"""
import argparse
import sys
import time
import types

import torch

REPO = r"D:/Projects/Motion/Epilepsy/DetectionModels/DINO_EEG/DINO-EEG-main/2_dino_eeg"
WEIGHTS = r"D:/Projects/Motion/Epilepsy/DetectionModels/DINO_EEG/DINO_EEG.pth"
device = sys.argv[1] if len(sys.argv) > 1 else "cpu"

sys.path.insert(0, REPO)
shim = types.ModuleType("MultiScaleDeformableAttention")


def ms_deform_attn_forward(value, shapes, level_start_index, sampling_locations, attention_weights, im2col_step):
    from models.dino.ops.functions.ms_deform_attn_func import ms_deform_attn_core_pytorch
    return ms_deform_attn_core_pytorch(value, shapes, sampling_locations, attention_weights)


shim.ms_deform_attn_forward = ms_deform_attn_forward
sys.modules["MultiScaleDeformableAttention"] = shim

torch.serialization.add_safe_globals([argparse.Namespace])
t = time.time()
ck = torch.load(WEIGHTS, map_location="cpu", weights_only=True)
print(f"checkpoint read in {time.time()-t:.1f}s")
args = argparse.Namespace(**vars(ck["args"]))
args.device = device

_orig_load = torch.load


def _load(path, *a, **k):
    if "swin_large_patch4_window12_384_22k" in str(path):
        return {"model": {}}
    return _orig_load(path, *a, **k)


torch.load = _load
try:
    from models.dino.dino import build_dino
    t = time.time()
    model, criterion, postprocessors = build_dino(args)
finally:
    torch.load = _orig_load
print(f"model built in {time.time()-t:.1f}s: {sum(p.numel() for p in model.parameters())/1e6:.1f} M parameters")
state = {k.replace("module.", ""): v for k, v in ck["model"].items()}
missing, unexpected = model.load_state_dict(state, strict=False)
print("missing keys:", len(missing), missing[:6])
print("unexpected keys:", len(unexpected), unexpected[:6])
model.eval().to(device)
print("ready on", device, "| postprocess num_select", getattr(postprocessors["bbox"], "num_select", None))
