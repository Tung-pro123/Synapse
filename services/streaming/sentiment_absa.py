"""Multi-task ViSoBERT ABSA model, text normalizer, trainer, and split evaluator for Synapse."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import random
import re
import time
import unicodedata
from typing import Any

from .data_io import read_rows, write_rows
from .sentiment_pilot import ASPECTS, FILM_ASPECTS, INTENTS, POLARITIES

ASPECT_CLASSES = ("none", *POLARITIES)
ASPECT_LABEL_TO_ID = {label: idx for idx, label in enumerate(ASPECT_CLASSES)}
DEFAULT_BACKBONE = "uitnlp/visobert"

_SHORTCODE_ALIASES: dict[str, str] = {
    "face_with_tears_of_joy": "😂",
    "red_heart": "❤️",
    "smiling_face_with_hearts": "🥰",
    "crying_face": "😢",
    "grinning_face_with_sweat": "😅",
    "loudly_crying_face": "😭",
    "rolling_on_the_floor_laughing": "🤣",
    "thumbs_up": "👍",
    "thumbs_down": "👎",
    "party_popper": "🎉",
    "smiling_face_with_smiling_eyes": "😊",
    "beaming_face_with_smiling_eyes": "😁",
    "pleading_face": "🥺",
    "slightly_smiling_face": "🙂",
    "relieved_face": "😌",
    "fire": "🔥",
    "smiling_face_with_tear": "🥲",
    "flushed_face": "😳",
    "face_with_rolling_eyes": "🙄",
    "pensive_face": "😔",
    "smirking_face": "😏",
    "face_with_open_mouth": "😮",
    "grinning_face": "😀",
    "clapping_hands": "👏",
    "thinking_face": "🤔",
    "disappointed_face": "😞",
    "heart_eyes": "😍",
    "smiling_face_with_heart_eyes": "😍",
    "smiling_face_with_heart-eyes": "😍",
    "folded_hands": "🙏",
    "broken_heart": "💔",
    "angry_face": "😠",
    "pouting_face": "😡",
    "upside-down_face": "🙃",
    "upside_down_face": "🙃",
    "star-struck": "🤩",
    "star_struck": "🤩",
}

_SHORTCODE_RE = re.compile(r":\s*([a-z][a-z0-9_-]{1,40})\s*:", re.IGNORECASE)
_WORD_SEG_UNDERSCORE_RE = re.compile(r"(?<=[^\W\d_])_(?=[^\W\d_])")


def _replace_shortcode(match: re.Match[str]) -> str:
    key = match.group(1).strip().lower()
    if key in _SHORTCODE_ALIASES:
        return f" {_SHORTCODE_ALIASES[key]} "
    unicode_name = key.replace("_", " ").replace("-", " ").upper()
    try:
        ch = unicodedata.lookup(unicode_name)
        return f" {ch} "
    except KeyError:
        return match.group(0)


def normalize_social_text(text: str | None) -> str:
    """Convert ViMovieABSA CLDR emoji shortcodes and word-segmentation underscores to natural Vietnamese."""
    raw = unicodedata.normalize("NFC", str(text or ""))
    if not raw.strip():
        return ""
    with_emojis = _SHORTCODE_RE.sub(_replace_shortcode, raw)
    unsegmented = _WORD_SEG_UNDERSCORE_RE.sub(" ", with_emojis)
    return " ".join(unsegmented.split())


def encode_record_targets(row: dict[str, Any]) -> dict[str, Any]:
    """Encode a unified corpus row into masked multi-task aspect, intent, and uncertain targets."""
    aspect_targets = [-100] * len(ASPECTS)
    intent_targets = [0.0] * len(INTENTS)
    intent_mask = 0.0
    uncertain_target = 0.0
    uncertain_mask = 0.0

    aspect_labels = row.get("aspect_labels")
    ann = row.get("annotation")

    if isinstance(aspect_labels, dict):
        for idx, aspect in enumerate(FILM_ASPECTS):
            val = aspect_labels.get(aspect)
            if val in ASPECT_LABEL_TO_ID:
                aspect_targets[idx] = ASPECT_LABEL_TO_ID[val]
        # Note: playback (index 6) remains masked (-100) for upstream ViMovieABSA rows

    if isinstance(ann, dict):
        status = ann.get("status")
        if status == "uncertain":
            uncertain_target = 1.0
            uncertain_mask = 1.0
            intent_mask = 1.0
        elif status == "labeled":
            uncertain_target = 0.0
            uncertain_mask = 1.0
            intent_mask = 1.0
            intents = set(ann.get("intents") or [])
            for idx, name in enumerate(INTENTS):
                if name in intents:
                    intent_targets[idx] = 1.0
            opinions = {
                op["aspect"]: op["sentiment"]
                for op in (ann.get("opinions") or [])
                if op.get("aspect") in ASPECTS and op.get("sentiment") in POLARITIES
            }
            for idx, aspect in enumerate(ASPECTS):
                aspect_targets[idx] = ASPECT_LABEL_TO_ID[opinions.get(aspect, "none")]

    return {
        "aspect_targets": aspect_targets,
        "intent_targets": intent_targets,
        "intent_mask": intent_mask,
        "uncertain_target": uncertain_target,
        "uncertain_mask": uncertain_mask,
    }


def compute_aspect_class_weights(
    records: list[dict[str, Any]],
    *,
    max_weight: float = 3.5,
) -> list[list[float]]:
    """Compute bounded inverse-sqrt class weights per aspect strictly on training targets."""
    per_aspect_counts = [Counter() for _ in ASPECTS]
    for row in records:
        targets = encode_record_targets(row)["aspect_targets"]
        for a_idx, cls_id in enumerate(targets):
            if cls_id >= 0:
                per_aspect_counts[a_idx][cls_id] += 1

    weights: list[list[float]] = []
    for counts in per_aspect_counts:
        total = sum(counts.values())
        if total == 0:
            weights.append([1.0] * len(ASPECT_CLASSES))
            continue
        none_count = max(counts.get(0, 1), 1)
        row_w: list[float] = []
        for cls_id in range(len(ASPECT_CLASSES)):
            cnt = counts.get(cls_id, 0)
            if cnt == 0:
                row_w.append(1.0)
            elif cls_id == 0:
                row_w.append(1.0)
            else:
                # Dampen extreme rare ratios while boosting non-none recall on sparse film/playback aspects
                raw_w = (none_count / cnt) ** 0.45
                row_w.append(round(min(max(raw_w, 1.0), max_weight), 4))
        weights.append(row_w)
    return weights


SILVER_LABEL_ORIGINS = {"gemini_silver", "gemini_escalated"}


def is_silver_row(row: dict[str, Any]) -> bool:
    """Return True for unverified LLM/teacher silver-labeled records."""
    return str(row.get("label_origin") or "") in SILVER_LABEL_ORIGINS or row.get("quality_tier") == "silver"


def is_reference_label(row: dict[str, Any]) -> bool:
    """Use upstream annotations and human-reviewed labels for model selection."""
    return row.get("label_origin") in {"upstream", "human_verified", "human_agreed", "human_gold", "human_single"}


def row_sample_weight(row: dict[str, Any]) -> float:
    """Return per-sample training loss weight (Gold/Upstream=1.0, Silver=0.35 by default)."""
    if row.get("sample_weight") is not None:
        return max(0.05, float(row["sample_weight"]))
    return 0.35 if is_silver_row(row) else 1.0


def build_training_schedule_rows(
    train_rows: list[dict[str, Any]],
    *,
    synapse_oversample: int = 8,
    silver_oversample: int = 2,
) -> list[dict[str, Any]]:
    """Repeat Synapse/BTC operational examples inside training split with lower repeats for Silver."""
    n_synapse_gold = sum(
        1 for row in train_rows if row.get("source") != "vimovieabsa" and not is_silver_row(row)
    )
    req_gold = max(1, int(synapse_oversample))
    if n_synapse_gold > 500:
        gold_repeat = max(2, min(req_gold, 2500 // max(1, n_synapse_gold)))
    else:
        gold_repeat = req_gold
    silver_repeat = max(1, int(silver_oversample))

    expanded: list[dict[str, Any]] = []
    for row in train_rows:
        if row.get("source") == "vimovieabsa":
            times = 1
        elif is_silver_row(row):
            times = silver_repeat
        else:
            times = gold_repeat
        expanded.extend([row] * times)
    return expanded


def _compute_prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    p = tp / max(1, tp + fp)
    r = tp / max(1, tp + fn)
    f1 = 2 * tp / max(1, 2 * tp + fp + fn)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}


def score_predictions(records: list[dict[str, Any]], predictions: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate ViMovieABSA 6-aspect ABSA, playback, any-film-praise F1, and Synapse intents."""
    aspect_cm: dict[str, Counter[tuple[str, str]]] = {a: Counter() for a in ASPECTS}
    any_praise_vm = Counter()
    any_praise_syn = Counter()
    intent_cm: dict[str, Counter[str]] = {name: Counter() for name in INTENTS}
    uncertain_cm: Counter[str] = Counter()

    for row, pred in zip(records, predictions):
        targets = encode_record_targets(row)
        pred_aspects = pred["aspects"]
        pred_intents = set(pred["intents"])
        pred_uncertain = bool(pred["uncertain"])

        for a_idx, aspect in enumerate(ASPECTS):
            gold_id = targets["aspect_targets"][a_idx]
            if gold_id < 0:
                continue
            gold_lbl = ASPECT_CLASSES[gold_id]
            pred_lbl = pred_aspects[aspect]["label"]
            aspect_cm[aspect][(gold_lbl, pred_lbl)] += 1

        if isinstance(row.get("aspect_labels"), dict):
            vals = [row["aspect_labels"].get(a) for a in FILM_ASPECTS]
            if not any(v is None for v in vals):
                actual_praise = "positive" in vals
                predicted_praise = any(pred_aspects[a]["label"] == "positive" for a in FILM_ASPECTS)
                any_praise_vm[{
                    (True, True): "tp", (True, False): "fn",
                    (False, True): "fp", (False, False): "tn",
                }[actual_praise, predicted_praise]] += 1
        elif isinstance(row.get("annotation"), dict):
            ann = row["annotation"]
            actual_u = ann.get("status") == "uncertain"
            uncertain_cm[{
                (True, True): "tp", (True, False): "fn",
                (False, True): "fp", (False, False): "tn",
            }[actual_u, pred_uncertain]] += 1

            if ann.get("status") == "labeled":
                actual_film_praise = any(
                    op.get("aspect") in FILM_ASPECTS and op.get("sentiment") == "positive"
                    for op in ann.get("opinions") or []
                )
                predicted_praise = (not pred_uncertain) and any(
                    pred_aspects[a]["label"] == "positive" for a in FILM_ASPECTS
                )
                any_praise_syn[{
                    (True, True): "tp", (True, False): "fn",
                    (False, True): "fp", (False, False): "tn",
                }[actual_film_praise, predicted_praise]] += 1

                gold_intents = set(ann.get("intents") or [])
                for name in INTENTS:
                    intent_cm[name][{
                        (True, True): "tp", (True, False): "fn",
                        (False, True): "fp", (False, False): "tn",
                    }[name in gold_intents, (name in pred_intents) and (not pred_uncertain)]] += 1

    per_aspect_report: dict[str, Any] = {}
    polarity_macro_f1s: list[float] = []
    film_aspect_macro_f1s: list[float] = []
    for aspect in ASPECTS:
        cm = aspect_cm[aspect]
        support = sum(cm.values())
        if support == 0:
            continue
        by_cls: dict[str, Any] = {}
        cls_f1s: list[float] = []
        active_f1s: list[float] = []
        for cls_name in ASPECT_CLASSES:
            tp = cm[(cls_name, cls_name)]
            fp = sum(cnt for (g, p), cnt in cm.items() if p == cls_name and g != cls_name)
            fn = sum(cnt for (g, p), cnt in cm.items() if g == cls_name and p != cls_name)
            metrics = _compute_prf(tp, fp, fn)
            gold_sup = tp + fn
            metrics["support"] = gold_sup
            by_cls[cls_name] = metrics
            cls_f1s.append(metrics["f1"])
            if cls_name in POLARITIES and gold_sup > 0:
                active_f1s.append(metrics["f1"])

        macro_active = round(sum(active_f1s) / max(1, len(active_f1s)), 4)
        macro_all4 = round(sum(cls_f1s) / len(cls_f1s), 4)
        per_aspect_report[aspect] = {
            "support": support,
            "polarity_macro_f1": macro_active,
            "all4_macro_f1": macro_all4,
            "classes": by_cls,
        }
        polarity_macro_f1s.append(macro_active)
        if aspect in FILM_ASPECTS:
            film_aspect_macro_f1s.append(macro_active)

    intent_report = {
        name: _compute_prf(c["tp"], c["fp"], c["fn"])
        for name, c in intent_cm.items()
        if (c["tp"] + c["fp"] + c["fn"] + c["tn"]) > 0
    }
    return {
        "n_records": len(records),
        "film6_mean_polarity_macro_f1": round(sum(film_aspect_macro_f1s) / max(1, len(film_aspect_macro_f1s)), 4),
        "all7_mean_polarity_macro_f1": round(sum(polarity_macro_f1s) / max(1, len(polarity_macro_f1s)), 4),
        "vimovieabsa_any_film_praise": _compute_prf(any_praise_vm["tp"], any_praise_vm["fp"], any_praise_vm["fn"]),
        "synapse_any_film_praise": _compute_prf(any_praise_syn["tp"], any_praise_syn["fp"], any_praise_syn["fn"]),
        "synapse_uncertain": _compute_prf(uncertain_cm["tp"], uncertain_cm["fp"], uncertain_cm["fn"]),
        "intents": intent_report,
        "aspects": per_aspect_report,
    }


