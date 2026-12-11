import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from services.streaming.data_io import read_rows
from services.streaming.sentiment_corpus import text_key
from services.streaming.sentiment_pilot import canonical
from services.streaming.sentiment_split import (
    evaluate_rule_baseline,
    normalized_text_key,
    split_corpus,
    verify_split_integrity,
)


def _authored_corpus_rows() -> list[dict]:
    repo_root = Path(__file__).resolve().parents[1]
    authored = read_rows(repo_root / "data/sentiment/synapse_authored_v1.jsonl")
    records = []
    for row in authored:
        records.append({
            "id": row["id"],
            "source": "synapse_authored",
            "text": row["text"],
            "parent_text": row["parent_text"],
            "aspect_labels": None,
            "annotation": canonical(row["annotation"], row["text"]),
            "label_origin": "codex_authored",
            "family": row["family"],
            "derived_from": None,
            "text_key": text_key(row["text"]),
        })
    return records


class SentimentSplitTests(unittest.TestCase):
    def test_grouped_split_preserves_all_five_linkage_types_and_diff_context_rows(self) -> None:
        records = _authored_corpus_rows()
        # Add synthetic ViMovieABSA & BTC linked records testing upstream_id, parent_id, text_key, derived_from
        base_btc = {
            "id": "btc_synthetic:MSG1",
            "source": "btc_synthetic",
            "text": "App lag quá ad",
            "parent_text": "",
            "aspect_labels": None,
            "annotation": canonical(
                {"status": "labeled", "intents": ["opinion"], "opinions": [
                    {"aspect": "playback", "sentiment": "negative", "start": 0, "end": 11, "evidence": "App lag quá"}
                ]},
                "App lag quá ad",
            ),
            "label_origin": "codex_draft",
            "family": None,
            "derived_from": None,
            "text_key": text_key("App lag quá ad"),
        }
        child_btc = {
            "id": "btc_synthetic:MSG2",
            "source": "btc_synthetic",
            "text": "Đúng rồi mình cũng bị",
            "parent_id": "MSG1",
            "parent_text": "App lag quá ad",
            "aspect_labels": None,
            "annotation": canonical({"status": "labeled", "intents": ["other"], "opinions": []}, "Đúng rồi mình cũng bị"),
            "label_origin": "codex_draft",
            "family": None,
            "derived_from": None,
            "text_key": text_key("Đúng rồi mình cũng bị"),
        }
        records.extend([base_btc, child_btc])
        # Link synapse:001 -> btc_synthetic:MSG1 via derived_from
        for rec in records:
            if rec["id"] == "synapse:001":
                rec["derived_from"] = "btc_synthetic:MSG1"
        # Add ViMovieABSA paraphrases sharing upstream_id + duplicate text_key + missing label
        for i in range(12):
            uid = "SHARED_UID" if i in (0, 1) else f"UID_{i}"
            txt = "phim rất hay" if i in (2, 3) else (f"phim thử paraphrase {i}" if i in (0, 1) else f"bình luận riêng {i}")
            records.append({
                "id": f"vimovie:{i}:{uid}",
                "source": "vimovieabsa",
                "upstream_id": uid,
                "text": txt,
                "parent_text": None,
                "aspect_labels": {
                    "overall": None if i == 11 else ("positive" if i % 2 == 0 else "negative"),
                    "plot": "none",
                    "acting": "none",
                    "director": "none",
                    "music": "none",
                    "visual": "none",
                },
                "invalid_labels": {"overall": "negavitve"} if i == 11 else {},
                "annotation": None,
                "label_origin": "upstream",
                "family": None,
                "derived_from": None,
                "text_key": text_key(txt),
            })

        contrasts = Path(__file__).resolve().parents[1] / "data/eval/sentiment_contrasts.csv"
        splits_a, manifest_a = split_corpus(records, seed=42, contrast_path=contrasts)
        splits_b, manifest_b = split_corpus(records, seed=42, contrast_path=contrasts)

        # Deterministic reproducibility
        self.assertEqual(manifest_a["ids_by_split"], manifest_b["ids_by_split"])
        self.assertEqual(sum(len(v) for v in splits_a.values()), len(records))
        self.assertTrue(all(manifest_a["integrity"]["checks"].values()))

        split_of = {r["id"]: name for name, rows in splits_a.items() for r in rows}
        # Same upstream_id paraphrases stay together
        self.assertEqual(split_of["vimovie:0:SHARED_UID"], split_of["vimovie:1:SHARED_UID"])
        # Same text_key duplicates stay together
        self.assertEqual(split_of["vimovie:2:UID_2"], split_of["vimovie:3:UID_3"])
        # Same text with different context (synapse:031 & synapse:032) both retained and grouped together
        self.assertIn("synapse:031", split_of)
        self.assertIn("synapse:032", split_of)
        self.assertEqual(split_of["synapse:031"], split_of["synapse:032"])
        # Parent-child, family, and derived_from chains share the exact same split
        self.assertEqual(split_of["btc_synthetic:MSG1"], split_of["btc_synthetic:MSG2"])
        self.assertEqual(split_of["btc_synthetic:MSG1"], split_of["synapse:001"])
        self.assertEqual(split_of["synapse:001"], split_of["synapse:002"])

        # Missing label count tracked cleanly without failing baseline
        baseline = evaluate_rule_baseline(splits_a)
        skipped = sum(
            baseline["splits"][name]["vimovieabsa_any_film_praise"]["counts"].get("skipped", 0)
            for name in ("train", "validation", "test")
        )
        self.assertEqual(skipped, 1)

    def test_verify_split_integrity_blocks_contrast_and_cross_split_leakage(self) -> None:
        splits = {
            "train": [{
                "id": "r1", "source": "synapse_authored", "text": "Phim này hay lắm",
                "text_key": normalized_text_key("Phim này hay lắm"),
            }],
            "validation": [],
            "test": [],
        }
        with TemporaryDirectory() as tmp:
            contrast_csv = Path(tmp) / "contrasts.csv"
            contrast_csv.write_text("group,text,film_praise,question\n01,Phim này hay lắm,1,0\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Contrast set overlaps"):
                verify_split_integrity(splits, contrast_path=contrast_csv)

        # Cross-split upstream_id leak fails integrity guard
        leaked = {
            "train": [{"id": "a", "source": "vimovieabsa", "upstream_id": "U1", "text": "Câu A", "text_key": text_key("Câu A")}],
            "validation": [{"id": "b", "source": "vimovieabsa", "upstream_id": "U1", "text": "Câu B", "text_key": text_key("Câu B")}],
            "test": [],
        }
        with self.assertRaisesRegex(ValueError, "Split leakage detected on upstream_ids"):
            verify_split_integrity(leaked)

    def test_btc_core_grouping_and_preserve_splits_dir_keep_v2_disjoint(self) -> None:
        from services.streaming.sentiment_expand import btc_core_skeleton, btc_family_id

        sk1 = btc_core_skeleton(
            "@LumaPlay Đang xem Mùa nước Bãi Sậy trên TV thì hiện V502.",
            film_titles=["mua nuoc bai say", "loi hen doc gio"],
        )
        sk2 = btc_core_skeleton(
            "Ad ơi, dang xem Loi hen Doc Gio tren laptop thi hien V502!!!",
            film_titles=["mua nuoc bai say", "loi hen doc gio"],
        )
        self.assertEqual(sk1, sk2)
        self.assertEqual(btc_family_id(sk1), btc_family_id(sk2))

        with TemporaryDirectory() as tmp:
            preserve_dir = Path(tmp) / "v1_splits"
            preserve_dir.mkdir(parents=True)
            v1_train_row = {
                "id": "vimovie:1:U1", "source": "vimovieabsa", "upstream_id": "U1", "text": "Phim tốt",
                "aspect_labels": {"overall": "positive", "plot": "none", "acting": "none", "director": "none", "music": "none", "visual": "none"},
                "text_key": text_key("Phim tốt"),
            }
            v1_val_row = {
                "id": "vimovie:2:U2", "source": "vimovieabsa", "upstream_id": "U2", "text": "Phim ổn",
                "aspect_labels": {"overall": "neutral", "plot": "none", "acting": "none", "director": "none", "music": "none", "visual": "none"},
                "text_key": text_key("Phim ổn"),
            }
            v1_test_row = {
                "id": "vimovie:3:U3", "source": "vimovieabsa", "upstream_id": "U3", "text": "Phim tệ",
                "aspect_labels": {"overall": "negative", "plot": "none", "acting": "none", "director": "none", "music": "none", "visual": "none"},
                "text_key": text_key("Phim tệ"),
            }
            from services.streaming.data_io import write_rows
            write_rows(preserve_dir / "train.jsonl", [v1_train_row])
            write_rows(preserve_dir / "validation.jsonl", [v1_val_row])
            write_rows(preserve_dir / "test.jsonl", [v1_test_row])

            extra_rows = _authored_corpus_rows()[:6]
            all_rows = [v1_train_row, v1_val_row, v1_test_row, *extra_rows]
            splits_v2, manifest_v2 = split_corpus(all_rows, seed=42, preserve_splits_dir=preserve_dir)
            split_of = {r["id"]: sp for sp, rows in splits_v2.items() for r in rows}
            self.assertEqual(split_of["vimovie:1:U1"], "train")
            self.assertEqual(split_of["vimovie:2:U2"], "validation")
            self.assertEqual(split_of["vimovie:3:U3"], "test")
            self.assertEqual(manifest_v2["split_version"], "synapse_grouped_split_v2")
            self.assertTrue(all(manifest_v2["integrity"]["checks"].values()))
