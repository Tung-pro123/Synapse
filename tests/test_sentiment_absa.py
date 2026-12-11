import importlib.util
from pathlib import Path
import unittest

from services.streaming.sentiment_absa import (
    ASPECTS,
    _build_model_and_dataset_classes,
    build_training_schedule_rows,
    compute_aspect_class_weights,
    encode_record_targets,
    normalize_social_text,
    predict_records,
    score_predictions,
    selective_threshold_sweep,
)


class SentimentAbsaUnitTests(unittest.TestCase):
    def test_normalize_social_text_preserves_times_and_converts_emojis_and_segments(self) -> None:
        raw = "phim hay : face_with_tears_of_joy : quảng_bá đỉnh thật : pleading_face : lúc 19:30: chiếu"
        cleaned = normalize_social_text(raw)
        self.assertIn("😂", cleaned)
        self.assertIn("🥺", cleaned)
        self.assertIn("quảng bá", cleaned)
        self.assertNotIn("quảng_bá", cleaned)
        self.assertIn("19:30:", cleaned)

    def test_encode_record_targets_masks_missing_playback_and_invalid_cells(self) -> None:
        vm_row = {
            "id": "vm1",
            "source": "vimovieabsa",
            "aspect_labels": {
                "overall": None,
                "plot": "positive",
                "acting": "none",
                "director": "none",
                "music": "negative",
                "visual": "none",
            },
        }
        t_vm = encode_record_targets(vm_row)
        self.assertEqual(t_vm["aspect_targets"], [-100, 1, 0, 0, 2, 0, -100])
        self.assertEqual(t_vm["intent_mask"], 0.0)
        self.assertEqual(t_vm["uncertain_mask"], 0.0)

        syn_row = {
            "id": "syn1",
            "source": "synapse_authored",
            "annotation": {
                "status": "labeled",
                "intents": ["opinion", "schedule_question"],
                "opinions": [{"aspect": "playback", "sentiment": "negative"}],
            },
        }
        t_syn = encode_record_targets(syn_row)
        self.assertEqual(t_syn["aspect_targets"], [0, 0, 0, 0, 0, 0, 2])
        self.assertEqual(t_syn["intent_targets"], [1.0, 0.0, 1.0, 0.0])
        self.assertEqual(t_syn["intent_mask"], 1.0)
        self.assertEqual(t_syn["uncertain_target"], 0.0)
        self.assertEqual(t_syn["uncertain_mask"], 1.0)

        unc_row = {
            "id": "syn2",
            "source": "synapse_authored",
            "annotation": {"status": "uncertain", "intents": [], "opinions": []},
        }
        t_unc = encode_record_targets(unc_row)
        self.assertEqual(t_unc["aspect_targets"], [-100] * len(ASPECTS))
        self.assertEqual(t_unc["uncertain_target"], 1.0)

    def test_class_weights_oversample_and_scoring_metrics(self) -> None:
        rows = [
            {
                "id": f"vm:{i}",
                "source": "vimovieabsa",
                "aspect_labels": {
                    "overall": "positive" if i == 0 else "none",
                    "plot": "none",
                    "acting": "none",
                    "director": "none",
                    "music": "none",
                    "visual": "none",
                },
            }
            for i in range(6)
        ] + [
            {
                "id": "syn:1",
                "source": "synapse_authored",
                "annotation": {
                    "status": "labeled",
                    "intents": ["opinion"],
                    "opinions": [{"aspect": "playback", "sentiment": "negative"}],
                },
            }
        ]
        weights = compute_aspect_class_weights(rows, max_weight=3.5)
        self.assertEqual(len(weights), len(ASPECTS))
        self.assertGreater(weights[0][1], 1.0)
        self.assertLessEqual(weights[0][1], 3.5)

        expanded = build_training_schedule_rows(rows, synapse_oversample=4)
        self.assertEqual(len(expanded), 6 + 4)

        preds = []
        for idx, row in enumerate(rows):
            aspects = {a: {"label": "none", "confidence": 0.9} for a in ASPECTS}
            conf = 0.9 if idx % 2 == 0 else 0.5
            if row["id"] == "vm:0":
                aspects["overall"] = {"label": "positive", "confidence": 0.95}
            elif row["id"] == "syn:1":
                aspects["playback"] = {"label": "negative", "confidence": 0.88}
            preds.append({
                "id": row["id"],
                "aspects": aspects,
                "intents": ["opinion"] if row["id"] == "syn:1" else [],
                "uncertain": False,
                "min_film_aspect_confidence": conf,
            })

        report = score_predictions(rows, preds)
        self.assertEqual(report["vimovieabsa_any_film_praise"]["f1"], 1.0)
        self.assertEqual(report["aspects"]["playback"]["polarity_macro_f1"], 1.0)

        sweep = selective_threshold_sweep(rows, preds, thresholds=(0.0, 0.8))
        self.assertEqual(sweep[0]["coverage"], 1.0)
        self.assertLess(sweep[1]["coverage"], 1.0)

    @unittest.skipUnless(
        importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"),
        "Requires PyTorch and transformers",
    )
    def test_tiny_multitask_classifier_forward_and_predict_records(self) -> None:
        import torch
        from transformers import XLMRobertaConfig, XLMRobertaModel

        _, _, _, _, _, _, _, Cls = _build_model_and_dataset_classes()
        tiny_cfg = XLMRobertaConfig(
            vocab_size=64, hidden_size=32, num_hidden_layers=1, num_attention_heads=4, intermediate_size=64
        )

        class TinyTokenizer:
            def __call__(self, texts, pair_b=None, **_kwargs):
                ids = [[1, 2, 3, 4] for _ in texts]
                masks = [[1, 1, 1, 1] for _ in texts]
                return {"input_ids": torch.tensor(ids, dtype=torch.long), "attention_mask": torch.tensor(masks, dtype=torch.long)}

        model = Cls.__new__(Cls)
        torch.nn.Module.__init__(model)
        model.encoder = XLMRobertaModel(tiny_cfg, add_pooling_layer=False)
        model.norm = torch.nn.LayerNorm(64)
        model.dropout = torch.nn.Dropout(0.0)
        model.aspect_heads = torch.nn.ModuleList(
            [torch.nn.Sequential(torch.nn.Linear(64, 16), torch.nn.GELU(), torch.nn.Linear(16, 4)) for _ in ASPECTS]
        )
        model.intent_head = torch.nn.Sequential(torch.nn.Linear(64, 16), torch.nn.GELU(), torch.nn.Linear(16, 4))
        model.uncertain_head = torch.nn.Linear(64, 1)

        samples = [
            {"id": "s1", "source": "synapse_authored", "text": "Nhạc hay lắm", "parent_text": ""},
            {"id": "s2", "source": "vimovieabsa", "text": "App lag quá", "parent_text": "Bạn xem sao?"},
        ]
        preds, ms = predict_records(model, TinyTokenizer(), samples, batch_size=2, max_length=16, device="cpu")
        self.assertEqual(len(preds), 2)
        self.assertGreaterEqual(ms, 0.0)
        self.assertEqual(set(preds[0]["aspects"].keys()), set(ASPECTS))
        self.assertGreater(preds[0]["min_film_aspect_confidence"], 0.0)

        from services.streaming.sentiment_absa import (
            count_high_confidence_praise_errors,
            focal_cross_entropy,
            tune_aspect_logit_bias,
            tune_aspect_temperature,
        )

        # Focal loss handles masked targets and down-weights easy examples relative to plain CE
        logits = torch.tensor([[4.0, 0.0, 0.0, 0.0], [0.2, 0.1, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]])
        targets = torch.tensor([0, 1, -100])
        ce_plain = focal_cross_entropy(logits, targets, gamma=0.0, label_smoothing=0.0)
        focal = focal_cross_entropy(logits, targets, gamma=1.5, label_smoothing=0.05)
        self.assertTrue(torch.isfinite(ce_plain) and torch.isfinite(focal))
        self.assertGreater(float(focal), 0.0)

        # Logit bias & temperature calibration respect min_class_support and return valid shapes
        synth_rows = []
        synth_logits = []
        for idx in range(12):
            gold_overall = "neutral" if idx < 6 else "none"
            synth_rows.append({
                "id": f"val:{idx}",
                "source": "vimovieabsa",
                "aspect_labels": {
                    "overall": gold_overall,
                    "plot": "none",
                    "acting": "none",
                    "director": "none",
                    "music": "none",
                    "visual": "none",
                },
            })
            # Borderline logits where neutral is slightly under-confident relative to none
            if gold_overall == "neutral":
                row_l = [[1.2, 0.0, 0.0, 0.9]] + [[2.0, 0.0, 0.0, 0.0]] * 6
            else:
                row_l = [[2.2, 0.0, 0.0, 0.2]] + [[2.0, 0.0, 0.0, 0.0]] * 6
            synth_logits.append(row_l)

        raw_t = torch.tensor(synth_logits, dtype=torch.float32)
        bias = tune_aspect_logit_bias(synth_rows, raw_t, min_class_support=5)
        self.assertEqual(len(bias), len(ASPECTS))
        self.assertEqual(bias[6], [0.0, 0.0, 0.0, 0.0])  # masked playback must remain zero
        self.assertGreater(bias[0][3], 0.0)  # overall neutral boosted safely when support >= 5
        temp = tune_aspect_temperature(synth_rows, raw_t, logit_bias=bias)
        self.assertGreater(temp, 0.0)

        err_diag = count_high_confidence_praise_errors(synth_rows[:2], preds, thresholds=(0.2, 0.9))
        self.assertIn("0.2", err_diag)
