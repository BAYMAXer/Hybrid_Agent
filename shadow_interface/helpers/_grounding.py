"""Screenshot grounding adapted from the upstream S4 GUI helper for Windows Prime."""

import base64
import json
import os
from pathlib import Path
import re
import struct
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_COORDINATES = re.compile(rf"({_NUMBER})\s*,\s*({_NUMBER})")


def _endpoint():
    base_url = os.getenv("AGENT_S4_GROUNDING_BASE_URL")
    if base_url:
        model = os.getenv("AGENT_S4_GROUNDING_MODEL")
        key_env = os.getenv("AGENT_S4_GROUNDING_API_KEY_ENV")
        key = os.getenv(key_env) if key_env else "local"
        if not key:
            raise RuntimeError(f"Set {key_env} to use the configured grounding endpoint.")
    else:
        base_url = os.getenv("OPENAI_BASE_URL")
        model = os.getenv("OPENAI_MODEL")
        key = os.getenv("OPENAI_API_KEY") or "local"
    if not base_url or not model:
        raise RuntimeError("Run through s4_task_agent or set OPENAI_BASE_URL and OPENAI_MODEL for grounding.")
    return base_url.rstrip("/"), model, key


def _output_text(body, use_responses):
    if use_responses:
        return "\n".join(
            content["text"]
            for item in body["output"] if item.get("type") == "message"
            for content in item["content"] if content.get("type") == "output_text"
        ).strip()
    return (body["choices"][0]["message"]["content"] or "").strip()


def locate(screenshot_path, target_description, max_retries):
    max_retries = int(max_retries)
    if max_retries < 1:
        raise ValueError("max_retries must be positive.")
    raw = Path(screenshot_path).read_bytes()
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise ValueError(f"Not a PNG: {screenshot_path}")
    width, height = struct.unpack(">II", raw[16:24])
    if not width or not height:
        raise ValueError(f"PNG has invalid dimensions: {screenshot_path}")

    base_url, model, key = _endpoint()
    image_url = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    use_responses = os.getenv("AGENT_S4_GROUNDING_API") == "responses"
    query = (
        f"Find: {target_description}\n"
        "Reply with only the coordinate as (x,y) where x and y are floats in "
        "[0,1] relative to the image width and height."
    )
    if use_responses:
        endpoint = "/responses"
        payload = {
            "model": model,
            "max_output_tokens": 2000,
            "store": False,
            "reasoning": {"effort": "none"},
            "input": [{"role": "user", "content": [
                {"type": "input_text", "text": query},
                {"type": "input_image", "image_url": image_url, "detail": "auto"},
            ]}],
        }
    else:
        endpoint = "/chat/completions"
        payload = {
            "model": model,
            "max_tokens": 2000,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": query},
                {"type": "image_url", "image_url": {"url": image_url}},
            ]}],
        }
    request = Request(base_url + endpoint, data=json.dumps(payload).encode("utf-8"), headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + key,
    })

    for attempt in range(max_retries):
        try:
            with urlopen(request, timeout=120) as response:
                reply = _output_text(json.load(response), use_responses)
            match = _COORDINATES.search(reply)
            if not match:
                raise ValueError(f"Grounding model returned no coordinates: {reply[:200]!r}.")
            fx, fy = map(float, match.groups())
            # Convert normalized points to screenshot pixels. Accept pixel replies as upstream does.
            x = round(fx * width) if fx <= 1.0 else round(fx)
            y = round(fy * height) if fy <= 1.0 else round(fy)
            return {"text": f"({max(0, min(width - 1, x))},{max(0, min(height - 1, y))})"}
        except HTTPError as exc:
            exc.close()
            if exc.code != 429 or attempt == max_retries - 1:
                raise
        except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            if attempt == max_retries - 1:
                raise
        time.sleep(1)
