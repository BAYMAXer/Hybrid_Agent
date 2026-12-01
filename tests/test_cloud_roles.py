import json

import httpx
import pytest
from PIL import Image

from hybrid_agent.adapters.uivenus2_grounding import UIVenus2Grounding, _extract_coords
from hybrid_agent.model.decision_judge import DecisionJudge, DecisionJudgeConfig
from tests.support import HttpRecorder


def test_grounding_coordinate_parser_matches_extension_contract():
    assert _extract_coords("[500,500]") == (500.0, 500.0)
    assert _extract_coords("Got it. The black square is at (130, 130) right?") == (130.0, 130.0)
    assert _extract_coords('{"point":{"x":10,"y":20}}') == (10.0, 20.0)
    assert _extract_coords("[100,200,300,400]") == (200.0, 300.0)
    assert _extract_coords("[-1,-1]") is None
    assert _extract_coords("[−1,−1]") is None  # U+2212
    assert _extract_coords("no coordinates here") is None
    assert _extract_coords("(1200, 100)") is None
    # 推理文本里先出现无效框，后面才是最终坐标。
    reasoning = "maybe [77,77,40,40]? no... final [77,77,117,117]"
    assert _extract_coords(reasoning) == (97.0, 97.0)


def _judge_config(**overrides):
    values = {
        "url": "https://apigw.example.com/api/GUIagent/Jevcloud",
        "model": "d3-flash",
        "endpoint_mode": "full",
        "headers": {"Authorization": "bearer cloud", "X-HW-APPKEY": "ak", "X-HW-ID": "id"},
        "review_mode": "exclusive",
    }
    values.update(overrides)
    return DecisionJudgeConfig(**values)


def test_jev_full_endpoint_uses_exact_url_and_headers():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["hw"] = request.headers.get("x-hw-appkey")
        body = json.loads(request.content)
        assert body["model"] == "d3-flash"
        assert set(body["questions"]) == {"settled"}
        return httpx.Response(200, json={
            "model": "d3-flash",
            "answers": {"settled": {"type": "choice", "probabilities": {"yes": 0.95, "no": 0.05},
                                    "choice": "yes"}}})

    judge = DecisionJudge(_judge_config(), transport=httpx.MockTransport(handler))
    try:
        result = judge.decide({"task": "t"}, {"settled": {
            "type": "choice", "criteria": {"yes": "已完成", "no": "未完成"},
            "instructions": "判断是否完成"}})
    finally:
        judge.close()
    assert seen["url"] == "https://apigw.example.com/api/GUIagent/Jevcloud"
    assert seen["auth"] == "bearer cloud"
    assert seen["hw"] == "ak"
    assert result["status"] == "answered"
    assert result["answers"]["settled"]["label"] == "yes"


def test_judge_base_mode_still_appends_systemone():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={
            "answers": {"q": {"type": "noul", "noul": 0.2}}})

    judge = DecisionJudge(DecisionJudgeConfig(
        url="https://gw/v1", model="d3", headers={}, endpoint_mode="base"),
        transport=httpx.MockTransport(handler))
    try:
        judge.decide({"task": "t"}, {"q": {"type": "noul", "instructions": "是否继续"}})
    finally:
        judge.close()
    assert seen["url"] == "https://gw/v1/systemone"


def test_grounding_full_endpoint(tmp_path):
    image_path = tmp_path / "shot.png"
    Image.new("RGB", (100, 100), "white").save(image_path)

    def responder(request):
        return 200, {"content-type": "application/json"}, {
            "choices": [{"message": {"content": "[500,500]"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        }

    with HttpRecorder(responder) as server:
        grounding = UIVenus2Grounding(
            url=f"{server.base}/api/GUIagent/groundingcloud", api_key="EMPTY",
            model="UI-Venus-2-9B", width=1000, height=1000, endpoint_mode="full",
            headers={"Authorization": "bearer cloud"}, verify=True)
        result = grounding.locate(str(image_path), "搜索框")
        grounding.close()

    assert (result.x, result.y) == (50, 50)
    request = server.requests[0]
    assert request["path"] == "/api/GUIagent/groundingcloud"
    assert request["headers"]["authorization"] == "bearer cloud"
    assert "extra_body" not in request["body"]
    assert request["body"]["max_tokens"] == 1024