def selective_threshold_sweep(
    records: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    thresholds: tuple[float, ...] = (0.0, 0.55, 0.65, 0.75, 0.85, 0.90),
) -> list[dict[str, Any]]:
    """Measure Selective Classification tradeoff on ViMovieABSA any-film-praise across confidence thresholds."""
    results: list[dict[str, Any]] = []
    for tau in thresholds:
        covered_records: list[dict[str, Any]] = []
        covered_preds: list[dict[str, Any]] = []
        eligible = 0
        for row, pred in zip(records, predictions):
            if isinstance(row.get("aspect_labels"), dict) and any(
                row["aspect_labels"].get(a) is None for a in FILM_ASPECTS
            ):
                continue
            eligible += 1
            if float(pred.get("min_film_aspect_confidence", 0.0)) >= tau:
                covered_records.append(row)
                covered_preds.append(pred)
        scored = score_predictions(covered_records, covered_preds) if covered_records else {}
        results.append({
            "threshold": tau,
            "coverage": round(len(covered_records) / max(1, eligible), 4),
            "covered": len(covered_records),
            "eligible": eligible,
            "escalated_to_llm": eligible - len(covered_records),
            "film6_mean_polarity_macro_f1": scored.get("film6_mean_polarity_macro_f1", 0.0),
            "vimovieabsa_any_film_praise_f1": scored.get("vimovieabsa_any_film_praise", {}).get("f1", 0.0),
        })
    return results


