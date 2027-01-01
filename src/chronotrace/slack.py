"""Read messages from a Slack workspace.

Only public channels that the app was added to are read. Nothing here can post or change anything.
"""

import html
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from chronotrace.errors import ChronoTraceError

PAGE_SIZE = 200
MAX_TRIES = 5
# Messages people wrote. Every other subtype is a notice, such as "has joined the channel".
WRITTEN = {None, "bot_message", "file_share", "me_message", "thread_broadcast"}
HELP = {
    "invalid_auth": "Slack rejected the token. Copy the Bot User OAuth Token into .env again.",
    "not_authed": "Slack got no token. Set SLACK_BOT_TOKEN in .env.",
    "token_revoked": "The Slack token was revoked. Reinstall the app and copy the new token.",
    "account_inactive": "The Slack app was removed. Reinstall it and copy the new token.",
}


@dataclass(frozen=True)
class SlackData:
    """The same shape as a Slack export: users, and messages by channel name."""

    users: list[dict]
    channels: dict[str, list[dict]]
    not_joined: int = 0


def plain_text(text: str, names: dict[str, str]) -> str:
    """Turn Slack's markup into what a reader sees: names, channel names and links."""

    def readable(match: re.Match) -> str:
        target, _, label = match[1].partition("|")
        if target.startswith("@"):
            return "@" + (names.get(target[1:]) or label or "someone")
        if target.startswith("#"):
            return "#" + (label or "channel")
        if target.startswith("!"):
            return label or "@" + target[1:].split("^")[0]
        target = target.removeprefix("mailto:")
        return f"{label} ({target})" if label and label not in target else target

    return html.unescape(re.sub(r"<([^<>]+)>", readable, text))


class Slack:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None):
        if not token:
            raise ChronoTraceError("SLACK_BOT_TOKEN is not set in .env.")
        self._client = httpx.Client(
            base_url="https://slack.com/api/",
            headers={"Authorization": f"Bearer {token}", "User-Agent": "chronotrace"},
            timeout=30,
            transport=transport,
        )

    def __enter__(self) -> "Slack":
        return self

    def __exit__(self, *_exc) -> None:
        self._client.close()

    def _call(self, method: str, **params) -> dict:
        for attempt in range(1, MAX_TRIES + 1):
            last = attempt == MAX_TRIES
            try:
                response = self._client.get(method, params=params)
            except httpx.HTTPError as exc:
                if last:
                    raise ChronoTraceError(f"Cannot reach Slack ({type(exc).__name__}).") from exc
                time.sleep(attempt)
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if last:
                    raise ChronoTraceError("Slack is busy. Try again in a few minutes.")
                wait = response.headers.get("Retry-After", "")
                time.sleep(min(int(wait), 60) if wait.isdigit() else 2 * attempt)
                continue
            break
        try:
            body = response.json()
        except ValueError as exc:
            raise ChronoTraceError("Slack sent an answer that could not be read.") from exc
        if not body.get("ok"):
            error = body.get("error", "unknown error")
            if error == "missing_scope":
                raise ChronoTraceError(
                    f"The Slack app needs the {body.get('needed')} permission. "
                    "Add it under OAuth & Permissions, then reinstall the app."
                )
            raise ChronoTraceError(HELP.get(error, f"Slack answered: {error}"))
        return body

    def _pages(self, method: str, key: str, **params) -> Iterator[dict]:
        cursor = ""
        while True:
            more = {"cursor": cursor} if cursor else {}
            body = self._call(method, limit=PAGE_SIZE, **params, **more)
            yield from body[key]
            cursor = body.get("response_metadata", {}).get("next_cursor", "")
            if not cursor:
                return

    def team(self) -> str:
        return self._call("auth.test")["team"]

    def _messages(self, channel_id: str, oldest: str) -> list[dict]:
        found = {}
        for message in self._pages("conversations.history", "messages", channel=channel_id,
                                   oldest=oldest):  # fmt: skip
            found[message["ts"]] = message
            if message.get("reply_count"):
                # Starts with the message itself, which is already there.
                for reply in self._pages("conversations.replies", "messages", channel=channel_id,
                                         ts=message["ts"]):  # fmt: skip
                    found.setdefault(reply["ts"], reply)
        return [found[ts] for ts in sorted(found) if found[ts].get("subtype") in WRITTEN]

    def fetch(
        self, since: datetime | None = None, progress: Callable[[str], None] = lambda message: None
    ) -> SlackData:
        """Everything written in the app's channels, in threads that started after `since`."""
        users = list(self._pages("users.list", "members"))
        names = {user["id"]: display_name(user) for user in users}
        channels = list(self._pages("conversations.list", "channels", types="public_channel"))
        joined = [channel for channel in channels if channel["is_member"]]
        if not joined:
            raise ChronoTraceError(
                "The Slack app is not in any channel. In Slack, open a channel and send "
                "/invite followed by the app's name."
            )
        oldest = str(since.replace(tzinfo=UTC).timestamp()) if since else "0"
        messages = {}
        for channel in joined:
            progress(f"Fetching Slack channel #{channel['name']}...")
            messages[channel["name"]] = [
                message | {"text": plain_text(message.get("text") or "", names)}
                for message in self._messages(channel["id"], oldest)
            ]
        return SlackData(users, messages, len(channels) - len(joined))


def display_name(user: dict) -> str:
    name = user.get("profile", {}).get("real_name") or user.get("name") or ""
    return name.strip() or user["id"]
