import chromadb
from chromadb.config import Settings as ChromaSettings
from test_execution_api import environment, prepare, queue

from qa_agent.application.analysis_worker import AnalysisWorker
from qa_agent.application.generation_worker import GenerationWorker
from qa_agent.domain.knowledge import AnalysisDraft
from qa_agent.domain.requirements import GeneratedCases, RequirementAssessment
from qa_agent.integrations.vector_index import VectorIndex


def index_for(tmp_path):
    return VectorIndex(
        chromadb.PersistentClient(
            path=str(tmp_path / "chromadb"),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
    )


def add_document(client, auth, prefix, text, *, title="Cart requirements"):
    response = client.post(
        f"{prefix}/knowledge-sources",
        headers=auth("operator"),
        json={"kind": "document", "title": title, "content": text},
    )
    assert response.status_code == 202, response.text
    return response


def test_project_vector_retrieval_sources_are_cited_and_scoped(api, project, tmp_path):
    client, auth = api
    prefix, feature, _ = project
    vector_index = index_for(tmp_path)
    worker = AnalysisWorker(
        client.app.state.sessions, client.app.state.settings, index=vector_index
    )
    quote = "The cart quantity must stay at its previous value when inventory is insufficient."
    doc = add_document(client, auth, prefix, f"# Cart quantity inventory\n{quote}")
    another = client.post(
        "/api/v1/projects",
        headers=auth("operator"),
        json={"slug": "unrelated-cart", "name": "Private cart"},
    )
    add_document(
        client,
        auth,
        another.headers["Location"],
        f"# Cart quantity inventory\n{quote} Proprietary other project marker.",
    )
    assert worker.tick() and worker.tick()
    assert client.get(doc.headers["Location"], headers=auth("viewer")).json()["active_version"] == 1
    requirement = client.post(
        f"{prefix}/requirements",
        headers=auth("author"),
        json={
            "key": "REQ-KB-CART",
            "title": "Cart quantity",
            "text": "Validate the cart quantity against inventory before saving.",
        },
    )
    assert requirement.status_code == 201, requirement.text
    generation = client.post(
        f"{prefix}/generations",
        headers={
            **auth("author"),
            "Idempotency-Key": "rag-cart",
        },
        json={
            "requirement_revision_id": requirement.json()["latest_revision_id"],
            "feature_id": feature,
        },
    )
    assert generation.status_code == 202, generation.text

    class Designer:
        model_id = "rag-test-fixture"

        def analyze(self, requirements):
            sources = requirements["knowledge_context"]
            assert len(sources) == 1
            assert sources[0]["source_id"] == doc.json()["id"]
            assert "Proprietary other project marker" not in sources[0]["excerpt"]
            return RequirementAssessment.model_validate(
                {
                    "criteria": [{"description": "Validate inventory", "source_quote": quote}],
                    "questions": [],
                }
            )

        def generate(self, requirements, _assessment):
            assert len(requirements["knowledge_context"]) == 1
            return GeneratedCases.model_validate(
                {
                    "cases": [
                        {
                            "description": "Reject a quantity above available stock",
                            "preconditions": "Use a seeded cart with insufficient stock.",
                            "steps": [{"instruction": "Propose a quantity above inventory."}],
                            "expected_result": "The last saved quantity remains visible.",
                            "priority": "high",
                            "category": "negative",
                            "source_quote": quote,
                            "criterion_keys": [],
                        }
                    ]
                }
            )

    assert GenerationWorker(client.app.state.sessions, Designer(), index=vector_index).tick()
    status = client.get(generation.headers["Location"], headers=auth("viewer")).json()
    assert status["state"] == "awaiting_review", status
    citations = status["analyses"][0]["citations"]
    assert len(citations) == 1 and citations[0]["excerpt"] == quote
    draft = status["drafts"][0]
    url = f"{prefix}/cases/{draft['case_id']}/revisions/{draft['case_revision_id']}/citations"
    assert client.get(url, headers=auth("viewer")).json()["items"] == citations
    evidence = citations[0]["id"]
    assert (
        client.get(
            f"{another.headers['Location']}/knowledge-chunks/{evidence}", headers=auth("operator")
        ).status_code
        == 404
    )
    retirement = client.post(f"{doc.headers['Location']}/retire", headers=auth("operator"))
    assert retirement.json()["retired"]
    assert client.get(url, headers=auth("viewer")).json()["items"] == citations


def test_recorded_browser_failure_has_evidence_and_html_pdf_exports(api, project, demo, tmp_path):
    client, auth = api
    prefix = project[0]
    settings = client.app.state.settings
    vector_index = index_for(tmp_path)
    doc = add_document(
        client,
        auth,
        prefix,
        "# Cart quantity\nA cart quantity is saved only when the shopper saves the cart.",
    )
    index_worker = AnalysisWorker(client.app.state.sessions, settings, index=vector_index)
    assert index_worker.tick()
    assert client.get(doc.headers["Location"], headers=auth("viewer")).json()["active_version"] == 1

    env = environment(api, project).json()["id"]
    failing = prepare(api, project, key="CART-PDF", expected="4")
    queued = queue(api, project, env, [failing])
    assert queued.status_code == 202, queued.text
    assert demo.work_once()
    run = queued.headers["Location"]
    item = client.get(f"{run}/items", headers=auth("viewer")).json()["items"][0]
    assert item["status"] == "failed"
    attempt_url = f"{prefix}/attempts/{item['attempt_id']}"
    provided = client.post(
        f"{attempt_url}/logs",
        headers=auth("author"),
        json={
            "source": "Fixture audit example",
            "request_ref": "demo-cart-01",
            "text": "Fixture request completed. api_key=fixture-placeholder-secret",
        },
    )
    assert provided.status_code == 201, provided.text
    logs = client.get(f"{attempt_url}/logs", headers=auth("viewer")).json()["items"]
    assert "[redacted]" in logs[0]["text"] and "placeholder-secret" not in logs[0]["text"]

    class Analyzer:
        def _parse(self, _prompt, data, schema):
            assert schema is AnalysisDraft
            known = data["knowledge_context"][0]
            assert known["source_id"] == doc.json()["id"]
            return AnalysisDraft(
                category="undetermined",
                rationale="The saved cart value disagreed with the expected browser assertion.",
                verification="Read the saved quantity rule and compare the current binding.",
                evidence_ids=[
                    data["observations"][0]["id"],
                    next(
                        x["id"]
                        for x in data["observations"]
                        if x["kind"] == "submitted_application_log"
                    ),
                ],
                citation_ids=[known["id"]],
            )

    worker = AnalysisWorker(
        client.app.state.sessions, settings, index=vector_index, designer=Analyzer()
    )
    assert worker.tick()
    findings = client.get(f"{attempt_url}/analyses", headers=auth("viewer")).json()["items"]
    assert len(findings) == 1 and findings[0]["result"]["category"] == "undetermined"
    assert findings[0]["citations"][0]["source_id"] == doc.json()["id"]
    assert any(x.startswith("log:") for x in findings[0]["result"]["evidence_ids"])
    reports = client.get(f"{run}/reports", headers=auth("viewer")).json()["items"]
    assert len(reports) == 1 and reports[0]["snapshot"]["summary"]["counts"]["failed"] == 1
    report_url = f"{prefix}/reports/{reports[0]['id']}"
    for format_ in ("html", "pdf"):
        queued_export = client.post(
            f"{report_url}/exports",
            headers={**auth("reviewer"), "Idempotency-Key": f"export-{format_}"},
            json={"format": format_},
        )
        assert queued_export.status_code == 202, queued_export.text
        assert worker.tick()
        ready = client.get(queued_export.headers["Location"], headers=auth("viewer")).json()
        assert ready["state"] == "ready", ready
        result = client.get(ready["content_url"], headers=auth("viewer"))
        assert result.status_code == 200 and len(result.content) == ready["byte_size"]
        if format_ == "html":
            assert "QA execution report" in result.text and "CART-PDF" in result.text
            assert "placeholder-secret" not in result.text
        else:
            assert result.content.startswith(b"%PDF-")
        assert client.get(ready["content_url"], headers=auth("outsider")).status_code == 404
