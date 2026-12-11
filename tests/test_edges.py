"""Edge paths the scenario tests do not reach: refusals and errors of each command, malformed
input, and the boundaries of the render budget, the poll and the config."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from kuntapaatokset import config as kconfig

from bot import __main__ as botmain
from bot import attendance as at
from bot import log, render
from bot.brief import analyze_meeting
from bot.config import ConfigError, from_env, parse
from bot.discord import DiscordError
from bot.related import build_index
from tests import fixture  # tests read tests/fixtures/data, never data/
from tests.test_attendance import CFG as POLL_CFG
from tests.test_attendance import KH_TAG, NOW, _poll_msg, _thread
from tests.test_bot import CFG, MEMBER, FakeDiscord
from tests.test_brief import FakeFetcher
from tests.test_discord import FakeResponse
from tests.test_discord import _client as discord_client


def _call(fn, env: dict, args, **kwargs) -> tuple[int, str]:
    out = io.StringIO()
    with (
        mock.patch.dict("os.environ", env, clear=True),
        mock.patch.object(botmain, "_now", return_value=NOW),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(out),
    ):
        code = fn(args, **kwargs)
    return code, out.getvalue()


class CommandErrorTest(unittest.TestCase):
    def test_run_forum_read_error(self):
        class Forbidden(FakeDiscord):
            def threads(self, guild_id, forum_id):
                raise DiscordError(403)

        args = types.SimpleNamespace(dry_run=False, config=None, meeting="9100", since=None)
        self.assertEqual(
            _call(botmain.run, {"BOT_CONFIG": CFG}, args, discord=Forbidden()), (1, "virhe=DiscordError status=403\n")
        )

    def test_tags_api_error(self):
        class Forbidden(FakeDiscord):
            def forum_tags(self, forum_id):
                raise DiscordError(404)

        args = types.SimpleNamespace(config=None)
        self.assertEqual(
            _call(botmain.tags, {"BOT_CONFIG": CFG}, args, discord=Forbidden()), (1, "virhe=DiscordError status=404\n")
        )


class PollsDryRunTest(unittest.TestCase):
    def test_prints_what_it_would_send(self):
        threads = [
            _thread("t1", "Kunnanhallituksen kokous 8.12.2026", KH_TAG),
            _thread("t2", "Kunnanhallituksen kokous 9.12.2026", KH_TAG),
        ]
        discord = FakeDiscord(
            threads=threads, messages={"t1": [], "t2": [_poll_msg("p2")]}, voters={("t2", "p2", 2): ["301"]}
        )
        args = types.SimpleNamespace(dry_run=True, config=None)
        code, text = _call(botmain.polls, {"BOT_CONFIG": POLL_CFG}, args, discord=discord)
        self.assertEqual(code, 0)
        self.assertEqual(discord.sent, [])
        lines = text.splitlines()
        self.assertEqual(json.loads(lines[0]), {"thread": "Kunnanhallituksen kokous 8.12.2026", "poll": True})
        self.assertTrue(json.loads(lines[1])["reply"]["content"].startswith("<@401>"))
        self.assertEqual(lines[2], "kyselyt=1 varapingit=1 virheita=0")

    def test_closed_poll_is_left_alone(self):
        closed = _poll_msg("p1")
        closed["poll"]["expiry"] = "2026-12-01T10:00:00Z"  # before NOW
        discord = FakeDiscord(
            threads=[_thread("t1", "Kunnanhallituksen kokous 8.12.2026", KH_TAG)],
            messages={"t1": [closed]},
            voters={("t1", "p1", 2): ["301"]},
        )
        args = types.SimpleNamespace(dry_run=False, config=None)
        self.assertEqual(
            _call(botmain.polls, {"BOT_CONFIG": POLL_CFG}, args, discord=discord),
            (0, "kyselyt=0 varapingit=0 virheita=0\n"),
        )
        self.assertEqual(discord.sent, [])


class AttendanceEdgeTest(unittest.TestCase):
    def test_impossible_date_in_name(self):
        self.assertIsNone(at.name_date("Kunnanhallituksen kokous 31.2.2026"))

    def test_poll_without_expiry_is_open(self):
        self.assertTrue(at.poll_open({"poll": {}}, NOW))

    def test_poll_without_no_answer(self):
        self.assertIsNone(at.no_answer_id({"poll": {"answers": [{"answer_id": 1, "poll_media": {"text": at.YES}}]}}))


class ConfigEdgeTest(unittest.TestCase):
    def test_member_ids_must_be_numeric(self):
        raw = json.loads(CFG)
        raw["bodies"]["kunnanhallitus"]["members"] = [{"id": MEMBER, "deputy": "Maija"}]
        with self.assertRaises(ConfigError):
            parse(json.dumps(raw))

    def test_from_file_and_unset_env(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            fh.write(CFG)
        self.addCleanup(os.unlink, fh.name)
        self.assertEqual(from_env(fh.name).forum_id, "900000000000000002")
        with mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(ConfigError):
            from_env(None)


class BriefEdgeTest(unittest.TestCase):
    def setUp(self):
        self.muni = kconfig.load("kirkkonummi")
        self.idx = build_index(self.muni)
        self.meeting = json.loads(
            (fixture.FIXTURE_DATA / "kirkkonummi" / "meetings" / "kunnanhallitus" / "9100.json").read_text(
                encoding="utf-8"
            )
        )

    def test_same_case_initiative(self):
        brief = analyze_meeting(self.muni, self.meeting, "kunnanhallitus", idx=self.idx, focus="vihr")
        self.assertEqual(
            [(i["ref"], i["party"], i["match"]) for i in brief["initiatives"]], [("3/2026", "vihr", "case_no")]
        )
        self.assertEqual(brief["alignment"]["roll_calls"], 1)

    def test_before_any_term_has_no_term_history(self):
        old = {**self.meeting, "date": "1990-01-07"}
        brief = analyze_meeting(self.muni, old, "kunnanhallitus", idx=self.idx, focus="vihr")
        self.assertIsNone(brief["term"])
        self.assertEqual(brief["alignment"]["roll_calls"], 0)

    def test_nonpublic_row_reaches_the_post(self):
        first = self.meeting["items"][0]["id"]
        row = {"number": "99", "after": first, "title": "Kuvitteellinen hankinta", "ground": "Laki X (1/2000)"}
        meeting = {**self.meeting, "nonpublic_items": [row]}
        brief = analyze_meeting(self.muni, meeting, "kunnanhallitus", idx=self.idx, focus="vihr")
        self.assertEqual([i["id"] for i in brief["items"]][:2], [first, f"nonpublic-{first}-0"])
        desc = render.full_message(brief, ())["embeds"][0]["description"].splitlines()
        self.assertEqual(desc[1], f"{render.SECRET_MARK} Kuvitteellinen hankinta *(salassa pidettävä)*")

    def test_focus_party_absent_from_the_vote(self):
        brief = analyze_meeting(self.muni, self.meeting, "kunnanhallitus", idx=self.idx, focus="kd")
        self.assertEqual(brief["alignment"]["rows"], [])  # no side to compare against


class RenderEdgeTest(unittest.TestCase):
    def test_small_formats(self):
        self.assertEqual(render.fi_date(None), "?")
        self.assertEqual(render.eur(125_000.4), "125 000 €")
        self.assertEqual(render._link("x", None), "x")

    def test_truncation_counts_astral_characters(self):
        items = [{"id": "1", "ordinal": "1", "title": "🔸" * 40, "routine": True}]
        for budget in (5, 6, 11):
            text = render.fit(items, budget)
            self.assertLessEqual(render._size(text), budget, budget)
            self.assertTrue(text.endswith("…"))


class DiscordEdgeTest(unittest.TestCase):
    def test_empty_page_ends_messages(self):
        client, session = discord_client(FakeResponse(200, []))
        self.assertEqual(client.messages("1"), [])
        self.assertEqual(len(session.calls), 1)

    def test_forum_tags(self):
        client, _ = discord_client(
            FakeResponse(200, {"available_tags": [{"id": "5", "name": "Hallitus", "emoji_id": None}]})
        )
        self.assertEqual(client.forum_tags("2"), [{"id": "5", "name": "Hallitus"}])


class LineCountTest(unittest.TestCase):
    def test_is_a_writable_text_sink(self):
        sink = log.LineCount()
        self.assertTrue(sink.writable())
        self.assertEqual(sink.write("a\n"), 2)


class UpcomingEdgeTest(unittest.TestCase):
    def test_past_meeting_on_disk_ends_the_body(self):
        from bot import upcoming

        class Engine:
            def body_page(self, muni, fetcher, body_id):
                return {"body": "Kunnanhallitus", "meeting_ids": ["9001", "9100"]}

        muni = kconfig.load("kirkkonummi")
        with mock.patch.object(upcoming, "engine_for", return_value=Engine()):
            found = upcoming.upcoming_meetings(muni, FakeFetcher(), "2026-09-15", body_ids=["2"])
        self.assertEqual(found, [])  # 9001 (1.9.) is past and listed first: nothing after it


if __name__ == "__main__":
    unittest.main()
