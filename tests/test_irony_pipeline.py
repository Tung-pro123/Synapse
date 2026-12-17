import json
import tempfile
import unittest
from pathlib import Path

from services.streaming.sentiment_corpus import prepare
from services.streaming.sentiment_split import split_corpus


def corpus_fixture(directory, row, **options):
    movies = directory / "empty.csv"
    movies.write_text("comment_id,source,text\n", encoding="utf8")
    empty = directory / "empty.jsonl"
    empty.write_text("", encoding="utf8")
    irony = directory / "irony.jsonl"
    irony.write_text(json.dumps(row) + "\n", encoding="utf8")
    return prepare(movies, empty, empty, **{key: (irony,) for key in options})


def example(**overrides):
    return dict(dict(id="audit:1", text="Wonderful. It crashed again.", split="test",
                     family="template:1", pair_id="pair:1", reviewed=True, ironic=True,
                     label_origin="human_agreed", irony_source="synthetic",
                     review_votes={"a": {}, "b": {}},
                     annotation={"status": "uncertain", "intents": [], "opinions": []}), **overrides)


class IronyPipelineTests(unittest.TestCase):
    def test_review_to_split_and_training_example(self):
        from scripts.evaluate_irony import score
        from scripts.plan_irony_experiment import select_train
        from scripts.review_irony_dataset import reconcile
        from services.streaming.sentiment_absa import _build_model_and_dataset_classes, make_collate_fn

        original = example(split="train", text="Wonderful. It crashed again. 🙃")
        vote = dict(id=original["id"], reviewer="a", ironic=False, reason="checked", annotation=original["annotation"])
        reviews, conflicts = reconcile({original["id"]: original}, [vote, dict(vote, reviewer="b")])
        self.assertFalse(conflicts)
        with tempfile.TemporaryDirectory() as tmp:
            rows = corpus_fixture(Path(tmp), reviews[0], irony_paths=True)
            splits, _ = split_corpus(rows)
        prepared = splits["train"][0]
        self.assertIs(select_train([prepared], seed=1)[0]["ironic"], False)
        torch, _, _, _, _, _, dataset, _ = _build_model_and_dataset_classes()
        collate = make_collate_fn(lambda *args, **kwargs: {
            "input_ids": torch.ones((1, 1), dtype=torch.long),
            "attention_mask": torch.ones((1, 1), dtype=torch.long),
        }, 16, torch)
        batch = collate([dataset([prepared])[0]])
        self.assertEqual(batch["ironic"], [False])
        self.assertEqual(batch["sample_weight"].tolist(), [1.0])
        metrics = score([prepared], [dict(id=prepared["id"], status="uncertain", opinions=[])])
        self.assertEqual(metrics["unscorable"], 1)

    def test_general_ingestion_rejects_partitioned_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            for key in ("extra_active", "extra_authored"):
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "partition"):
                    corpus_fixture(Path(tmp), example(), **{key: True})

    def test_locked_partition_and_label_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = corpus_fixture(Path(tmp), example(), irony_paths=True)
            splits, _ = split_corpus(rows)
            self.assertEqual(splits["train"], [])
            self.assertIs(splits["test"][0]["ironic"], True)
            self.assertEqual(splits["test"][0]["irony_source"], "synthetic")
            with self.assertRaisesRegex(ValueError, "partition"):
                split_corpus(rows + [dict(rows[0], id="audit:2", locked_split="train")])

    def test_unreviewed_synthetic_excluded_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = corpus_fixture(Path(tmp), example(split="train", reviewed=False,
                                  label_origin="synthetic_irony_v1"), irony_paths=True)
            self.assertEqual(rows, [])
