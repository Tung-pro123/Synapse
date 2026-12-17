import unittest
from unittest.mock import patch

from services.streaming import sentiment_absa, sentiment_retrain


class IronyCliTests(unittest.TestCase):
    def test_training_cli_passes_weight(self):
        with patch("sys.argv", ["train", "--irony-loss-weight", ".25"]), patch.object(
            sentiment_absa, "train_and_evaluate", side_effect=RuntimeError("spy")
        ) as train:
            with self.assertRaisesRegex(RuntimeError, "spy"):
                sentiment_absa.main()
        self.assertEqual(train.call_args.kwargs["irony_loss_weight"], .25)

    def test_retrain_cli_passes_weight(self):
        with patch("sys.argv", ["train", "--irony-loss-weight", ".25"]), patch.object(
            sentiment_retrain, "run_retrain_pipeline", side_effect=RuntimeError("spy")
        ) as train:
            with self.assertRaisesRegex(RuntimeError, "spy"):
                sentiment_retrain.main()
        self.assertEqual(train.call_args.kwargs["irony_loss_weight"], .25)
