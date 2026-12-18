import json

import httpx
from openai import OpenAI

from qa_agent.domain.requirements import RequirementAssessment
from qa_agent.integrations.llm import OpenAITestDesigner


def test_provider_requests_typed_responses_without_storing_them():
    expected = RequirementAssessment(questions=[], criteria=[])

    def respond(request):
        assert request.url.path == "/v1/responses"
        body = json.loads(request.content)
        assert body["store"] is False
        assert "tools" not in body
        assert body["input"][0]["role"] == "developer"
        assert body["text"]["format"]["strict"] is True
        assert body["text"]["format"]["name"] == "RequirementAssessment"
        return httpx.Response(
            200,
            json={
                "id": "resp_fixture",
                "object": "response",
                "created_at": 1,
                "model": "fixture-model",
                "status": "completed",
                "parallel_tool_calls": False,
                "tool_choice": "none",
                "tools": [],
                "output": [
                    {
                        "id": "msg_fixture",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "annotations": [],
                                "text": expected.model_dump_json(),
                            }
                        ],
                    }
                ],
            },
        )

    transport = httpx.MockTransport(respond)
    with OpenAI(
        api_key="unused-test-placeholder",
        base_url="https://provider.example.test/v1",
        http_client=httpx.Client(transport=transport),
    ) as client:
        designer = OpenAITestDesigner("unused-test-placeholder", "fixture-model", client)
        assert designer.analyze({"text": "Cart quantities range from 1 to 5."}) == expected
