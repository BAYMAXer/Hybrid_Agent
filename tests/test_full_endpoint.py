import json

import pytest

from hybrid_agent.config import ModelConfig
from hybrid_agent.model.decision_model import ChatModel
from hybrid_agent.model.full_endpoint import FullEndpointError, normalize_completion
from tests.support import HttpRecorder as _Server


ANTHROPIC_OK = {
    "type": "message", "id": "msg_1", "model": "common",
    "content": [{"type": "text", "text": '{"action":"wait"}'}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 11, "output_tokens": 4},
}


def test_normalize_anthropic_shape():
    completion = normalize_completion(ANTHROPIC_OK)
    assert completion.text == '{"action":"wait"}'
    assert completion.usage.input_tokens == 11
    assert completion.usage.output_tokens == 4
    assert completion.usage.model_dump() == {"input_tokens": 11, "output_tokens": 4}


def test_normalize_openai_shape():
    completion = normalize_completion({
        "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    })
    assert completion.text == "hello"
    assert completion.usage.prompt_tokens == 3


def test_normalize_truncated_and_errors():
    with pytest.raises(FullEndpointError) as info:
        normalize_completion({"type": "message", "content": [],
                              "stop_reason": "max_tokens"})
    assert type(info.value).__name__ == "ResponseTruncated"
    with pytest.raises(FullEndpointError):
        normalize_completion({"error": {"message": "boom"}})
    with pytest.raises(FullEndpointError):
        normalize_completion({"unexpected": True})


def test_chat_uses_exact_endpoint_and_headers():
    with _Server(lambda request: (200, {"content-type": "application/json"}, ANTHROPIC_OK)) as server:
        model = ChatModel(ModelConfig(
            name="common", url=f"{server.base}/v1/messages", endpoint_mode="full",
            headers={"Authorization": "Bearer secret"},
            temperature=0.0, max_tokens=64, disable_thinking=False))
        text = model.chat([{"role": "user", "content": "ping"}])
        assert text == '{"action":"wait"}'
        request = server.requests[0]
        assert request["path"] == "/v1/messages"
        assert request["headers"]["authorization"] == "Bearer secret"
        assert request["body"]["model"] == "common"
        assert request["body"]["max_tokens"] == 64
        assert "extra_body" not in request["body"]
        assert model.last_call["usage"] == {"input_tokens": 11, "output_tokens": 4}


def test_truncated_is_not_retried():
    payload = {**ANTHROPIC_OK, "stop_reason": "max_tokens"}
    with _Server(lambda request: (200, {"content-type": "application/json"}, payload)) as server:
        model = ChatModel(ModelConfig(name="common", url=f"{server.base}/v1/messages",
                                      endpoint_mode="full", headers={}, max_tokens=8))
        with pytest.raises(RuntimeError, match="response_truncated"):
            model.chat([{"role": "user", "content": "ping"}])
        assert len(server.requests) == 1


def test_json_mode_falls_back_when_gateway_rejects_response_format():
    def responder(request):
        if "response_format" in request["body"]:
            return 400, {"content-type": "text/plain"}, b"unsupported field: response_format"
        return 200, {"content-type": "application/json"}, ANTHROPIC_OK

    with _Server(responder) as server:
        model = ChatModel(ModelConfig(name="common", url=f"{server.base}/v1/messages",
                                      endpoint_mode="full", headers={}))
        text = model.chat([{"role": "user", "content": "ping"}], json_mode=True)
        assert text == '{"action":"wait"}'
        assert len(server.requests) == 2
        assert "response_format" not in server.requests[1]["body"]
        assert model.last_call["attempts"][0]["retry_policy"] == "request_option_adjusted"


def test_streaming_anthropic_sse():
    events = [
        {"type": "message_start", "message": {"id": "m1", "model": "common"}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hel"}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
        {"type": "message_stop"},
    ]
    body = "".join(f"event: x\ndata: {json.dumps(event)}\n\n" for event in events).encode()

    with _Server(lambda request: (200, {"content-type": "text/event-stream"}, body)) as server:
        model = ChatModel(ModelConfig(name="common", url=f"{server.base}/v1/messages",
                                      endpoint_mode="full", headers={}))
        chunks = []
        text = model.chat_stream([{"role": "user", "content": "ping"}], chunks.append)
        assert text == "Hello"
        assert chunks == ["Hel", "lo"]
