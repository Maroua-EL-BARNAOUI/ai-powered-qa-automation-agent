from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO

from openpyxl import Workbook

from qa_agent.application.imports import HEADERS


def case_body(feature, key="CART-QTY-01"):
    return {
        "key": key,
        "feature_id": feature,
        "description": "Accept quantity one",
        "preconditions": "Cart has quantity two.",
        "steps": [{"instruction": "Save quantity one."}],
        "expected_result": "Quantity remains one after reload.",
        "priority": "high",
        "category": "boundary",
    }


def preview(client, author, prefix, body, name="cases.csv"):
    return client.post(f"{prefix}/import-batches", headers=author, files={"file": (name, body)})


def csv_data(*keys):
    header = ",".join(HEADERS)
    rows = "\n".join(
        f'{key},CART,REGRESSION,Garment quantity,One item,"Set quantity to 1.\nReload.",Quantity is 1,high,boundary'
        for key in keys
    )
    return f"{header}\n{rows}\n".encode()


def test_access_tokens_and_project_isolation(api, project):
    client, auth = api
    prefix, feature, _ = project
    assert client.get("/health/ready").status_code == 200
    assert client.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me", headers=auth("author", aud="frontend")).status_code == 401
    expired = datetime.now(UTC) - timedelta(seconds=1)
    assert client.get("/api/v1/me", headers=auth("author", exp=expired)).status_code == 401
    assert client.get("/api/v1/me", headers=auth("author", token_use="id")).status_code == 401
    hidden = client.get(f"{prefix}/cases", headers=auth("outsider"))
    assert hidden.status_code == 404
    assert hidden.headers["X-Request-ID"] == hidden.json()["request_id"]
    assert (
        client.post(f"{prefix}/cases", headers=auth("viewer"), json=case_body(feature)).status_code
        == 403
    )
    second = client.post(
        "/api/v1/projects", headers=auth("operator"), json={"slug": "other", "name": "Other"}
    )
    other_prefix = second.headers["Location"]
    mixed = client.post(f"{other_prefix}/cases", headers=auth("operator"), json=case_body(feature))
    assert mixed.status_code == 404
    specification = client.get("/openapi.json").json()
    assert "HTTPBearer" in specification["components"]["securitySchemes"]
    assert "/api/v1/projects/{project_id}/cases" in specification["paths"]
    validation = specification["paths"]["/api/v1/projects/{project_id}/cases"]["post"]["responses"][
        "422"
    ]
    assert "application/problem+json" in validation["content"]


def test_upload_limits(api, project):
    client, auth = api
    prefix, _, _ = project
    author = auth("author")
    too_large = preview(client, author, prefix, b" " * (5 * 1024 * 1024 + 1))
    assert too_large.status_code == 413
    request_too_large = preview(client, author, prefix, b" " * (6 * 1024 * 1024))
    assert request_too_large.status_code == 413
    assert request_too_large.json()["code"] == "upload_too_large"


def test_case_versions_and_review_authorization(api, project):
    client, auth = api
    prefix, feature, suite = project
    body = case_body(feature)
    created = client.post(f"{prefix}/cases", headers=auth("author"), json=body)
    assert created.status_code == 201, created.text
    case_url = created.headers["Location"]
    old_revision = created.json()["latest_revision_id"]
    case_id = created.json()["id"]
    assert (
        client.put(f"{prefix}/suites/{suite}/cases/{case_id}", headers=auth("author")).status_code
        == 204
    )
    assert (
        len(client.get(f"{prefix}/cases?suite_id={suite}", headers=auth("viewer")).json()["items"])
        == 1
    )
    review = client.post(
        f"{prefix}/reviews",
        headers=auth("author"),
        json={"target_type": "case_revision", "target_id": old_revision},
    )
    assert review.status_code == 201, review.text
    url = review.headers["Location"]
    etag = review.headers["ETag"]
    assert (
        client.patch(
            url, headers={**auth("author"), "If-Match": etag}, json={"decision": "approve"}
        ).status_code
        == 403
    )
    approved = client.patch(
        url, headers={**auth("reviewer"), "If-Match": etag}, json={"decision": "approve"}
    )
    assert approved.json()["state"] == "approved", approved.text
    edit = {**body, "description": "New behavior"}
    del edit["key"]
    stale = client.post(
        f"{case_url}/revisions",
        headers={**auth("author"), "If-Match": created.headers["ETag"]},
        json=edit,
    )
    assert stale.status_code == 412
    current = client.get(case_url, headers=auth("author"))
    changed = client.post(
        f"{case_url}/revisions",
        headers={**auth("author"), "If-Match": current.headers["ETag"]},
        json=edit,
    )
    assert changed.status_code == 201, changed.text
    summary = client.get(case_url, headers=auth("viewer")).json()
    assert summary["latest_revision_id"] != summary["approved_revision_id"] == old_revision
    history = client.get(f"{case_url}/revisions", headers=auth("viewer")).json()["items"]
    assert [row["revision_number"] for row in history] == [1, 2]
    assert history[0]["description"] == body["description"]


