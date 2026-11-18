import argparse, json, torch
torch.serialization.add_safe_globals([argparse.Namespace])
ck = torch.load(r"D:/Projects/Motion/Epilepsy/DetectionModels/DINO_EEG/DINO_EEG.pth", map_location="cpu", weights_only=True)
print("top-level keys:", list(ck))
a = vars(ck["args"]) if "args" in ck else {}
print("n args:", len(a))
keys = ["modelname","backbone","dataset_file","num_classes","num_queries","hidden_dim","enc_layers","dec_layers","dim_feedforward","nheads",
        "dropout","num_feature_levels","enc_n_points","dec_n_points","two_stage_type","two_stage_class_embed_share","two_stage_bbox_embed_share",
        "use_dn","dn_number","dn_box_noise_scale","dn_label_noise_ratio","return_interm_indices","dilation","pe_temperatureH","pe_temperatureW",
        "pos_embed_type","position_embedding","fix_refpoints_hw","query_dim","transformer_activation","num_select","nms_iou_threshold",
        "dec_pred_bbox_embed_share","dec_pred_class_embed_share","decoder_sa_type","decoder_module_seq","use_deformable_box_attn","box_attn_type",
        "num_patterns","random_refpoints_xy","unic_layers","pre_norm","add_channel_attention","add_pos_value","dabdetr_deformable_encoder",
        "dabdetr_deformable_decoder","use_detached_boxes_dec_out","batch_norm_type","backbone_freeze_keywords","interm_loss_coef","freeze_keywords",
        "lr","epochs","eval","device","threshold","nq","NQ","stft","image_size","input_size","freq_bins","time_dim"]
for k in keys:
    if k in a: print(f"  {k} = {a[k]}")
rest = sorted(set(a) - set(keys)); print("other args:", {k: a[k] for k in rest if not isinstance(a[k], (list, dict)) or len(str(a[k])) < 80})
n = sum(v.numel() for v in ck["model"].values() if hasattr(v, "numel")); print("parameters: %.1f M" % (n / 1e6), "| tensors:", len(ck["model"]))
print("sample shapes:", {k: tuple(v.shape) for k, v in list(ck["model"].items())[:3]})
