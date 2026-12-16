"""Outbound mirrors: the Notion AI Org Inbox and (critical only) ntfy. One-way; never block work.

Credentials come from the service environment (notify.env); they are never logged or stored."""

import os
from dataclasses import dataclass
from typing import Any

import httpx

from app.db.models import Alert

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"  # databases/{id} endpoints; still supported by Notion
PROPERTIES: dict[str, dict[str, Any]] = {
    "Type": {"select": {}},
    "Severity": {"select": {}},
    "Status": {"select": {}},
    "Role": {"select": {}},
    "Link": {"url": {}},
    "Record": {"rich_text": {}},  # our alert id: lets a retry find a page it already wrote
}


class ChannelError(Exception):
    """`kind` is a short code safe to store (no response bodies, no tokens)."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def ntfy_configured() -> bool:
    return bool(_env("NTFY_URL") and _env("NTFY_TOPIC"))


def _check(r: httpx.Response) -> dict[str, Any]:
    if r.status_code == 429:
        raise ChannelError("rate_limited")
    if r.status_code >= 400:
        raise ChannelError(f"http_{r.status_code}")
    if not r.content:
        return {}
    try:
        body = r.json()
    except ValueError:
        raise ChannelError("bad_response") from None
    if not isinstance(body, dict):
        raise ChannelError("bad_response")
    return body


def link_for(alert: Alert, base_url: str) -> str | None:
    if not base_url.startswith(("https://", "http://")):
        return None
    return base_url.rstrip("/") + alert.link


@dataclass
class NotionInbox:
    token: str
    database_id: str
    founder_user_id: str = ""
    http: httpx.Client | None = None
    _schema_ok: bool = False
    _title_prop: str = "Name"

    @classmethod
    def from_env(cls) -> "NotionInbox | None":
        token, db_id = _env("NOTION_TOKEN"), _env("NOTION_INBOX_DB_ID")
        if not (token and db_id):
            return None
        return cls(token, db_id, _env("NOTION_FOUNDER_USER_ID"))

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        client = self.http or httpx.Client(timeout=10)
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        }
        try:
            r = client.request(method, NOTION_API + path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise ChannelError(f"network_{type(e).__name__}") from None
        finally:
            if self.http is None:
                client.close()
        return _check(r)

    def ensure_schema(self) -> None:
        """Adds the Inbox properties that are missing (once per process)."""
        if self._schema_ok:
            return
        db = self._req("GET", f"/databases/{self.database_id}")
        props: dict[str, Any] = db.get("properties", {})
        self._title_prop = next((n for n, p in props.items() if p.get("type") == "title"), "Name")
        missing = {n: spec for n, spec in PROPERTIES.items() if n not in props}
        if missing:
            self._req("PATCH", f"/databases/{self.database_id}", {"properties": missing})
        if not self.founder_user_id:
            self.founder_user_id = self._find_founder()
        self._schema_ok = True

    def _find_founder(self) -> str:
        """Without NOTION_FOUNDER_USER_ID: the workspace's only person user, if there is one.
        Optional: without the user-information capability pages are written without a mention."""
        try:
            users = self._req("GET", "/users?page_size=100").get("results", [])
        except ChannelError:
            return ""
        people = [
            u.get("id", "") for u in users if isinstance(u, dict) and u.get("type") == "person"
        ]
        return people[0] if len(people) == 1 else ""

    def find_page(self, alert_id: str) -> str | None:
        res = self._req(
            "POST",
            f"/databases/{self.database_id}/query",
            {"filter": {"property": "Record", "rich_text": {"equals": alert_id}}, "page_size": 1},
        )
        pages = res.get("results")
        if not isinstance(pages, list):  # unknown shape: don't guess "no page" and post a duplicate
            raise ChannelError("bad_response")
        if not pages:
            return None
        page_id = pages[0].get("id") if isinstance(pages[0], dict) else None
        if not page_id:  # a match we can't read is not a miss: never post a duplicate
            raise ChannelError("bad_response")
        return str(page_id)

    def write(self, alert: Alert, base_url: str, retry: bool) -> str:
        self.ensure_schema()
        if retry and (existing := self.find_page(alert.id)):
            return existing  # an earlier attempt wrote it but we never recorded that
        props: dict[str, Any] = {
            self._title_prop: {"title": [{"text": {"content": alert.title[:200]}}]},
            "Type": {"select": {"name": alert.kind[:100]}},
            "Severity": {"select": {"name": alert.severity}},
            "Status": {"select": {"name": "Action needed" if alert.action_needed else "FYI"}},
            "Role": {"select": {"name": alert.role[:100]}},
            "Record": {"rich_text": [{"text": {"content": alert.id}}]},
        }
        url = link_for(alert, base_url)
        if url:
            props["Link"] = {"url": url}
        rich: list[dict[str, Any]] = []
        if alert.action_needed and self.founder_user_id:
            rich.append(
                {
                    "type": "mention",
                    "mention": {"type": "user", "user": {"id": self.founder_user_id}},
                }
            )
            rich.append({"type": "text", "text": {"content": " action needed. "}})
        rich.append({"type": "text", "text": {"content": (alert.body or alert.title)[:1900]}})
        children = [{"object": "block", "type": "paragraph", "paragraph": {"rich_text": rich}}]
        page = self._req(
            "POST",
            "/pages",
            {
                "parent": {"database_id": self.database_id},
                "properties": props,
                "children": children,
            },
        )
        page_id = page.get("id")
        if not page_id:  # a 2xx without a page is not a delivery
            raise ChannelError("bad_response")
        return str(page_id)


@dataclass
class Ntfy:
    url: str
    topic: str
    token: str = ""
    http: httpx.Client | None = None

    @classmethod
    def from_env(cls) -> "Ntfy | None":
        if not ntfy_configured():
            return None
        return cls(_env("NTFY_URL").rstrip("/"), _env("NTFY_TOPIC"), _env("NTFY_TOKEN"))

    def write(self, alert: Alert, base_url: str, retry: bool) -> str:
        # S23: the daily digest is routine, and only its numbers (the first paragraph) leave:
        # the model's summary under them may name tasks
        digest = alert.kind == "briefing"
        body = alert.body.split("\n\n")[0] if digest else alert.body
        headers = {
            "Title": alert.title[:200].encode("ascii", "replace").decode(),
            "Priority": "default" if digest and alert.severity == "info" else "urgent",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if url := link_for(alert, base_url):
            headers["Click"] = url
        client = self.http or httpx.Client(timeout=10)
        try:
            r = client.post(
                f"{self.url}/{self.topic}",
                content=(body or alert.title)[:2000],
                headers=headers,
            )
        except httpx.HTTPError as e:
            raise ChannelError(f"network_{type(e).__name__}") from None
        finally:
            if self.http is None:
                client.close()
        return str(_check(r).get("id", "sent"))
