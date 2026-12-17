import unittest
from types import SimpleNamespace
from unittest.mock import patch

from services.streaming.sentiment_absa import _build_model_and_dataset_classes, masked_irony_loss


class IronyHeadTests(unittest.TestCase):
    def test_weighted_gradient_and_unknown_mask(self):
        import torch

        logits = torch.zeros(3, requires_grad=True)
        loss = masked_irony_loss(logits, [True, False, None], torch.tensor([1., .25, 1.]))
        loss.backward()
        torch.testing.assert_close(logits.grad, torch.tensor([-.4, .1, 0.]))

    def test_legacy_output_and_masked_backward(self):
        torch, nn, _, _, _, _, _, model_class = _build_model_and_dataset_classes()

        class Encoder(nn.Module):
            config = SimpleNamespace(hidden_size=4)

            def __init__(self):
                super().__init__()
                self.embedding = nn.Embedding(8, 4)

            def forward(self, input_ids, attention_mask):
                return SimpleNamespace(last_hidden_state=self.embedding(input_ids))

        auto_model = model_class.__init__.__closure__
        auto_model = dict(zip(model_class.__init__.__code__.co_freevars, auto_model))["AutoModel"].cell_contents
        with patch.object(auto_model, "from_pretrained", side_effect=lambda *args, **kwargs: Encoder()):
            v2 = model_class().eval()
            v3 = model_class(irony_head=True).eval()
        incompatible = v3.load_state_dict(v2.state_dict(), strict=False)
        self.assertEqual(set(incompatible.missing_keys), {"irony_head.weight", "irony_head.bias"})
        self.assertFalse(incompatible.unexpected_keys)
        ids = torch.tensor([[1, 2], [1, 3]])
        mask = torch.ones_like(ids)
        self.assertEqual(len(v2(ids, mask)), 3)
        outputs = v3(ids, mask, include_irony=True)
        for previous, current in zip(v2(ids, mask), outputs[:3]):
            torch.testing.assert_close(previous, current)
        logits = outputs[3]
        self.assertEqual(masked_irony_loss(logits, [None, None]).item(), 0)
        masked_irony_loss(logits, [True, None]).backward()
        self.assertIsNotNone(v3.irony_head.weight.grad)
