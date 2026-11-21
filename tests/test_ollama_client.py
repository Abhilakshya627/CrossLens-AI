import unittest
from unittest.mock import Mock, patch

from models.llm_client import OllamaClient


class OllamaClientTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    @patch("models.llm_client.requests.post")
    def test_qwen_uses_non_thinking_mode_for_structured_output(self, post):
        response = Mock()
        response.json.return_value = {"message": {"content": '{"ok": true}'}}
        post.return_value = response

        client = OllamaClient(model="qwen3.5:4b")
        result = client.generate_json("Return JSON.", "Return {ok:true}.")

        self.assertEqual(result, {"ok": True})
        payload = post.call_args.kwargs["json"]
        self.assertIs(payload["think"], False)

    @patch.dict("os.environ", {"OLLAMA_THINK": "sometimes"})
    def test_invalid_thinking_setting_fails_clearly(self):
        with self.assertRaisesRegex(ValueError, "OLLAMA_THINK"):
            OllamaClient(model="qwen3.5:4b")


if __name__ == "__main__":
    unittest.main()