def _require_ml():
    try:
        import torch
        import torch.nn as nn
        import torch.nn.functional as F
        from torch.utils.data import DataLoader, Dataset
        from transformers import AutoConfig, AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup
    except ImportError as exc:
        raise RuntimeError(
            "Install PyTorch CUDA + transformers + scikit-learn + sentencepiece before training ViSoBERT."
        ) from exc
    return torch, nn, F, DataLoader, Dataset, AutoConfig, AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup


def masked_irony_loss(logits, labels, weights=None):
    import torch.nn.functional as functional

    mask = logits.new_tensor([type(label) is bool for label in labels])
    targets = logits.new_tensor([label is True for label in labels])
    if weights is not None:
        mask = mask * weights
    losses = functional.binary_cross_entropy_with_logits(logits.float(), targets.float(), reduction="none")
    return (losses * mask).sum() / mask.sum().clamp_min(1e-6)


def load_absa_weights(model, checkpoint, *, initialize_irony=False):
    if not initialize_irony or checkpoint.get("architecture_version", 2) == 3:
        model.load_state_dict(checkpoint["model_state_dict"])
        return
    incompatible = model.load_state_dict(checkpoint["model_state_dict"], strict=False)
    if set(incompatible.missing_keys) != {"irony_head.weight", "irony_head.bias"} or incompatible.unexpected_keys:
        raise ValueError(f"Unexpected V2 weights: {incompatible}")


