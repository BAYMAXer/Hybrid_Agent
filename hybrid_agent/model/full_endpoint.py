"""完整端点（full endpoint）模型调用。

云网关要求请求发到配置的**完整 URL**（例如 MaaS 的 ``/v1/messages``、
``GUIagent/groundingcloud``），不接受 OpenAI SDK 的 ``base_url`` 再拼
``/chat/completions``。同时云网关的回包可能是 OpenAI 形状，也可能是
Anthropic Messages 形状，这里统一归一化成框架内部使用的 ``choices``。

只做协议适配，不做重试/预算决策；重试仍由 ``ChatModel`` 或调用方负责。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import httpx

FINISH_MAP = {"max_tokens": "length", "refusal": "content_filter", "content_filter": "content_filter"}


class FullEndpointError(RuntimeError):
    """Provider/transport error that is safe to show in logs."""

    def __init__(self, message: str, *, status: Optional[int] = None, detail: str = ""):
        super().__init__(message)
        self.status = status
        self.detail = detail


class ResponseTruncated(FullEndpointError):
    """The provider hit max_tokens; a partial answer must not be treated as valid."""


@dataclass
class Usage:
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None

    def model_dump(self) -> Dict[str, Any]:
        return {key: value for key, value in self.__dict__.items() if value is not None}

    @property
    def budget_tokens(self) -> int:
        return int(self.prompt_tokens or self.input_tokens or 0) + int(
            self.completion_tokens or self.output_tokens or 0)


@dataclass
class Message:
    content: str


@dataclass
class Choice:
    message: Message
    finish_reason: str = "stop"


@dataclass
class Completion:
    choices: List[Choice]
    usage: Usage = field(default_factory=Usage)
    id: Optional[str] = None
    model: Optional[str] = None

    @property
    def text(self) -> str:
        return self.choices[0].message.content if self.choices else ""


def _count(value: Any) -> Optional[int]:
    return value if type(value) is int and value >= 0 else None


def _usage(raw: Any) -> Usage:
    if not isinstance(raw, dict):
        return Usage()
    return Usage(
        prompt_tokens=_count(raw.get("prompt_tokens")),
        completion_tokens=_count(raw.get("completion_tokens")),
        total_tokens=_count(raw.get("total_tokens")),
        input_tokens=_count(raw.get("input_tokens")),
        output_tokens=_count(raw.get("output_tokens")),
    )


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: List[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            if block.get("type") in {"text", "output_text"} and isinstance(block.get("text"), str):
                parts.append(block["text"])
    return "".join(parts)


def normalize_completion(data: Any) -> Completion:
    """把 OpenAI / Anthropic 两种回包统一成 ``Completion``。

    只接受可判定的成功回包；厂商错误、空回包、截断都显式失败，
    绝不把半截文本当成有效决策。
    """
    if not isinstance(data, dict):
        raise FullEndpointError("invalid_response")
    if data.get("error") or data.get("error_type"):
        raise FullEndpointError("provider_error")
    usage = _usage(data.get("usage"))
    if isinstance(data.get("choices"), list) and data["choices"]:
        choice = data["choices"][0] if isinstance(data["choices"][0], dict) else {}
        finish = choice.get("finish_reason") or "stop"
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        text = _content_text(message.get("content"))
    elif isinstance(data.get("content"), list) or data.get("type") == "message":
        # Anthropic Messages：content 是 [{type:"text", text:"..."}] 块。
        text = _content_text(data.get("content"))
        finish = FINISH_MAP.get(str(data.get("stop_reason") or ""), "stop")
    else:
        raise FullEndpointError("invalid_response")
    if finish == "length":
        raise ResponseTruncated("response_truncated")
    if finish == "content_filter":
        raise FullEndpointError("response_refused")
    return Completion(choices=[Choice(Message(text), finish)], usage=usage,
                      id=data.get("id"), model=data.get("model"))


def request_headers(extra: Optional[Dict[str, str]]) -> Dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    for key, value in (extra or {}).items():
        if isinstance(key, str) and isinstance(value, str) and (
                not key.lower().startswith("content-type")):
            headers[key] = value
    return headers


def post_chat(*, url: str, headers: Optional[Dict[str, str]], payload: Dict[str, Any],
              timeout: float, verify: Any = True,
              client: Optional[httpx.Client] = None) -> Completion:
    owns_client = client is None
    http = client or httpx.Client(trust_env=False, timeout=timeout, verify=verify)
    try:
        response = http.post(url, json=payload, headers=request_headers(headers),
                             timeout=timeout)
        if response.status_code >= 400:
            try:
                detail = response.text[:500]
            except Exception:  # noqa: BLE001
                detail = ""
            raise FullEndpointError(f"http_status_{response.status_code}",
                                    status=response.status_code, detail=detail)
        try:
            data = response.json()
        except ValueError as exc:
            raise FullEndpointError("invalid_json") from exc
        return normalize_completion(data)
    except httpx.HTTPError as exc:
        raise FullEndpointError(type(exc).__name__) from exc
    finally:
        if owns_client:
            http.close()


def stream_chat(*, url: str, headers: Optional[Dict[str, str]], payload: Dict[str, Any],
                timeout: float, verify: Any, on_delta: Callable[[str], None],
                client: Optional[httpx.Client] = None) -> Completion:
    """流式调用完整端点；兼容 Anthropic SSE 与 OpenAI chunk。"""
    owns_client = client is None
    http = client or httpx.Client(trust_env=False, timeout=timeout, verify=verify)
    merged = request_headers(headers)
    merged["Accept"] = "text/event-stream"
    try:
        with http.stream("POST", url, json={**payload, "stream": True}, headers=merged,
                         timeout=timeout) as response:
            if response.status_code >= 400:
                try:
                    detail = response.read()[:500].decode("utf-8", "replace")
                except Exception:  # noqa: BLE001
                    detail = ""
                raise FullEndpointError(f"http_status_{response.status_code}",
                                        status=response.status_code, detail=detail)
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" not in content_type:
                try:
                    data = json.loads(response.read())
                except ValueError as exc:
                    raise FullEndpointError("invalid_json") from exc
                completion = normalize_completion(data)
                if completion.text:
                    on_delta(completion.text)
                return completion

            parts: List[str] = []
            finish = "stop"
            usage = Usage()
            response_id = response_model = None
            for raw_line in response.iter_lines():
                line = (raw_line or "").strip()
                if not line.startswith("data:"):
                    continue
                chunk_text = line[5:].strip()
                if not chunk_text or chunk_text == "[DONE]":
                    continue
                try:
                    event = json.loads(chunk_text)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    raise FullEndpointError("provider_error")
                if event.get("usage"):
                    usage = _usage(event["usage"])
                if event.get("type") == "content_block_delta":
                    delta = event.get("delta") or {}
                    text = delta.get("text") if isinstance(delta, dict) else ""
                elif event.get("type") == "message_delta":
                    stop = (event.get("delta") or {}).get("stop_reason")
                    if stop:
                        finish = FINISH_MAP.get(str(stop), "stop")
                    continue
                elif isinstance(event.get("choices"), list) and event["choices"]:
                    choice = event["choices"][0] or {}
                    delta = choice.get("delta") or {}
                    text = delta.get("content") if isinstance(delta, dict) else ""
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
                else:
                    response_id = event.get("id") or response_id
                    response_model = event.get("model") or response_model
                    continue
                response_id = event.get("id") or response_id
                response_model = event.get("model") or response_model
                if isinstance(text, str) and text:
                    parts.append(text)
                    on_delta(text)
            if finish == "length":
                raise ResponseTruncated("response_truncated")
            if finish == "content_filter":
                raise FullEndpointError("response_refused")
            return Completion(choices=[Choice(Message("".join(parts)), finish)], usage=usage,
                              id=response_id, model=response_model)
    except httpx.HTTPError as exc:
        raise FullEndpointError(type(exc).__name__) from exc
    finally:
        if owns_client:
            http.close()


class _ChatCompletions:
    def __init__(self, owner: "FullEndpointChat"):
        self._owner = owner

    def create(self, **kwargs: Any) -> Completion:
        payload = {key: value for key, value in kwargs.items()
                   if key not in {"extra_body", "response_format"}}
        return post_chat(url=self._owner.url, headers=self._owner.headers, payload=payload,
                         timeout=self._owner.timeout, verify=self._owner.verify,
                         client=self._owner._client)


class _ChatNamespace:
    def __init__(self, owner: "FullEndpointChat"):
        self.completions = _ChatCompletions(owner)


class FullEndpointChat:
    """把完整端点包装成 ``client.chat.completions.create`` 形状。

    grounding 等调用方按 OpenAI SDK 的用法取回包；这里返回结构兼容的
    ``Completion``（``choices[0].message.content``、``usage.model_dump()``），
    因此适配器只需要替换 ``_get_client()``。
    """

    def __init__(self, url: str, headers: Optional[Dict[str, str]] = None,
                 timeout: float = 180.0, verify: Any = True):
        self.url = url
        self.headers = dict(headers or {})
        self.timeout = timeout
        self.verify = verify
        self.chat = _ChatNamespace(self)
        self._client = httpx.Client(trust_env=False, timeout=timeout, verify=verify)

    def close(self) -> None:
        self._client.close()