def test_import_csv_preview_and_replay(api, project):
    client, auth = api
    prefix, _, _ = project
    author = auth("author")
    uploaded = preview(client, author, prefix, csv_data("CART-01", "CART-02"))
    assert uploaded.status_code == 201, uploaded.text
    url = uploaded.headers["Location"]
    assert uploaded.json()["state"] == "valid"
    assert client.get(url, headers=auth("reviewer")).status_code == 404
    assert not client.get(f"{prefix}/cases", headers=author).json()["items"]
    first = client.get(f"{url}/rows?limit=1", headers=author).json()
    assert first["items"][0]["draft"]["steps"][1]["instruction"] == "Reload."
    second = client.get(
        f"{url}/rows", headers=author, params={"cursor": first["next_cursor"]}
    ).json()
    assert second["items"][0]["row_number"] == 3
    assert (
        client.get(
            f"{prefix}/cases", headers=author, params={"cursor": first["next_cursor"]}
        ).status_code
        == 400
    )
    headers = {**author, "Idempotency-Key": "checkout-import"}
    committed = client.post(f"{url}/commit", headers=headers)
    assert committed.status_code == 200, committed.text
    assert committed.json() == {"created_count": 2, "updated_count": 0}
    assert client.post(f"{url}/commit", headers=headers).json() == committed.json()
    another = preview(client, author, prefix, csv_data("CART-03")).headers["Location"]
    assert (
        client.post(f"{another}/commit", headers=headers).json()["code"] == "idempotency_conflict"
    )
    assert len(client.get(f"{prefix}/cases", headers=author).json()["items"]) == 2


def test_import_rollback_on_stale_later_row(api, project):
    client, auth = api
    prefix, feature, _ = project
    author = auth("author")
    uploaded = preview(client, author, prefix, csv_data("CART-NEW", "CART-RACE"))
    create = client.post(f"{prefix}/cases", headers=author, json=case_body(feature, "CART-RACE"))
    assert create.status_code == 201, create.text
    committed = client.post(
        f"{uploaded.headers['Location']}/commit",
        headers={**author, "Idempotency-Key": "atomic-import"},
    )
    assert committed.status_code == 409, committed.text
    assert committed.json()["code"] == "stale_import_preview"
    cases = client.get(f"{prefix}/cases", headers=author).json()["items"]
    assert [case["key"] for case in cases] == ["CART-RACE"]


def test_excel_import_and_row_errors(api, project):
    client, auth = api
    prefix, _, _ = project
    author = auth("author")

    def workbook(formula):
        book = Workbook()
        sheet = book.active
        sheet.append(HEADERS)
        sheet.append(
            (
                "CART-XLSX",
                "CART",
                None,
                "=1+1" if formula else "Quantity check",
                None,
                "Set quantity to 1.",
                "Quantity is 1.",
                "high",
                "boundary",
            )
        )
        result = BytesIO()
        book.save(result)
        book.close()
        return result.getvalue()

    invalid = preview(client, author, prefix, workbook(True), "cases.xlsx")
    assert invalid.status_code == 201, invalid.text
    invalid_url = invalid.headers["Location"]
    errors = client.get(f"{invalid_url}/rows", headers=author).json()["items"][0]["errors"]
    assert {"field": "row", "code": "formula_cell"} in errors
    assert (
        client.post(
            f"{invalid_url}/commit", headers={**author, "Idempotency-Key": "bad-xlsx"}
        ).status_code
        == 409
    )
    valid = preview(client, author, prefix, workbook(False), "cases.xlsx")
    assert valid.status_code == 201 and valid.json()["state"] == "valid", valid.text
    assert (
        client.post(
            f"{valid.headers['Location']}/commit",
            headers={**author, "Idempotency-Key": "valid-xlsx"},
        ).status_code
        == 200
    )


def test_concurrent_case_key_and_admin_protection(api, project):
    client, auth = api
    prefix, feature, _ = project
    token = auth("author")

    def create(_):
        return client.post(f"{prefix}/cases", headers=token, json=case_body(feature)).status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = sorted(workers.map(create, range(2)))
    assert results == [201, 409]
    operator = auth("operator")
    user = client.get("/api/v1/me", headers=operator).json()["id"]
    assert client.delete(f"{prefix}/members/{user}", headers=operator).status_code == 409
