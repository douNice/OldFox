"""仅流式上游的自动回退与 SSE 聚合测试（transport.py 第 339 刀）。

覆盖：
- `_stream_required`：中英文"必须流式"报错的识别，以及无关 400 不误判；
- `_parse_stream_body`：Chat / Responses / Claude 三种 SSE 聚合成与非流式一致的返回值；
- `_attempt_llm_call`：非流式被 400 拒绝后自动改流式重发，并记住该出口；
- 回归：普通通道仍然只发一次非流式请求，请求体里没有 stream。
"""
from __future__ import annotations

import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from astra_backend.llm.transport import (
    _attempt_llm_call,
    _is_stream_only,
    _parse_stream_body,
    _stream_required,
    reset_stream_only_cache,
)

BASE = "http://relay.example/v1"
STREAM_400 = (
    '{"error":{"code":"stream_required","message":"本站只接受流式输出，请在客户端把 stream 设为 true 后再试。'
    'Jarvis answers in streaming mode only; set stream to true."}}'
)


def _cand(model: str = "relay/only-stream", api_format: str = "openai_chat") -> dict:
    return {
        "model": model,
        "base_url": BASE,
        "api_key": "sk-test",
        "api_format": api_format,
        "reasoning_effort": "high",
        "reasoning_type": "auto",
        "api_path": "",
    }


def _http_error(code: int, body: str) -> urllib.error.HTTPError:
    err = urllib.error.HTTPError("http://relay.example/v1", code, "HTTP Error", {}, None)
    err.read = lambda: body.encode("utf-8")
    return err


def _stream_response(chunks: list[str]) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = "".join(chunks).encode("utf-8")
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda *a: False
    return resp


def _json_response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda *a: False
    return resp


class StreamRequiredDetectionTests(unittest.TestCase):
    def test_detects_chinese_and_english_messages(self):
        self.assertTrue(_stream_required(400, STREAM_400))
        self.assertTrue(_stream_required(400, "Stream must be set to true"))
        self.assertTrue(_stream_required(422, '{"error":"this endpoint only supports stream requests"}'))

    def test_ignores_unrelated_400(self):
        self.assertFalse(_stream_required(400, '{"error":"unknown model"}'))
        self.assertFalse(_stream_required(400, '{"error":"upstream is overloaded"}'))
        # 状态码不对时，即便文案像也不认
        self.assertFalse(_stream_required(500, STREAM_400))


class ParseStreamBodyTests(unittest.TestCase):
    def test_chat_deltas_are_joined_with_reasoning_and_usage(self):
        chunks = [
            ": keepalive\n\n",
            'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}\n\n',
            'data: {"choices":[{"delta":{"reasoning_content":"想一想"}}]}\n\n',
            'data: {"choices":[{"delta":{"content":"PO"}}]}\n\n',
            'data: {"choices":[{"delta":{"content":"NG"},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":11,"completion_tokens":2,"total_tokens":13}}\n\n',
            "data: [DONE]\n\n",
        ]
        content, reasoning, usage = _parse_stream_body("".join(chunks).encode("utf-8"), "openai_chat")
        self.assertEqual(content, "PONG")
        self.assertEqual(reasoning, "想一想")
        self.assertEqual(usage["total_tokens"], 13)
        self.assertFalse(usage["truncated"])

    def test_chat_truncation_is_flagged(self):
        chunks = ['data: {"choices":[{"delta":{"content":"半句"},"finish_reason":"length"}]}\n\n']
        _, _, usage = _parse_stream_body("".join(chunks).encode("utf-8"), "openai_chat")
        self.assertTrue(usage["truncated"])

    def test_responses_completed_event_wins(self):
        chunks = [
            'data: {"type":"response.output_text.delta","delta":"PO"}\n\n',
            'data: {"type":"response.output_text.delta","delta":"NG"}\n\n',
            'data: {"type":"response.completed","response":{"output_text":"PONG","status":"completed",'
            '"usage":{"input_tokens":7,"output_tokens":2,"total_tokens":9}}}\n\n',
        ]
        content, _, usage = _parse_stream_body("".join(chunks).encode("utf-8"), "openai_responses")
        self.assertEqual(content, "PONG")
        self.assertEqual(usage["total_tokens"], 9)

    def test_responses_deltas_only(self):
        chunks = ['data: {"type":"response.output_text.delta","delta":"PONG"}\n\n']
        content, _, _ = _parse_stream_body("".join(chunks).encode("utf-8"), "openai_responses")
        self.assertEqual(content, "PONG")

    def test_claude_content_block_deltas(self):
        chunks = [
            'data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"推理"}}\n\n',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"PONG"}}\n\n',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n',
        ]
        content, reasoning, _ = _parse_stream_body("".join(chunks).encode("utf-8"), "claude_messages")
        self.assertEqual(content, "PONG")
        self.assertEqual(reasoning, "推理")


