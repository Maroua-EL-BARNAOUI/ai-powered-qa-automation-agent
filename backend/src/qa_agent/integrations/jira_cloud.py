import re
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from qa_agent.domain.errors import Problem, missing
from qa_agent.domain.jira import IssueSummary, JiraCredential, JiraMapping


@dataclass(frozen=True)
class SubmissionOutcome:
    state: str
    key: str | None = None
    error_code: str | None = None


def jira_url(mapping: JiraMapping, key: str | None = None) -> str:
    root = f"https://{mapping.site}.atlassian.net"
    return f"{root}/browse/{key}" if key else root


def correct_key(mapping, key) -> bool:
    return (
        isinstance(key, str)
        and re.fullmatch(
            rf"{re.escape(mapping.project_key)}-[1-9][0-9]{{0,11}}",
            key,
        )
        is not None
    )


class JiraCloud:
    def __init__(self, sites: dict[str, JiraCredential], http: httpx.Client | None = None):
        self.sites = sites
        self.http = http or httpx.Client(timeout=12, follow_redirects=False, trust_env=False)

    def close(self):
        self.http.close()

    def _request(self, mapping, method, path, **kwargs):
        credential = self.sites.get(mapping.site)
        if credential is None or not credential.token.get_secret_value():
            raise Problem(
                503, "jira_site_unconfigured", "Configure credentials for this Jira site."
            )
        url = jira_url(mapping) + "/rest/api/3" + path
        return self.http.request(
            method,
            url,
            headers={"Accept": "application/json"},
            auth=(credential.email, credential.token.get_secret_value()),
            follow_redirects=False,
            **kwargs,
        )

    @staticmethod
    def _read(response):
        if response.status_code == 404:
            raise missing()
        if response.status_code == 429:
            raise Problem(503, "jira_rate_limited", "Jira rate-limited this request.")
        if response.status_code in {401, 403}:
            raise Problem(
                502, "jira_permission_denied", "Jira rejected the service account permissions."
            )
        if response.status_code != 200:
            raise Problem(502, "jira_unavailable", "Jira did not return a usable response.")
        try:
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Invalid Jira response")
            return payload
        except ValueError as exc:
            raise Problem(
                502, "jira_response_invalid", "Jira returned an unexpected response."
            ) from exc

    def read_issue(self, mapping: JiraMapping, key: str):
        if not correct_key(mapping, key):
            raise missing()
        try:
            response = self._request(
                mapping,
                "GET",
                f"/issue/{key}",
                params={"fields": "project,summary,status,priority,issuetype"},
            )
        except httpx.HTTPError as exc:
            raise Problem(502, "jira_unavailable", "Jira could not be reached.") from exc
        payload = self._read(response)
        try:
            fields = payload["fields"]
            if fields["project"]["key"] != mapping.project_key or not correct_key(
                mapping, payload["key"]
            ):
                raise missing()

            def field_name(name):
                value = fields.get(name) or {}
                return value.get("name")

            return IssueSummary(
                key=payload["key"],
                summary=fields["summary"][:255],
                status=field_name("status"),
                priority=field_name("priority"),
                issue_type=field_name("issuetype"),
                url=jira_url(mapping, payload["key"]),
            )
        except (KeyError, TypeError, AttributeError, ValidationError) as exc:
            raise Problem(
                502, "jira_response_invalid", "Jira returned an unexpected issue format."
            ) from exc

    def check_create_fields(self, mapping):
        # Verify the configured issue type before any create request is sent.
        url = f"/issue/createmeta/{mapping.project_key}/issuetypes/{mapping.issue_type_id}"
        start = 0
        for _ in range(5):
            response = self._request(
                mapping, "GET", url, params={"startAt": start, "maxResults": 50}
            )
            data = self._read(response)
            entries = data.get("fields", data.get("values"))
            if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
                raise Problem(502, "jira_response_invalid", "Jira create metadata was unavailable.")
            allowed = {"project", "issuetype", "summary", "description", "labels"}
            unsupported = [
                field
                for field in entries
                if field.get("required")
                and not field.get("hasDefaultValue")
                and (field.get("key") or field.get("fieldId")) not in allowed
            ]
            if unsupported:
                raise Problem(
                    422,
                    "jira_required_fields_unsupported",
                    "This Jira issue type requires additional fields.",
                )
            start += len(entries)
            size = data.get("total")
            if data.get("isLast") is True or (isinstance(size, int) and start >= size):
                return
            if not entries:
                break
        raise Problem(
            502, "jira_response_invalid", "Jira create metadata could not be fully checked."
        )

    def submit(self, mapping, fields, *, confirm_dispatch):
        try:
            self.check_create_fields(mapping)
            confirm_dispatch()
        except Problem as exc:
            return SubmissionOutcome("failed", error_code=exc.code)
        except httpx.HTTPError:
            return SubmissionOutcome("failed", error_code="jira_metadata_unavailable")
        try:
            response = self._request(mapping, "POST", "/issue", json={"fields": fields})
        except httpx.HTTPError:
            return SubmissionOutcome("outcome_unknown", error_code="jira_create_unconfirmed")
        except Problem as exc:
            return SubmissionOutcome("failed", error_code=exc.code)
        if response.status_code == 201:
            try:
                key = response.json().get("key")
                if correct_key(mapping, key):
                    return SubmissionOutcome("created", key=key)
            except (ValueError, AttributeError):
                pass
            return SubmissionOutcome("outcome_unknown", error_code="jira_create_unconfirmed")
        if response.status_code in {400, 401, 403, 404, 422, 429}:
            return SubmissionOutcome(
                "failed",
                error_code="jira_rate_limited"
                if response.status_code == 429
                else "jira_create_rejected",
            )
        return SubmissionOutcome("outcome_unknown", error_code="jira_create_unconfirmed")

    def reconcile(self, mapping, label):
        if re.fullmatch(r"qa-submission-[a-f0-9]{32}", label) is None:
            raise Problem(
                409, "jira_correlation_invalid", "The stored submission identifier is invalid."
            )
        try:
            payload = {
                "jql": f'project = "{mapping.project_key}" AND labels = "{label}"',
                "fields": ["project", "labels"],
                "maxResults": 2,
            }
            response = self._request(mapping, "POST", "/search/jql", json=payload)
        except httpx.HTTPError as exc:
            raise Problem(502, "jira_unavailable", "Jira could not be reached.") from exc
        data = self._read(response)
        try:
            issues = data["issues"]
            if len(issues) != 1 or data.get("nextPageToken"):
                return None
            issue = issues[0]
            if (
                issue["fields"]["project"]["key"] == mapping.project_key
                and label in issue["fields"]["labels"]
                and correct_key(mapping, issue["key"])
            ):
                return issue["key"]
            return None
        except (TypeError, KeyError) as exc:
            raise Problem(
                502, "jira_response_invalid", "Jira search returned unexpected fields."
            ) from exc
