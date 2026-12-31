"""Read tickets from a Jira Server or Data Center site over its REST API.

Only public sites are supported so far. Nothing here can change a ticket.
"""

import time
from collections.abc import Iterable

import httpx

from chronotrace.errors import ChronoTraceError

FIELDS = (
    "summary,description,issuetype,status,resolution,created,resolutiondate,"
    "assignee,reporter,components,issuelinks,parent"
)
PAGE_SIZE = 100
MAX_TRIES = 4


class Jira:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None):
        self._client = httpx.Client(
            base_url=url.rstrip("/") + "/rest/api/2/",
            headers={"User-Agent": "chronotrace"},
            timeout=60,
            transport=transport,
        )

    def __enter__(self) -> "Jira":
        return self

    def __exit__(self, *_exc) -> None:
        self._client.close()

    def _search(self, jql: str, start: int, limit: int, fields: str, strict: bool) -> dict:
        params = {"jql": jql, "startAt": start, "maxResults": limit, "fields": fields}
        if not strict:
            params["validateQuery"] = "false"  # skip unknown keys instead of failing
        for attempt in range(1, MAX_TRIES + 1):
            try:
                response = self._client.get("search", params=params)
            except httpx.HTTPError as exc:
                if attempt < MAX_TRIES:
                    time.sleep(attempt)
                    continue
                raise ChronoTraceError(f"Cannot reach Jira ({type(exc).__name__}).") from exc
            if response.status_code in (429, 502, 503, 504) and attempt < MAX_TRIES:
                wait = response.headers.get("Retry-After", "")
                time.sleep(min(int(wait), 60) if wait.isdigit() else 2 * attempt)
                continue
            break
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200:
            reasons = " ".join(body.get("errorMessages", [])) or "no details given"
            raise ChronoTraceError(f"Jira answered {response.status_code}: {reasons}")
        if "issues" not in body:
            raise ChronoTraceError("That address did not answer like Jira. Check the Jira URL.")
        return body

    def search(self, jql: str, limit: int, fields: str = FIELDS) -> tuple[list[dict], int]:
        """One page of results, and how many there are in total."""
        body = self._search(jql, 0, limit, fields, strict=True)
        return body["issues"], body["total"]

    def fetch_all(self, jql: str) -> list[dict]:
        issues: list[dict] = []
        while True:
            body = self._search(f"{jql} ORDER BY key", len(issues), PAGE_SIZE, FIELDS, True)
            issues += body["issues"]
            if not body["issues"] or len(issues) >= body["total"]:
                return issues

    def fetch_keys(self, keys: Iterable[str]) -> list[dict]:
        """Fetch tickets by key. Keys that do not exist are left out."""
        ordered, issues = sorted(keys), []
        for i in range(0, len(ordered), PAGE_SIZE):
            jql = f"key in ({', '.join(ordered[i : i + PAGE_SIZE])})"
            issues += self._search(jql, 0, PAGE_SIZE, FIELDS, strict=False)["issues"]
        return issues
