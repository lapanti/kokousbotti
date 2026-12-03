# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""Minimal Discord REST client: list a forum's threads, create a forum post.

REST only, no gateway: the bot runs for a minute on a schedule and never listens for events.
Errors carry the HTTP status and nothing else — a Discord error body can echo the message
content, and the Actions log is public.
"""

from __future__ import annotations

import time
from typing import Any

import requests

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/lapanti/kokousbotti, 1.0)"
MAX_ATTEMPTS = 4


def _thread(t: dict, *, active: bool) -> dict:
    return {
        "id": str(t.get("id")),
        "name": t.get("name"),
        "tags": t.get("applied_tags") or [],
        "owner_id": str(t.get("owner_id")),
        "active": active,
    }


class DiscordError(Exception):
    def __init__(self, status: int):
        super().__init__(f"Discord HTTP {status}")
        self.status = status


class Discord:
    def __init__(self, token: str, session: requests.Session | None = None):
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bot {token}",
                "User-Agent": USER_AGENT,
            }
        )

    def _request(self, method: str, path: str, **kwargs) -> Any:  # decoded JSON: a dict or a list
        for _ in range(MAX_ATTEMPTS):
            resp = self._session.request(method, API + path, timeout=30, **kwargs)
            if resp.status_code == 429:
                try:
                    body = resp.json()
                    wait = float(body.get("retry_after", 1)) if isinstance(body, dict) else 1.0
                except (ValueError, TypeError):  # not JSON, or retry_after not a number
                    wait = 1.0
                time.sleep(min(wait, 30))
                continue
            if resp.status_code >= 400:
                raise DiscordError(resp.status_code)
            return resp.json() if resp.content else {}
        raise DiscordError(429)

    def threads(self, guild_id: str, forum_id: str) -> list[dict]:
        """The forum's active threads and its most recent archived ones, as `{name, tags}`.

        Posts are made for meetings dated today or later, so a thread that already covers one
        is at most a few weeks old: the first archived page (100 threads) is enough."""
        out = []
        active = self._request("GET", f"/guilds/{guild_id}/threads/active")
        for t in active.get("threads", []):
            if t.get("parent_id") == forum_id:
                out.append(_thread(t, active=True))
        archived = self._request("GET", f"/channels/{forum_id}/threads/archived/public", params={"limit": 100})
        for t in archived.get("threads", []):
            out.append(_thread(t, active=False))
        return out

    def me(self) -> str:
        """The bot's own user id."""
        return str(self._request("GET", "/users/@me")["id"])

    def messages(self, channel_id: str, max_pages: int = 20) -> list[dict]:
        """A thread's messages after its starter, newest first. Read from the start, so the
        poll (the second message) is found however long the discussion grows."""
        out: list[dict] = []
        after = channel_id  # a forum thread's id is its starter message's id
        for _ in range(max_pages):
            page = self._request("GET", f"/channels/{channel_id}/messages", params={"after": after, "limit": 100})
            if not page:
                break
            out += page
            after = str(max(int(m["id"]) for m in page))
            if len(page) < 100:
                break
        return sorted(out, key=lambda m: int(m["id"]), reverse=True)

    def send(self, channel_id: str, body: dict) -> str:
        """Post a message (`content`, `poll`, `message_reference`, `allowed_mentions`, …)."""
        return str(self._request("POST", f"/channels/{channel_id}/messages", json=body).get("id"))

    def poll_voters(self, channel_id: str, message_id: str, answer_id: int) -> list[str]:
        """User ids that chose `answer_id` in the poll on `message_id`."""
        out, after = [], None
        while True:
            params = {"limit": 100, **({"after": after} if after else {})}
            page = self._request(
                "GET", f"/channels/{channel_id}/polls/{message_id}/answers/{answer_id}", params=params
            ).get("users", [])
            out += [str(u["id"]) for u in page]
            if len(page) < 100:
                return out
            after = page[-1]["id"]

    def forum_tags(self, forum_id: str) -> list[dict]:
        """The forum's available tags as `{id, name}` — for filling in the config locally."""
        channel = self._request("GET", f"/channels/{forum_id}")
        return [{"id": t["id"], "name": t["name"]} for t in channel.get("available_tags", [])]

    def create_forum_post(self, forum_id: str, name: str, message: dict, tag: str) -> str:
        """Create a forum post (a thread with a starter message); returns the thread id."""
        body = {"name": name, "message": message, "applied_tags": [tag]}
        out = self._request("POST", f"/channels/{forum_id}/threads", json=body)
        return str(out.get("id"))