def _build_model_and_dataset_classes():
    torch, nn, F, DataLoader, Dataset, AutoConfig, AutoModel, AutoTokenizer, get_sched = _require_ml()

    class ABSADataset(Dataset):
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self.rows = rows
            self.texts = [normalize_social_text(r.get("text")) for r in rows]
            self.parents = [normalize_social_text(r.get("parent_text")) for r in rows]
            self.targets = [encode_record_targets(r) for r in rows]
            self.sample_weights = [row_sample_weight(r) for r in rows]

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> dict[str, Any]:
            t = self.targets[idx]
            return {
                "text": self.texts[idx],
                "parent": self.parents[idx],
                "aspect_targets": t["aspect_targets"],
                "intent_targets": t["intent_targets"],
                "intent_mask": t["intent_mask"],
                "uncertain_target": t["uncertain_target"],
                "uncertain_mask": t["uncertain_mask"],
                "sample_weight": self.sample_weights[idx],
                "ironic": self.rows[idx].get("ironic"),
            }

    class ViSoBERTMultiTaskClassifier(nn.Module):
        """ViSoBERT backbone with 7-aspect sentiment heads + multi-label intent & uncertain heads."""

        def __init__(self, backbone: str = DEFAULT_BACKBONE, dropout: float = 0.2, from_config_only: bool = False,
                     irony_head: bool = False) -> None:
            super().__init__()
            if from_config_only:
                config = AutoConfig.from_pretrained(backbone)
                self.encoder = AutoModel.from_config(config)
            else:
                try:
                    self.encoder = AutoModel.from_pretrained(backbone, add_pooling_layer=False)
                except TypeError:
                    self.encoder = AutoModel.from_pretrained(backbone)
            hidden = int(self.encoder.config.hidden_size)
            pooled_dim = hidden * 2
            self.norm = nn.LayerNorm(pooled_dim)
            self.dropout = nn.Dropout(dropout)
            self.aspect_heads = nn.ModuleList([
                nn.Sequential(
                    nn.Linear(pooled_dim, hidden // 2),
                    nn.GELU(),
                    nn.Dropout(dropout),
                    nn.Linear(hidden // 2, len(ASPECT_CLASSES)),
                )
                for _ in ASPECTS
            ])
            self.intent_head = nn.Sequential(
                nn.Linear(pooled_dim, hidden // 2),
                nn.GELU(),
                nn.Dropout(dropout),
                nn.Linear(hidden // 2, len(INTENTS)),
            )
            self.uncertain_head = nn.Linear(pooled_dim, 1)
            self.irony_head = nn.Linear(pooled_dim, 1) if irony_head else None

        def encode_pooled(self, input_ids, attention_mask):
            out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            seq = out.last_hidden_state
            cls_vec = seq[:, 0, :]
            mask_exp = attention_mask.unsqueeze(-1).type_as(seq)
            mean_vec = (seq * mask_exp).sum(dim=1) / mask_exp.sum(dim=1).clamp(min=1e-6)
            pooled = torch.cat([cls_vec, mean_vec], dim=-1)
            return self.dropout(self.norm(pooled))

        def forward(self, input_ids, attention_mask, *, include_irony=False):
            feat = self.encode_pooled(input_ids, attention_mask)
            aspect_logits = torch.stack([head(feat) for head in self.aspect_heads], dim=1)
            intent_logits = self.intent_head(feat)
            uncertain_logits = self.uncertain_head(feat).squeeze(-1)
            if include_irony:
                if self.irony_head is None:
                    raise ValueError("Checkpoint has no irony head")
                return aspect_logits, intent_logits, uncertain_logits, self.irony_head(feat).squeeze(-1)
            return aspect_logits, intent_logits, uncertain_logits

    return torch, nn, F, DataLoader, AutoTokenizer, get_sched, ABSADataset, ViSoBERTMultiTaskClassifier


def make_collate_fn(tokenizer, max_length: int, torch_mod):
    def _collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
        texts = [item["text"] for item in batch]
        parents = [item["parent"] if item["parent"] else None for item in batch]
        if any(p is not None for p in parents):
            pair_b = [p or "" for p in parents]
            enc = tokenizer(texts, pair_b, padding=True, truncation=True, max_length=max_length, return_tensors="pt")
        else:
            enc = tokenizer(texts, padding=True, truncation=True, max_length=max_length, return_tensors="pt")
        return {
            "input_ids": enc["input_ids"],
            "attention_mask": enc["attention_mask"],
            "aspect_targets": torch_mod.tensor([b["aspect_targets"] for b in batch], dtype=torch_mod.long),
            "intent_targets": torch_mod.tensor([b["intent_targets"] for b in batch], dtype=torch_mod.float32),
            "intent_mask": torch_mod.tensor([b["intent_mask"] for b in batch], dtype=torch_mod.float32),
            "uncertain_target": torch_mod.tensor([b["uncertain_target"] for b in batch], dtype=torch_mod.float32),
            "uncertain_mask": torch_mod.tensor([b["uncertain_mask"] for b in batch], dtype=torch_mod.float32),
            "sample_weight": torch_mod.tensor([b.get("sample_weight", 1.0) for b in batch], dtype=torch_mod.float32),
            "ironic": [b.get("ironic") for b in batch],
        }

    return _collate


def _prediction_from_probs(
    row: dict[str, Any],
    aspect_probs: list[list[float]],
    intent_probs: list[float],
    uncertain_prob: float,
    *,
    intent_threshold: float = 0.5,
    uncertain_threshold: float = 0.5,
) -> dict[str, Any]:
    aspects_out: dict[str, Any] = {}
    film_confs: list[float] = []
    for a_idx, aspect in enumerate(ASPECTS):
        probs = aspect_probs[a_idx]
        best_id = max(range(len(ASPECT_CLASSES)), key=lambda idx: probs[idx])
        conf = float(probs[best_id])
        if aspect in FILM_ASPECTS:
            film_confs.append(conf)
        aspects_out[aspect] = {
            "label": ASPECT_CLASSES[best_id],
            "confidence": round(conf, 4),
            "probs": {cls_name: round(float(probs[c_i]), 4) for c_i, cls_name in enumerate(ASPECT_CLASSES)},
        }

    intents_out = [
        name for i_idx, name in enumerate(INTENTS) if float(intent_probs[i_idx]) >= intent_threshold
    ]
    if not intents_out and not (uncertain_prob >= uncertain_threshold):
        if any(aspects_out[a]["label"] != "none" for a in ASPECTS):
            intents_out = ["opinion"]
        else:
            best_i = max(range(len(INTENTS)), key=lambda idx: intent_probs[idx])
            intents_out = [INTENTS[best_i]]

    return {
        "id": row["id"],
        "source": row["source"],
        "aspects": aspects_out,
        "intents": intents_out,
        "intent_probs": {name: round(float(intent_probs[i]), 4) for i, name in enumerate(INTENTS)},
        "uncertain": bool(uncertain_prob >= uncertain_threshold),
        "uncertain_prob": round(float(uncertain_prob), 4),
        "min_film_aspect_confidence": round(min(film_confs), 4) if film_confs else 0.0,
    }


def _predictions_from_raw_logits(
    records: list[dict[str, Any]],
    raw_aspect_logits,
    raw_intent_logits,
    raw_uncertain_logits,
    *,
    logit_bias: list[list[float]] | None = None,
    temperature: float = 1.0,
) -> list[dict[str, Any]]:
    """Convert raw model logits to structured predictions with optional calibration parameters."""
    torch, _, F, _, _, _, _, _ = _build_model_and_dataset_classes()
    logits = raw_aspect_logits.float()
    if logit_bias is not None:
        bias_t = torch.tensor(logit_bias, dtype=logits.dtype, device=logits.device).unsqueeze(0)
        logits = logits + bias_t
    temp = max(0.25, float(temperature))
    if temp != 1.0:
        logits = logits / temp

    a_probs = F.softmax(logits, dim=-1).cpu().tolist()
    i_probs = torch.sigmoid(raw_intent_logits.float()).cpu().tolist()
    u_probs = torch.sigmoid(raw_uncertain_logits.float()).cpu().tolist()
    return [
        _prediction_from_probs(row, a_p, i_p, float(u_p))
        for row, a_p, i_p, u_p in zip(records, a_probs, i_probs, u_probs)
    ]


def collect_raw_logits(
    model,
    tokenizer,
    records: list[dict[str, Any]],
    *,
    batch_size: int = 32,
    max_length: int = 256,
    device: str | None = None,
    include_irony: bool = False,
):
    """Run batched forward pass once and return raw CPU float tensors plus latency ms/comment."""
    torch, _, _, DataLoader, _, _, ABSADataset, _ = _build_model_and_dataset_classes()
    dev = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
    model.eval()
    loader = DataLoader(
        ABSADataset(records),
        batch_size=batch_size,
        shuffle=False,
        collate_fn=make_collate_fn(tokenizer, max_length, torch),
    )

    aspect_chunks = []
    intent_chunks = []
    uncertain_chunks = []
    irony_chunks = []
    started = time.perf_counter()
    with torch.no_grad():
        for batch in loader:
            input_ids = batch["input_ids"].to(dev)
            attention_mask = batch["attention_mask"].to(dev)
            with torch.amp.autocast("cuda", enabled=(dev.type == "cuda")):
                outputs = model(input_ids, attention_mask, include_irony=True) if include_irony else model(input_ids, attention_mask)
                a_logits, i_logits, u_logits = outputs[:3]
            if include_irony:
                irony_chunks.append(outputs[3].float().cpu())
            aspect_chunks.append(a_logits.float().cpu())
            intent_chunks.append(i_logits.float().cpu())
            uncertain_chunks.append(u_logits.float().cpu())
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    ms_per_row = round(elapsed_ms / max(1, len(records)), 3)
    if not aspect_chunks:
        result = (
            torch.zeros((0, len(ASPECTS), len(ASPECT_CLASSES)), dtype=torch.float32),
            torch.zeros((0, len(INTENTS)), dtype=torch.float32),
            torch.zeros((0,), dtype=torch.float32),
            ms_per_row,
        )
        return (*result, torch.zeros((0,))) if include_irony else result
    result = (
        torch.cat(aspect_chunks, dim=0),
        torch.cat(intent_chunks, dim=0),
        torch.cat(uncertain_chunks, dim=0),
        ms_per_row,
    )
    return (*result, torch.cat(irony_chunks)) if include_irony else result


def focal_cross_entropy(
    logits,
    targets,
    *,
    weight=None,
    gamma: float = 0.0,
    label_smoothing: float = 0.0,
    sample_weights=None,
):
    """Compute multiclass focal cross-entropy over valid non-masked targets with optional per-sample weights."""
    _, _, F, _, _, _, _, _ = _build_model_and_dataset_classes()
    valid = targets >= 0
    if not valid.any():
        return logits.sum() * 0.0
    v_logits = logits[valid]
    v_targets = targets[valid]
    if gamma <= 0.0 and label_smoothing <= 0.0 and sample_weights is None:
        return F.cross_entropy(v_logits, v_targets, weight=weight)
    ce_loss = F.cross_entropy(
        v_logits,
        v_targets,
        weight=weight,
        label_smoothing=float(label_smoothing),
        reduction="none",
    )
    if gamma > 0.0:
        probs = F.softmax(v_logits.float(), dim=-1)
        p_t = probs.gather(1, v_targets.unsqueeze(1)).squeeze(1).clamp(1e-6, 1.0)
        modulator = ((1.0 - p_t) ** float(gamma)).to(ce_loss.dtype)
        loss_vec = modulator * ce_loss
    else:
        loss_vec = ce_loss
    if sample_weights is not None:
        sw = sample_weights[valid].to(loss_vec.dtype)
        return (loss_vec * sw).sum() / sw.sum().clamp(min=1e-6)
    return loss_vec.mean()


def resolve_device_and_batching(
    torch_mod,
    requested_batch_size: int,
    *,
    micro_batch_size: int | None = None,
    vram_guard: bool = True,
) -> tuple[Any, int, int, str]:
    """Select training device and micro-batch/grad-accum schedule while reserving VRAM for live worker."""
    req_bs = max(1, int(requested_batch_size))
    if not torch_mod.cuda.is_available():
        eff_micro = min(req_bs, max(1, int(micro_batch_size))) if micro_batch_size else req_bs
        grad_accum = max(1, math.ceil(req_bs / eff_micro))
        return torch_mod.device("cpu"), eff_micro, grad_accum, "cpu_no_cuda"

    if vram_guard:
        try:
            free_bytes, _ = torch_mod.cuda.mem_get_info()
            free_gb = free_bytes / float(1024 ** 3)
        except Exception:
            free_gb = 8.0
        if free_gb < 1.2:
            eff_micro = min(req_bs, max(1, int(micro_batch_size or 8)))
            grad_accum = max(1, math.ceil(req_bs / eff_micro))
            return torch_mod.device("cpu"), eff_micro, grad_accum, f"cpu_vram_guard({free_gb:.2f}GB_free)"
        if free_gb < 2.2:
            eff_micro = min(req_bs, max(1, int(micro_batch_size or 8)))
            grad_accum = max(1, math.ceil(req_bs / eff_micro))
            return torch_mod.device("cuda"), eff_micro, grad_accum, f"cuda_microbatch_guard({free_gb:.2f}GB_free)"

    eff_micro = min(req_bs, max(1, int(micro_batch_size))) if micro_batch_size else req_bs
    grad_accum = max(1, math.ceil(req_bs / eff_micro))
    return torch_mod.device("cuda"), eff_micro, grad_accum, "cuda_normal"


def tune_aspect_logit_bias(
    val_records: list[dict[str, Any]],
    raw_aspect_logits,
    *,
    classes_to_tune: tuple[int, ...] = (3,),
    min_class_support: int = 5,
    min_gain: float = 0.012,
    grid: tuple[float, ...] = (-0.3, -0.15, 0.0, 0.15, 0.3, 0.5, 0.75, 1.0),
) -> list[list[float]]:
    """Tune per-aspect post-hoc logit biases (default neutral-only) strictly on validation logits."""
    bias = [[0.0] * len(ASPECT_CLASSES) for _ in ASPECTS]
    targets_all = [encode_record_targets(r)["aspect_targets"] for r in val_records]
    logits_list = raw_aspect_logits.float().cpu().tolist()

    def _aspect_score(a_idx: int, cls_bias: list[float]) -> tuple[float, float, float]:
        cm: Counter[tuple[int, int]] = Counter()
        gold_counts: Counter[int] = Counter()
        for row_idx, t_vec in enumerate(targets_all):
            g = t_vec[a_idx]
            if g < 0:
                continue
            gold_counts[g] += 1
            row_logits = logits_list[row_idx][a_idx]
            pred_c = max(range(len(ASPECT_CLASSES)), key=lambda c: row_logits[c] + cls_bias[c])
            cm[(g, pred_c)] += 1
        all4 = []
        active = []
        for c in range(len(ASPECT_CLASSES)):
            tp = cm[(c, c)]
            fp = sum(v for (g, p), v in cm.items() if p == c and g != c)
            fn = sum(v for (g, p), v in cm.items() if g == c and p != c)
            f1 = 2 * tp / max(1, 2 * tp + fp + fn)
            all4.append(f1)
            if c > 0 and gold_counts[c] > 0:
                active.append(f1)
        pol_macro = sum(active) / max(1, len(active))
        all4_macro = sum(all4) / len(all4)
        return (0.75 * pol_macro + 0.25 * all4_macro, pol_macro, all4_macro)

    for a_idx in range(len(ASPECTS)):
        gold_counts = Counter(t[a_idx] for t in targets_all if t[a_idx] >= 0)
        if sum(gold_counts.values()) == 0:
            continue
        cur_bias = list(bias[a_idx])
        base_obj, base_pol, base_all4 = _aspect_score(a_idx, cur_bias)
        best_obj = base_obj
        for _pass in range(2):
            for c_idx in classes_to_tune:
                if c_idx <= 0 or c_idx >= len(ASPECT_CLASSES) or gold_counts[c_idx] < min_class_support:
                    continue
                saved = cur_bias[c_idx]
                best_val = saved
                for cand in grid:
                    trial = list(cur_bias)
                    trial[c_idx] = float(cand)
                    obj, _, cand_all4 = _aspect_score(a_idx, trial)
                    if cand_all4 >= base_all4 - 0.015 and obj > best_obj + 1e-6:
                        best_obj = obj
                        best_val = float(cand)
                cur_bias[c_idx] = best_val
        _, tuned_pol, tuned_all4 = _aspect_score(a_idx, cur_bias)
        if tuned_pol >= base_pol + min_gain and tuned_all4 >= base_all4 - 0.015:
            bias[a_idx] = [round(x, 4) for x in cur_bias]
    return bias


def tune_aspect_temperature(
    val_records: list[dict[str, Any]],
    raw_aspect_logits,
    *,
    logit_bias: list[list[float]] | None = None,
    candidates: tuple[float, ...] = (0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.4, 1.6),
) -> float:
    """Select scalar softmax temperature minimizing NLL on valid validation aspect cells."""
    torch, _, F, _, _, _, _, _ = _build_model_and_dataset_classes()
    logits = raw_aspect_logits.float()
    if logit_bias is not None:
        bias_t = torch.tensor(logit_bias, dtype=logits.dtype, device=logits.device).unsqueeze(0)
        logits = logits + bias_t
    tgt = torch.tensor([encode_record_targets(r)["aspect_targets"] for r in val_records], dtype=torch.long)
    valid = tgt >= 0
    if not valid.any():
        return 1.0
    v_logits = logits[valid]
    v_targets = tgt[valid]
    best_t = 1.0
    best_nll = float("inf")
    for temp in candidates:
        nll = float(F.cross_entropy(v_logits / temp, v_targets).item())
        if nll < best_nll:
            best_nll = nll
            best_t = float(temp)
    return round(best_t, 4)


def predict_records(
    model,
    tokenizer,
    records: list[dict[str, Any]],
    *,
    batch_size: int = 32,
    max_length: int = 256,
    device: str | None = None,
    logit_bias: list[list[float]] | None = None,
    temperature: float = 1.0,
) -> tuple[list[dict[str, Any]], float]:
    """Run batched inference and return structured predictions with per-class probabilities & latency."""
    raw_a, raw_i, raw_u, ms_per_row = collect_raw_logits(
        model, tokenizer, records, batch_size=batch_size, max_length=max_length, device=device
    )
    preds = _predictions_from_raw_logits(
        records, raw_a, raw_i, raw_u, logit_bias=logit_bias, temperature=temperature
    )
    return preds, ms_per_row


def evaluate_contrast_file(
    model,
    tokenizer,
    contrast_path: Path,
    *,
    device: str | None = None,
    logit_bias: list[list[float]] | None = None,
    temperature: float = 1.0,
) -> dict[str, Any]:
    """Evaluate ViSoBERT predictions on the 30-group Contrast Sets benchmark."""
    raw_rows = read_rows(contrast_path)
    records = [
        {"id": f"contrast:{idx}", "source": "contrast", "text": r["text"], "parent_text": ""}
        for idx, r in enumerate(raw_rows)
    ]
    preds, ms_per_row = predict_records(
        model, tokenizer, records, device=device, logit_bias=logit_bias, temperature=temperature
    )
    group_ok: Counter[str] = Counter()
    group_sizes: Counter[str] = Counter()
    failures: list[dict[str, Any]] = []
    for raw, pred in zip(raw_rows, preds):
        grp = raw["group"]
        group_sizes[grp] += 1
        pred_praise = any(pred["aspects"][a]["label"] == "positive" for a in FILM_ASPECTS)
        pred_q = bool(set(pred["intents"]) & {"question", "schedule_question"})
        exp_praise = bool(int(raw["film_praise"]))
        exp_q = bool(int(raw["question"]))
        if pred_praise == exp_praise and pred_q == exp_q:
            group_ok[grp] += 1
        else:
            failures.append({
                "group": grp,
                "text": raw["text"],
                "expected": {"film_praise": exp_praise, "question": exp_q},
                "predicted": {
                    "film_praise": pred_praise,
                    "question": pred_q,
                    "intents": pred["intents"],
                    "aspects": {a: pred["aspects"][a]["label"] for a in ASPECTS if pred["aspects"][a]["label"] != "none"},
                },
            })
    return {
        "cases": len(raw_rows),
        "cases_correct": sum(group_ok.values()),
        "groups": len(group_sizes),
        "groups_correct": sum(1 for g, sz in group_sizes.items() if group_ok[g] == sz),
        "ms_per_comment": ms_per_row,
        "sample_failures": failures[:30],
    }


def count_high_confidence_praise_errors(
    records: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    thresholds: tuple[float, ...] = (0.75, 0.90),
) -> dict[str, dict[str, Any]]:
    """Measure how often high-confidence ViMovieABSA any-praise predictions err (diagnosing calibration)."""
    out: dict[str, dict[str, Any]] = {}
    for tau in thresholds:
        covered = 0
        errors = 0
        for row, pred in zip(records, predictions):
            if not isinstance(row.get("aspect_labels"), dict):
                continue
            vals = [row["aspect_labels"].get(a) for a in FILM_ASPECTS]
            if any(v is None for v in vals):
                continue
            if float(pred.get("min_film_aspect_confidence", 0.0)) < tau:
                continue
            covered += 1
            actual_praise = "positive" in vals
            pred_praise = any(pred["aspects"][a]["label"] == "positive" for a in FILM_ASPECTS)
            if actual_praise != pred_praise:
                errors += 1
        out[str(tau)] = {
            "covered": covered,
            "errors": errors,
            "error_rate": round(errors / max(1, covered), 4),
        }
    return out


def train_and_evaluate(
    *,
    splits_dir: Path,
    contrast_path: Path,
    output_dir: Path,
    backbone: str = DEFAULT_BACKBONE,
    epochs: int = 4,
    batch_size: int = 32,
    lr: float = 3e-5,
    max_length: int = 256,
    synapse_oversample: int = 8,
    silver_oversample: int = 2,
    focal_gamma: float = 1.5,
    label_smoothing: float = 0.05,
    playback_head_weight: float = 1.75,
    enable_logit_adjustment: bool = True,
    init_checkpoint: Path | None = None,
    micro_batch_size: int | None = None,
    gpu_yield_ms: int = 0,
    vram_guard: bool = True,
    cpu_threads: int | None = None,
    from_config_only: bool = False,
    seed: int = 42,
    irony_loss_weight: float = 0.0,
) -> dict[str, Any]:
    """Fine-tune multi-task ViSoBERT with Gold/Silver sample weights, VRAM guard & Gold-only validation selection."""
    torch, nn, F, DataLoader, AutoTokenizer, get_sched, ABSADataset, ViSoBERTMultiTaskClassifier = (
        _build_model_and_dataset_classes()
    )
    if cpu_threads is not None and int(cpu_threads) > 0:
        torch.set_num_threads(int(cpu_threads))
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    dev, eff_micro_bs, grad_accum, device_policy = resolve_device_and_batching(
        torch,
        batch_size,
        micro_batch_size=micro_batch_size,
        vram_guard=vram_guard,
    )
    train_raw = read_rows(splits_dir / "train.jsonl")
    if not math.isfinite(irony_loss_weight) or irony_loss_weight < 0:
        raise ValueError("Irony loss weight must be finite and nonnegative")
    irony_enabled = irony_loss_weight > 0
    if irony_enabled and not any(type(r.get("ironic")) is bool for r in train_raw):
        raise ValueError("Irony training requires boolean training labels")
    val_raw = read_rows(splits_dir / "validation.jsonl")
    val_eval_rows = [r for r in val_raw if is_reference_label(r)]
    if not val_eval_rows:
        raise ValueError("Validation requires upstream or human-reviewed labels")
    test_raw = read_rows(splits_dir / "test.jsonl")

    aspect_weights_list = compute_aspect_class_weights(train_raw)
    aspect_weight_tensors = [
        torch.tensor(w, dtype=torch.float32, device=dev) for w in aspect_weights_list
    ]
    train_rows = build_training_schedule_rows(
        train_raw,
        synapse_oversample=synapse_oversample,
        silver_oversample=silver_oversample,
    )

    tokenizer = AutoTokenizer.from_pretrained(backbone)
    model = ViSoBERTMultiTaskClassifier(backbone=backbone, from_config_only=from_config_only,
                                        irony_head=irony_enabled).to(dev)
    if init_checkpoint is not None:
        init_ckpt = torch.load(Path(init_checkpoint), map_location=dev, weights_only=True)
        load_absa_weights(model, init_ckpt, initialize_irony=irony_enabled)
    collate_fn = make_collate_fn(tokenizer, max_length, torch)
    train_loader = DataLoader(ABSADataset(train_rows), batch_size=eff_micro_bs, shuffle=True, collate_fn=collate_fn)

    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    steps_per_epoch = max(1, math.ceil(len(train_loader) / grad_accum))
    total_steps = max(1, steps_per_epoch * epochs)
    scheduler = get_sched(optimizer, num_warmup_steps=max(1, int(total_steps * 0.1)), num_training_steps=total_steps)
    scaler = torch.amp.GradScaler("cuda", enabled=(dev.type == "cuda"))

    output_dir.mkdir(parents=True, exist_ok=True)
    best_score = -1.0
    best_epoch = 0
    history: list[dict[str, Any]] = []
    ckpt_path = output_dir / "best_model.pt"

    for epoch in range(1, epochs + 1):
        t0 = time.perf_counter()
        model.train()
        running_loss = 0.0
        optimizer.zero_grad(set_to_none=True)
        for step_idx, batch in enumerate(train_loader, 1):
            input_ids = batch["input_ids"].to(dev)
            attention_mask = batch["attention_mask"].to(dev)
            aspect_targets = batch["aspect_targets"].to(dev)
            intent_targets = batch["intent_targets"].to(dev)
            intent_mask = batch["intent_mask"].to(dev)
            uncertain_target = batch["uncertain_target"].to(dev)
            uncertain_mask = batch["uncertain_mask"].to(dev)
            sample_w = batch["sample_weight"].to(dev)

            with torch.amp.autocast("cuda", enabled=(dev.type == "cuda")):
                outputs = model(input_ids, attention_mask, include_irony=irony_enabled)
                aspect_logits, intent_logits, uncertain_logits = outputs[:3]
                aspect_loss = torch.tensor(0.0, device=dev)
                active_heads = 0
                for a_idx in range(len(ASPECTS)):
                    tgt = aspect_targets[:, a_idx]
                    valid = tgt >= 0
                    if valid.any():
                        w = aspect_weight_tensors[a_idx].to(aspect_logits.dtype)
                        head_weight = float(playback_head_weight) if ASPECTS[a_idx] == "playback" else 1.0
                        aspect_loss = aspect_loss + head_weight * focal_cross_entropy(
                            aspect_logits[:, a_idx, :],
                            tgt,
                            weight=w,
                            gamma=focal_gamma,
                            label_smoothing=label_smoothing,
                            sample_weights=sample_w,
                        )
                        active_heads += 1
                if active_heads > 0:
                    aspect_loss = aspect_loss / active_heads

                intent_loss = torch.tensor(0.0, device=dev)
                intent_w = intent_mask * sample_w
                if intent_w.sum() > 0:
                    per_item = F.binary_cross_entropy_with_logits(intent_logits, intent_targets, reduction="none").mean(dim=-1)
                    intent_loss = (per_item * intent_w).sum() / intent_w.sum().clamp(min=1e-6)

                uncertain_loss = torch.tensor(0.0, device=dev)
                unc_w = uncertain_mask * sample_w
                if unc_w.sum() > 0:
                    per_u = F.binary_cross_entropy_with_logits(uncertain_logits, uncertain_target, reduction="none")
                    uncertain_loss = (per_u * unc_w).sum() / unc_w.sum().clamp(min=1e-6)

                raw_loss = aspect_loss + 0.85 * intent_loss + 0.35 * uncertain_loss
                if irony_enabled:
                    raw_loss = raw_loss + irony_loss_weight * masked_irony_loss(outputs[3], batch["ironic"], sample_w)
                loss = raw_loss / float(grad_accum)

            scaler.scale(loss).backward()
            running_loss += float(raw_loss.item())
            if step_idx % grad_accum == 0 or step_idx == len(train_loader):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
                scheduler.step()
            if dev.type == "cuda" and gpu_yield_ms > 0:
                time.sleep(float(gpu_yield_ms) / 1000.0)

        val_preds, val_ms = predict_records(
            model, tokenizer, val_eval_rows, batch_size=eff_micro_bs, max_length=max_length, device=str(dev)
        )
        val_metrics = score_predictions(val_eval_rows, val_preds)
        # Model selection strictly on Gold/Upstream validation split (Silver excluded to avoid Teacher bias)
        playback_f1 = val_metrics["aspects"].get("playback", {}).get("polarity_macro_f1", 0.0)
        q_f1 = val_metrics["intents"].get("question", {}).get("f1", 0.0)
        sq_f1 = val_metrics["intents"].get("schedule_question", {}).get("f1", 0.0)
        intent_mean_f1 = 0.5 * (q_f1 + sq_f1)
        val_selector = round(
            0.68 * val_metrics["film6_mean_polarity_macro_f1"]
            + 0.22 * val_metrics["vimovieabsa_any_film_praise"]["f1"]
            + 0.06 * playback_f1
            + 0.04 * intent_mean_f1,
            4,
        )
        epoch_stat = {
            "epoch": epoch,
            "train_loss": round(running_loss / max(1, len(train_loader)), 4),
            "epoch_seconds": round(time.perf_counter() - t0, 1),
            "val_ms_per_comment": val_ms,
            "val_film6_macro_f1": val_metrics["film6_mean_polarity_macro_f1"],
            "val_all7_macro_f1": val_metrics["all7_mean_polarity_macro_f1"],
            "val_any_praise_f1": val_metrics["vimovieabsa_any_film_praise"]["f1"],
            "val_playback_f1": playback_f1,
            "val_intent_q_sq_mean_f1": round(intent_mean_f1, 4),
            "val_selector_score": val_selector,
        }
        history.append(epoch_stat)
        print(f"Epoch {epoch}/{epochs}: {json.dumps(epoch_stat, ensure_ascii=False)}", flush=True)

        if val_selector > best_score:
            best_score = val_selector
            best_epoch = epoch
            torch.save(
                {
                    "model_state_dict": model.state_dict(),
                    "backbone": backbone,
                    "from_config_only": from_config_only,
                    "architecture_version": 3 if irony_enabled else 2,
                    "irony_loss_weight": irony_loss_weight,
                    **({"model_version_prefix": "visobert-absa-v3"} if irony_enabled else {}),
                    "epoch": epoch,
                },
                ckpt_path,
            )
            tokenizer.save_pretrained(output_dir / "tokenizer")

    # Reload best validation checkpoint for final frozen validation, post-hoc calibration, held-out test & contrasts
    ckpt = torch.load(ckpt_path, map_location=dev, weights_only=True)
    model.load_state_dict(ckpt["model_state_dict"])

    raw_val_a, raw_val_i, raw_val_u, val_ms = collect_raw_logits(
        model, tokenizer, val_eval_rows, batch_size=eff_micro_bs, max_length=max_length, device=str(dev)
    )
    raw_test_a, raw_test_i, raw_test_u, test_ms = collect_raw_logits(
        model, tokenizer, test_raw, batch_size=eff_micro_bs, max_length=max_length, device=str(dev)
    )

    val_preds_raw = _predictions_from_raw_logits(val_eval_rows, raw_val_a, raw_val_i, raw_val_u)
    test_preds_raw = _predictions_from_raw_logits(test_raw, raw_test_a, raw_test_i, raw_test_u)
    val_metrics_raw = score_predictions(val_eval_rows, val_preds_raw)
    test_metrics_raw = score_predictions(test_raw, test_preds_raw)
    contrast_metrics_raw = evaluate_contrast_file(model, tokenizer, contrast_path, device=str(dev))

    if enable_logit_adjustment:
        logit_bias = tune_aspect_logit_bias(val_eval_rows, raw_val_a, classes_to_tune=(3,), min_class_support=8, min_gain=0.012)
        temperature = tune_aspect_temperature(val_eval_rows, raw_val_a, logit_bias=logit_bias)
    else:
        logit_bias = [[0.0] * len(ASPECT_CLASSES) for _ in ASPECTS]
        temperature = 1.0

    val_preds = _predictions_from_raw_logits(
        val_eval_rows, raw_val_a, raw_val_i, raw_val_u, logit_bias=logit_bias, temperature=temperature
    )
    test_preds = _predictions_from_raw_logits(
        test_raw, raw_test_a, raw_test_i, raw_test_u, logit_bias=logit_bias, temperature=temperature
    )

    val_metrics = score_predictions(val_eval_rows, val_preds)
    test_metrics = score_predictions(test_raw, test_preds)
    val_selective = selective_threshold_sweep(val_eval_rows, val_preds)
    test_high_conf_errors = count_high_confidence_praise_errors(test_raw, test_preds)
    test_raw_high_conf_errors = count_high_confidence_praise_errors(test_raw, test_preds_raw)
    contrast_metrics = evaluate_contrast_file(
        model, tokenizer, contrast_path, device=str(dev), logit_bias=logit_bias, temperature=temperature
    )

    # Persist calibration metadata cleanly alongside best checkpoint & predictions
    torch.save(
        {
            "model_state_dict": ckpt["model_state_dict"],
            "backbone": backbone,
            "from_config_only": from_config_only,
            "architecture_version": 3 if irony_enabled else 2,
            "irony_loss_weight": irony_loss_weight,
            **({"model_version_prefix": "visobert-absa-v3"} if irony_enabled else {}),
            "epoch": best_epoch,
            "logit_bias": logit_bias,
            "temperature": temperature,
        },
        ckpt_path,
    )
    write_rows(output_dir / "val_predictions.jsonl", val_preds)
    write_rows(output_dir / "test_predictions.jsonl", test_preds)

    summary = {
        "backbone": backbone,
        "device": str(dev) + (f" ({torch.cuda.get_device_name(0)})" if dev.type == "cuda" else ""),
        "device_policy": device_policy,
        "seed": seed,
        "config": {
            "epochs": epochs,
            "batch_size": batch_size,
            "micro_batch_size": eff_micro_bs,
            "grad_accum_steps": grad_accum,
            "gpu_yield_ms": gpu_yield_ms,
            "lr": lr,
            "max_length": max_length,
            "synapse_oversample": synapse_oversample,
            "silver_oversample": silver_oversample,
            "init_checkpoint": str(init_checkpoint) if init_checkpoint else None,
            "val_total_rows": len(val_raw),
            "val_gold_eval_rows": len(val_eval_rows),
            "focal_gamma": focal_gamma,
            "label_smoothing": label_smoothing,
            "playback_head_weight": playback_head_weight,
            "enable_logit_adjustment": enable_logit_adjustment,
            "aspect_class_weights": {a: w for a, w in zip(ASPECTS, aspect_weights_list)},
        },
        "calibration": {
            "logit_bias": {a: b for a, b in zip(ASPECTS, logit_bias)},
            "temperature": temperature,
        },
        "best_epoch": best_epoch,
        "history": history,
        "latency_ms_per_comment": {"validation": val_ms, "test": test_ms},
        "validation_raw": val_metrics_raw,
        "validation": val_metrics,
        "test_raw": test_metrics_raw,
        "test": test_metrics,
        "test_high_confidence_praise_errors_raw": test_raw_high_conf_errors,
        "test_high_confidence_praise_errors": test_high_conf_errors,
        "validation_selective_sweep": val_selective,
        "contrast_sets_raw": contrast_metrics_raw,
        "contrast_sets": contrast_metrics,
    }
    (output_dir / "eval_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--splits-dir", type=Path, default=Path("tmp/sentiment-pilot/splits"))
    parser.add_argument("--contrasts", type=Path, default=Path("data/eval/sentiment_contrasts.csv"))
    parser.add_argument("--out-dir", type=Path, default=Path("tmp/sentiment-models/visobert-absa-v1"))
    parser.add_argument("--backbone", default=DEFAULT_BACKBONE)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=3e-5)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--synapse-oversample", type=int, default=8)
    parser.add_argument("--silver-oversample", type=int, default=2)
    parser.add_argument("--init-checkpoint", type=Path, default=None)
    parser.add_argument("--micro-batch-size", type=int, default=None)
    parser.add_argument("--gpu-yield-ms", type=int, default=0)
    parser.add_argument("--no-vram-guard", action="store_true")
    parser.add_argument("--cpu-threads", type=int, default=None)
    parser.add_argument("--focal-gamma", type=float, default=1.5)
    parser.add_argument("--label-smoothing", type=float, default=0.05)
    parser.add_argument("--playback-head-weight", type=float, default=1.75)
    parser.add_argument("--no-logit-adjustment", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--irony-loss-weight", type=float, default=0.0)
    args = parser.parse_args()

    summary = train_and_evaluate(
        splits_dir=args.splits_dir,
        contrast_path=args.contrasts,
        output_dir=args.out_dir,
        backbone=args.backbone,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        max_length=args.max_length,
        synapse_oversample=args.synapse_oversample,
        silver_oversample=args.silver_oversample,
        init_checkpoint=args.init_checkpoint,
        micro_batch_size=args.micro_batch_size,
        gpu_yield_ms=args.gpu_yield_ms,
        vram_guard=not args.no_vram_guard,
        cpu_threads=args.cpu_threads,
        focal_gamma=args.focal_gamma,
        label_smoothing=args.label_smoothing,
        playback_head_weight=args.playback_head_weight,
        enable_logit_adjustment=not args.no_logit_adjustment,
        seed=args.seed,
        irony_loss_weight=args.irony_loss_weight,
    )
    print(json.dumps({
        "best_epoch": summary["best_epoch"],
        "device": summary["device"],
        "calibration": summary["calibration"],
        "latency_ms_per_comment": summary["latency_ms_per_comment"],
        "validation": summary["validation"],
        "test": summary["test"],
        "test_high_confidence_praise_errors": summary["test_high_confidence_praise_errors"],
        "validation_selective_sweep": summary["validation_selective_sweep"],
        "contrast_sets": summary["contrast_sets"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
