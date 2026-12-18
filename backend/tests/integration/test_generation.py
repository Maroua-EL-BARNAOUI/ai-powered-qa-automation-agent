from qa_agent.application.generation_worker import GenerationWorker
from qa_agent.domain.requirements import GeneratedCases, RequirementAssessment
from qa_agent.workflows.checkpoints import postgres_checkpoints

INITIAL = "A shopper can save a cart quantity. The allowed quantity range needs confirmation."
RULE = "A shopper can save whole-number quantities from 1 to 5."
ERROR = "For values outside that range, show a validation error and preserve the saved quantity."


class FixtureDesigner:
    model_id = "structured-test-fixture"

    def __init__(self):
        self.calls = []

    def analyze(self, requirement):
        self.calls.append("analyze")
        if requirement["text"] == INITIAL:
            return RequirementAssessment.model_validate(
                {
                    "questions": [
                        {
                            "question": "What quantity range and rejection behavior should apply?",
                            "blocking": True,
                            "source_quote": "The allowed quantity range needs confirmation.",
                        }
                    ],
                    "criteria": [],
                }
            )
        return RequirementAssessment.model_validate(
            {
                "questions": [],
                "criteria": [{"description": "Accept the stated range", "source_quote": RULE}],
            }
        )

    def generate(self, requirement, analysis):
        self.calls.append("generate")
        return GeneratedCases.model_validate(
            {
                "cases": [
                    {
                        "description": title,
                        "preconditions": "Start with quantity 2.",
                        "steps": [{"instruction": instruction}],
                        "expected_result": expected,
                        "priority": "high",
                        "category": category,
                        "source_quote": quote,
                        "criterion_keys": [criterion],
                    }
                    for title, category, instruction, expected, quote, criterion in (
                        (
                            "Save a typical amount",
                            "positive",
                            "Save 3.",
                            "Quantity becomes 3.",
                            RULE,
                            "QTY-VALID",
                        ),
                        (
                            "Reject out-of-range input",
                            "negative",
                            "Save 7.",
                            "Validation appears and quantity stays 2.",
                            ERROR,
                            "QTY-INVALID",
                        ),
                        (
                            "Save the upper boundary",
                            "boundary",
                            "Save 5.",
                            "Quantity becomes 5.",
                            RULE,
                            "QTY-VALID",
                        ),
                        (
                            "Keep the last valid quantity",
                            "edge",
                            "Save 0, reload, and inspect quantity.",
                            "Validation appears and the saved quantity remains 2.",
                            ERROR,
                            "QTY-INVALID",
                        ),
                    )
                ]
            }
        )


def author_requirement(client, auth, prefix, *, text=INITIAL):
    response = client.post(
        f"{prefix}/requirements",
        headers=auth("author"),
        json={
            "key": "REQ-CART-QTY",
            "title": "Cart quantity",
            "text": text,
        },
    )
    assert response.status_code == 201, response.text
    return response


def request_generation(client, auth, prefix, feature, revision_id, *, key="generate"):
    return client.post(
        f"{prefix}/generations",
        headers={**auth("author"), "Idempotency-Key": key},
        json={
            "feature_id": feature,
            "requirement_revision_id": revision_id,
        },
    )


def test_generation_pauses_for_clarification_and_human_review(api, project):
    client, auth = api
    prefix, feature, _ = project
    requirement = author_requirement(client, auth, prefix)
    generation = request_generation(
        client, auth, prefix, feature, requirement.json()["latest_revision_id"]
    )
    assert generation.status_code == 202, generation.text
    assert (
        request_generation(
            client,
            auth,
            prefix,
            feature,
            requirement.json()["latest_revision_id"],
        ).json()
        == generation.json()
    )
    url = generation.headers["Location"]
    fake = FixtureDesigner()
    dsn = client.app.state.settings.database_url.get_secret_value()
    with postgres_checkpoints(dsn) as saver:
        assert GenerationWorker(client.app.state.sessions, fake, checkpointer=saver).tick()
    paused = client.get(url, headers=auth("author")).json()
    assert paused["state"] == "awaiting_clarification"
    assert paused["analyses"][0]["questions"][0]["blocking"]
    assert paused["drafts"] == []
    assert fake.calls == ["analyze"]

    revised = client.post(
        f"{requirement.headers['Location']}/revisions",
        headers={**auth("author"), "If-Match": requirement.headers["ETag"]},
        json={
            "title": "Cart quantity",
            "text": f"{RULE} {ERROR}",
            "acceptance_criteria": [
                {"key": "QTY-VALID", "description": RULE},
                {"key": "QTY-INVALID", "description": ERROR},
            ],
        },
    )
    assert revised.status_code == 201, revised.text
    accepted = client.post(
        f"{url}/decisions",
        headers=auth("author"),
        json={
            "pause_id": paused["pause_id"],
            "decision": "continue",
            "clarified_requirement_revision_id": revised.json()["id"],
        },
    )
    assert accepted.status_code == 200 and accepted.json()["state"] == "queued", accepted.text
    with postgres_checkpoints(dsn) as saver:
        worker = GenerationWorker(client.app.state.sessions, fake, checkpointer=saver)
        assert worker.tick()
        assert not worker.tick()
    generated = client.get(url, headers=auth("reviewer")).json()
    assert generated["state"] == "awaiting_review", generated
    assert fake.calls == ["analyze", "analyze", "generate"]
    categories = set()
    for draft in generated["drafts"]:
        case_url = f"{prefix}/cases/{draft['case_id']}"
        case = client.get(case_url, headers=auth("viewer")).json()
        assert not case["approved_revision_id"]
        revision = client.get(
            f"{case_url}/revisions/{draft['case_revision_id']}", headers=auth("viewer")
        ).json()
        categories.add(revision["category"])
        assert revision["origin"] == "generated"
        assert revision["source_requirement_revision_id"] == revised.json()["id"]
        assert revision["criterion_ids"]
        review_url = f"{prefix}/reviews/{draft['review_id']}"
        review = client.get(review_url, headers=auth("reviewer"))
        forbidden = client.patch(
            review_url,
            headers={**auth("author"), "If-Match": review.headers["ETag"]},
            json={"decision": "approve"},
        )
        assert forbidden.status_code == 403
        decision = client.patch(
            review_url,
            headers={**auth("reviewer"), "If-Match": review.headers["ETag"]},
            json={"decision": "approve"},
        )
        assert decision.status_code == 200, decision.text
    assert categories == {"positive", "negative", "boundary", "edge"}
    assert client.get(url, headers=auth("viewer")).json()["state"] == "completed"


def test_ungrounded_model_output_creates_no_cases(api, project):
    client, auth = api
    prefix, feature, _ = project
    requirement = author_requirement(client, auth, prefix, text=RULE)
    queued = request_generation(
        client, auth, prefix, feature, requirement.json()["latest_revision_id"]
    )

    class Incorrect(FixtureDesigner):
        def analyze(self, requirement):
            return RequirementAssessment(questions=[], criteria=[])

        def generate(self, requirement, analysis):
            model = super().generate(requirement, analysis)
            model.cases[0].source_quote = "A statement absent from the requirement."
            return model

    assert GenerationWorker(client.app.state.sessions, Incorrect()).tick()
    workflow = client.get(queued.headers["Location"], headers=auth("viewer")).json()
    assert workflow["state"] == "failed" and workflow["error_code"] == "llm_output_ungrounded"
    assert workflow["drafts"] == []
    assert client.get(f"{prefix}/cases", headers=auth("viewer")).json()["items"] == []