class StreamFallbackTests(unittest.TestCase):
    def setUp(self):
        reset_stream_only_cache()

    @patch("astra_backend.llm.transport.urllib.request.urlopen")
    def test_retries_streamed_once_then_remembers(self, mock_urlopen):
        sse = 'data: {"choices":[{"delta":{"content":"PONG"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        mock_urlopen.side_effect = [_http_error(400, STREAM_400), _stream_response([sse])]

        content, _, _, _ = _attempt_llm_call(_cand(), [{"role": "user", "content": "ping"}], 0.2, None, 30.0)
        self.assertEqual(content, "PONG")
        self.assertTrue(_is_stream_only(BASE, "relay/only-stream"))

        # 第一次请求体没有 stream，重发的那次带了
        first_payload = json.loads(mock_urlopen.call_args_list[0].args[0].data)
        retry_payload = json.loads(mock_urlopen.call_args_list[1].args[0].data)
        self.assertNotIn("stream", first_payload)
        self.assertTrue(retry_payload["stream"])

    @patch("astra_backend.llm.transport.urllib.request.urlopen")
    def test_known_stream_only_goes_straight_to_stream(self, mock_urlopen):
        sse = 'data: {"choices":[{"delta":{"content":"PONG"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        mock_urlopen.side_effect = [_http_error(400, STREAM_400), _stream_response([sse]), _stream_response([sse])]

        _attempt_llm_call(_cand(), [{"role": "user", "content": "ping"}], 0.2, None, 30.0)
        mock_urlopen.reset_mock()
        mock_urlopen.side_effect = [_stream_response([sse])]

        content, _, _, _ = _attempt_llm_call(_cand(), [{"role": "user", "content": "ping"}], 0.2, None, 30.0)
        self.assertEqual(content, "PONG")
        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertTrue(json.loads(mock_urlopen.call_args.args[0].data)["stream"])

    @patch("astra_backend.llm.transport.urllib.request.urlopen")
    def test_plain_channel_still_sends_one_unary_request(self, mock_urlopen):
        mock_urlopen.return_value = _json_response({
            "choices": [{"message": {"content": "PONG"}, "finish_reason": "stop"}],
            "usage": {"total_tokens": 5},
        })
        content, _, _, _ = _attempt_llm_call(_cand("plain/model"), [{"role": "user", "content": "ping"}], 0.2, None, 30.0)
        self.assertEqual(content, "PONG")
        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertNotIn("stream", json.loads(mock_urlopen.call_args.args[0].data))

    @patch("astra_backend.llm.transport.urllib.request.urlopen")
    def test_stream_without_text_is_transient(self, mock_urlopen):
        sse = 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        mock_urlopen.side_effect = [_http_error(400, STREAM_400), _stream_response([sse])]
        with self.assertRaises(Exception) as ctx:
            _attempt_llm_call(_cand(), [{"role": "user", "content": "ping"}], 0.2, None, 30.0)
        self.assertIn("空正文", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
