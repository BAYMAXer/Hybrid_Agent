"""Read Prime's append-only JSONL without sending image payloads in event batches."""

import base64
import binascii
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path


_BATCH_EVENTS = 120
_BATCH_BYTES = 2 * 1024 * 1024
_MAX_RECORD_BYTES = 32 * 1024 * 1024
_MAX_IMAGE_BYTES = 16 * 1024 * 1024
_MAX_TEXT_CHARS = 256 * 1024
_IMAGE_TYPES = ("image", "input_image", "output_image", "image_url")
_IMAGE_SIGNATURES = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),
}
_MESSAGE_FIELDS = (
    "role", "api", "model", "provider", "usage", "stopReason", "errorMessage", "responseId",
    "toolCallId", "toolName", "isError", "customType", "display", "diagnostics",
)


def _text(value):
    if len(value) > _MAX_TEXT_CHARS:
        value = value[:_MAX_TEXT_CHARS] + "\n[Log preview truncated]"
    return value.encode("utf-8", "replace").decode("utf-8")


def _public_value(value):
    """Keep JSON serializable and keep inline image payloads out of metadata."""
    if isinstance(value, str):
        if value.startswith("data:image/") and ";base64," in value[:80]:
            return "[Inline image]"
        return _text(value)
    if isinstance(value, list):
        return [_public_value(item) for item in value]
    if isinstance(value, dict):
        if value.get("type") in _IMAGE_TYPES:
            return "[Inline image]"
        return {_text(key): _public_value(item) for key, item in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return round(value * 1000 if abs(value) < 100_000_000_000 else value)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return round(parsed.timestamp() * 1000)
    except (ValueError, OSError, OverflowError):
        return None


def _fields(source, names):
    return {name: _public_value(source[name]) for name in names if name in source}


def _inline_image(block):
    source = block.get("source")
    source = source if isinstance(source, dict) else {}
    mime = block.get("mimeType") or block.get("media_type") or source.get("media_type")
    data = block.get("data") or source.get("data") or block.get("image_url")
    if isinstance(data, dict):
        data = data.get("url")
    if isinstance(data, str) and data.startswith("data:image/"):
        header, _, data = data.partition(",")
        if header.endswith(";base64"):
            mime = header.removeprefix("data:").removesuffix(";base64")
    if isinstance(mime, str) and mime in _IMAGE_SIGNATURES and isinstance(data, str) and data:
        return mime, data
    return None


def _content(value, images, *, include_images=True):
    if isinstance(value, str):
        return [{"type": "text", "text": _text(value)}]
    if not isinstance(value, list):
        return []
    blocks = []
    for block in value:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind in _IMAGE_TYPES:
            if not include_images:
                continue
            image = _inline_image(block)
            if image is None:
                blocks.append({"type": "text", "text": "[Embedded image unavailable]"})
                continue
            blocks.append({"type": "image", "mimeType": image[0], "image_index": len(images)})
            images.append(image)
        else:
            blocks.append(_fields(block, ("type", "text", "thinking", "reasoning", "id", "name", "arguments")))
    return blocks


def _tool_result(event, source, images, *, partial):
    if not isinstance(source, dict):
        event["content"] = _content(source, images, include_images=not partial)
        return
    event["content"] = _content(source.get("content"), images, include_images=not partial)
    details = source.get("details")
    if isinstance(details, dict):
        fields = ("status", "exitCode", "error", "durationMs", "elapsedMs", "truncated")
        if not event["content"]:
            fields += ("stdout", "stderr")
        if extra := _fields(details, fields):
            event["details"] = extra
        if "elapsed_ms" not in event:
            elapsed = details.get("elapsedMs", details.get("durationMs"))
            if isinstance(elapsed, (int, float)) and math.isfinite(elapsed):
                event["elapsed_ms"] = elapsed


def _normalize(record, offset):
    kind = record.get("type")
    if not isinstance(kind, str) or not kind:
        return None, []
    event = {"type": _text(kind), "offset": offset, "timestamp": _timestamp(record.get("timestamp"))}
    event.update(_fields(record, ("toolName", "toolCallId", "args", "isError", "error")))
    elapsed = record.get("elapsed_ms", record.get("elapsedMs", record.get("durationMs")))
    if isinstance(elapsed, (int, float)) and math.isfinite(elapsed):
        event["elapsed_ms"] = elapsed
    images = []
    if kind == "message_update":
        update = record.get("assistantMessageEvent")
        if not isinstance(update, dict):
            return None, []
        delta_type = update.get("type")
        delta = update.get("delta")
        if delta_type not in ("text_delta", "thinking_delta", "reasoning_delta") or not isinstance(delta, str):
            return None, []
        event.update(delta=_text(delta), delta_type=delta_type.removesuffix("_delta"))
        event.update(_fields(update, ("contentIndex",)))
    if kind in ("message_start", "message_end", "message_update"):
        message = record.get("message")
        if isinstance(message, dict):
            timestamp = _timestamp(message.get("timestamp"))
            if timestamp is not None:
                event["timestamp"] = timestamp
            if kind != "message_update":
                event["message"] = _fields(message, _MESSAGE_FIELDS)
                # End records contain the complete output. Start snapshots and
                # streaming copies need no content or attachments of their own.
                if kind == "message_end":
                    event["message"]["content"] = _content(message.get("content"), images)
    elif kind in ("tool_execution_update", "tool_execution_end"):
        partial = kind == "tool_execution_update"
        _tool_result(event, record.get("partialResult" if partial else "result"), images, partial=partial)
    elif kind.endswith("error") and "error" not in event and "message" in record:
        event["error"] = _public_value(record["message"])
    return event, images


def _read_line(stream):
    """Return a complete line, b'' for an oversized line, or None for a partial line."""
    data = stream.readline(_MAX_RECORD_BYTES + 1)
    if data.endswith(b"\n"):
        return data if len(data) <= _MAX_RECORD_BYTES else b""
    if len(data) > _MAX_RECORD_BYTES:
        while chunk := stream.readline(64 * 1024):
            if chunk.endswith(b"\n"):
                return b""
    return None


def _parse(data):
    record = json.loads(data)
    if not isinstance(record, dict):
        raise ValueError("Expected a JSON object")
    return record


def read_events(path: Path, offset: int) -> dict:
    """Read a bounded batch at a byte cursor, retaining any unfinished line."""
    if offset < 0:
        raise ValueError("offset must be nonnegative")
    events = []
    try:
        stream = path.open("rb")
    except FileNotFoundError:
        return {"events": [], "cursor": 0, "has_more": False, "reset": offset != 0}
    with stream:
        reset = offset > os.fstat(stream.fileno()).st_size
        if offset and not reset:
            stream.seek(offset - 1)
            reset = stream.read(1) != b"\n"
        cursor = start = 0 if reset else offset
        stream.seek(cursor)
        while len(events) < _BATCH_EVENTS and cursor - start < _BATCH_BYTES:
            data = _read_line(stream)
            if data is None:
                return {"events": events, "cursor": cursor, "has_more": False, "reset": reset}
            record_offset, cursor = cursor, stream.tell()
            try:
                if not data:
                    raise ValueError("Log record exceeds the display size limit")
                if not data.strip():
                    continue
                event, _ = _normalize(_parse(data), record_offset)
            except (ValueError, RecursionError, OverflowError) as exc:
                event = {"type": "log_record_error", "offset": record_offset, "timestamp": None,
                         "error": _text(str(exc))}
            if event is not None:
                events.append(event)
        return {"events": events, "cursor": cursor,
                "has_more": cursor < os.fstat(stream.fileno()).st_size, "reset": reset}


def read_event_image(path: Path, offset: int, index: int) -> tuple[str, bytes] | None:
    """Retrieve one raster image from the same record served by read_events."""
    if offset < 0 or index < 0:
        return None
    try:
        with path.open("rb") as stream:
            if offset:
                stream.seek(offset - 1)
                if stream.read(1) != b"\n":
                    return None
            data = _read_line(stream)
        if not data:
            return None
        _, images = _normalize(_parse(data), offset)
        mime, encoded = images[index]
        if len(encoded) > ((_MAX_IMAGE_BYTES + 2) // 3) * 4:
            return None
        payload = base64.b64decode(encoded, validate=True)
    except (FileNotFoundError, ValueError, IndexError, RecursionError, OverflowError, binascii.Error):
        return None
    if len(payload) > _MAX_IMAGE_BYTES or not payload.startswith(_IMAGE_SIGNATURES[mime]):
        return None
    if mime == "image/webp" and payload[8:12] != b"WEBP":
        return None
    return mime, payload
