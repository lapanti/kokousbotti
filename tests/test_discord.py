"""Discord REST client: retries, errors without bodies, pagination, forum filtering.

Run: PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from bot import discord as dmod
from bot.discord import Discord, DiscordError

FORUM = "900000000000000002"


class FakeResponse:
    def __init__(self, status: int, body=None, raw: bytes | None = None):
        self.status_code = status
        self.content = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())

    def json(self):
        return json.loads(self.content)


class FakeSession:
    """Replays queued responses and records every request."""

    def __init__(self, *responses: FakeResponse):
        self.headers: dict = {}
        self.queue = list(responses)
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method, url, timeout=None, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.queue.pop(0)


def _client(*responses: FakeResponse) -> tuple[Discord, FakeSession]:
    session = FakeSession(*responses)
    return Discord("tok-secret-value", session=session), session  # type: ignore[arg-type]


class RequestTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(dmod.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_auth_header(self):
        _, session = _client()
        self.assertEqual(session.headers["Authorization"], "Bot tok-secret-value")

    def test_429_waits_retry_after_capped(self):
        client, session = _client(
            FakeResponse(429, {"retry_after": 2.5}),
            FakeResponse(429, {"retry_after": 999}),
            FakeResponse(200, {"id": "1"}),
        )
        self.assertEqual(client.me(), "1")
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2.5, 30])
        self.assertEqual(len(session.calls), 3)

    def test_429_with_non_json_body_waits_one_second(self):
        client, _ = _client(FakeResponse(429, raw=b"<html>"), FakeResponse(200, {"id": "1"}))
        client.me()
        self.sleep.assert_called_once_with(1.0)

    def test_429_with_odd_json_waits_one_second(self):
        client, _ = _client(
            FakeResponse(429, ["x"]), FakeResponse(429, {"retry_after": None}), FakeResponse(200, {"id": "1"})
        )
        client.me()
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [1.0, 1.0])

    def test_429_exhausted(self):
        client, session = _client(*[FakeResponse(429, {"retry_after": 0})] * dmod.MAX_ATTEMPTS)
        with self.assertRaises(DiscordError) as cm:
            client.me()
        self.assertEqual(cm.exception.status, 429)
        self.assertEqual(len(session.calls), dmod.MAX_ATTEMPTS)

    def test_error_carries_status_not_body(self):
        body = {"message": "Salainen testiotsikko", "channel_id": FORUM}
        client, _ = _client(FakeResponse(403, body))
        with self.assertRaises(DiscordError) as cm:
            client.send(FORUM, {"content": "x"})
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(str(cm.exception), "Discord HTTP 403")
        self.assertNotIn(FORUM, repr(cm.exception.args))

    def test_empty_body_is_empty_dict(self):
        client, _ = _client(FakeResponse(204))
        self.assertEqual(client.send(FORUM, {"content": "x"}), "None")


class ListingTest(unittest.TestCase):
    def test_threads_keeps_this_forums_active_and_archived(self):
        active = {
            "threads": [
                {"id": 1, "name": "a", "parent_id": FORUM, "applied_tags": ["5"], "owner_id": 7},
                {"id": 2, "name": "other forum", "parent_id": "1"},
            ]
        }
        archived = {"threads": [{"id": 3, "name": "b", "owner_id": 7}]}
        client, session = _client(FakeResponse(200, active), FakeResponse(200, archived))
        out = client.threads("900000000000000001", FORUM)
        self.assertEqual(
            out,
            [
                {"id": "1", "name": "a", "tags": ["5"], "owner_id": "7", "active": True},
                {"id": "3", "name": "b", "tags": [], "owner_id": "7", "active": False},
            ],
        )
        self.assertEqual(session.calls[1][2]["params"], {"limit": 100})

    def test_messages_page_from_the_starter_and_sort_newest_first(self):
        first = [{"id": str(i)} for i in range(101, 201)]
        client, session = _client(FakeResponse(200, first), FakeResponse(200, [{"id": "250"}]))
        out = client.messages("100")
        self.assertEqual([c[2]["params"]["after"] for c in session.calls], ["100", "200"])
        self.assertEqual(out[0]["id"], "250")
        self.assertEqual(len(out), 101)

    def test_messages_stops_at_max_pages(self):
        page = [{"id": str(i)} for i in range(1, 101)]
        client, session = _client(*[FakeResponse(200, page)] * 3)
        client.messages("0", max_pages=2)
        self.assertEqual(len(session.calls), 2)

    def test_poll_voters_paginate(self):
        full = {"users": [{"id": i} for i in range(1, 101)]}
        client, session = _client(FakeResponse(200, full), FakeResponse(200, {"users": [{"id": 101}]}))
        out = client.poll_voters("10", "20", 2)
        self.assertEqual(len(out), 101)
        self.assertEqual(out[-1], "101")
        self.assertNotIn("after", session.calls[0][2]["params"])
        self.assertEqual(session.calls[1][2]["params"]["after"], 100)
        self.assertTrue(session.calls[0][1].endswith("/channels/10/polls/20/answers/2"))

    def test_create_forum_post(self):
        client, session = _client(FakeResponse(201, {"id": 42}))
        self.assertEqual(client.create_forum_post(FORUM, "n", {"content": "c"}, "5"), "42")
        self.assertEqual(session.calls[0][2]["json"], {"name": "n", "message": {"content": "c"}, "applied_tags": ["5"]})


if __name__ == "__main__":
    unittest.main()
