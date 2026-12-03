"""Attendance poll: the deputy plan (personal and ordered), dedupe of pings, and the follow-up
pass against a fake Discord, including that the public log stays counters-only."""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import re
import types
import unittest
from unittest import mock

from bot import __main__ as botmain
from bot import attendance as at
from tests.test_bot import FakeDiscord

L, R, S = "101", "102", "103"  # council members
V1, V2, V3 = "201", "202", "203"  # ordered deputies on Discord
M, D = "301", "401"  # member with a personal deputy
KH_TAG, KV_TAG = "901", "902"
NOW = datetime.datetime(2026, 12, 3, 10, tzinfo=datetime.UTC)

CFG = json.dumps(
    {
        "municipality": "kirkkonummi",
        "focus": "vihr",
        "guild_id": "1",
        "forum_id": "2",
        "bodies": {
            "kunnanhallitus": {"tag": KH_TAG, "mode": "full", "members": [{"id": M, "deputy": D}]},
            "kunnanvaltuusto": {
                "tag": KV_TAG,
                "mode": "full",
                "members": [L, R, S],
                "deputies": [V1, V2, V3],
                "deputies_off_discord": ["Veera Väisänen"],
            },
        },
    }
)


class OrderedPlanTest(unittest.TestCase):
    def plan(self, absent, declined=()):
        return at.plan_ordered(absent, (V1, V2, V3), set(declined), 1)

    def test_one_absent_first_deputy_possible(self):
        self.assertEqual(self.plan([L]), [(V1, "possible", L)])

    def test_possible_deputy_declines_means_offdiscord_declined(self):
        self.assertEqual(self.plan([L], [V1]), [(V1, "certain", L), (V2, "certain", V1)])

    def test_two_absent_one_certain_one_possible(self):
        self.assertEqual(self.plan([L, R]), [(V1, "certain", R), (V2, "possible", L)])

    def test_certain_deputy_declines_passes_seat_on(self):
        self.assertEqual(self.plan([L, R], [V1]), [(V1, "certain", R), (V2, "certain", V1), (V3, "possible", L)])

    def test_none_absent(self):
        self.assertEqual(self.plan([]), [])

    def test_no_offdiscord(self):
        self.assertEqual(at.plan_ordered([L], (V1, V2), set(), 0), [(V1, "certain", L)])


class PingTest(unittest.TestCase):
    def test_personal(self):
        self.assertEqual(at.plan_personal([M, "999"], {M: D}), [(D, "certain", M)])

    def test_todo_skips_sent_and_upgrades_possible(self):
        plan = [(V1, "certain", R), (V2, "possible", L)]
        self.assertEqual(at.todo(plan, {(V1, "possible")}), [(V1, "certain", R), (V2, "possible", L)])
        self.assertEqual(at.todo(plan, {(V1, "certain"), (V2, "possible")}), [])
        self.assertEqual(at.todo([(V2, "possible", L)], {(V2, "certain")}), [])

    def test_message_notifies_deputy_only_and_replies_to_poll(self):
        msg = at.ping_message(D, "certain", M, "555", ())
        self.assertEqual(
            msg["content"], f"<@{D}>, <@{M}> ei pääse kokoukseen. Pääsetkö sinä? Vastaa yllä olevaan kyselyyn."
        )
        self.assertEqual(msg["allowed_mentions"], {"parse": [], "users": [D], "replied_user": False})
        self.assertEqual(msg["message_reference"]["message_id"], "555")
        possible = at.ping_message(V1, "possible", L, "555", ("Veera Väisänen",))["content"]
        self.assertIn("Kutsu menee ensin: Veera Väisänen. Jos hän ei pääse", possible)

    def test_sent_pings_read_back(self):
        bot = "7"
        msgs = [
            {
                "author": {"id": bot},
                "message_reference": {"message_id": "555"},
                "content": at.ping_message(V1, "possible", L, "555", ("X",))["content"],
            },
            {
                "author": {"id": bot},
                "message_reference": {"message_id": "555"},
                "content": at.ping_message(D, "certain", M, "555", ())["content"],
            },
            {"author": {"id": "8"}, "message_reference": {"message_id": "555"}, "content": f"<@{V2}>"},
        ]
        self.assertEqual(at.sent_pings(msgs, bot, "555"), {(V1, "possible"), (D, "certain")})


class PollTest(unittest.TestCase):
    def test_hours_until_noon_on_meeting_day(self):
        self.assertEqual(at.poll_hours("2026-12-08", NOW), 5 * 24)  # 12:00 EET = 10:00 UTC
        self.assertEqual(at.poll_hours("2026-11-01", NOW), 1)
        self.assertEqual(at.poll_hours("2027-06-01", NOW), at.POLL_HOURS_MAX)

    def test_payload(self):
        p = at.poll_message("2026-12-08", NOW)["poll"]
        self.assertEqual(p["question"]["text"], "Varsinaiset jäsenet: pääsettekö kokoukseen?")
        self.assertEqual(
            [(a["poll_media"]["emoji"]["name"], a["poll_media"]["text"]) for a in p["answers"]],
            [("👍", "Pääsen"), ("😢", "En pääse")],
        )

    def test_name_date(self):
        self.assertEqual(at.name_date("Kunnanvaltuuston kokous 7.12.2026"), "2026-12-07")
        self.assertIsNone(at.name_date("Hallitus 30.11."))


def _poll_msg(mid, bot=FakeDiscord.BOT):
    return {
        "id": mid,
        "author": {"id": bot},
        "poll": {
            "question": {"text": at.QUESTION},
            "expiry": "2026-12-08T10:00:00Z",
            "answers": [
                {"answer_id": 1, "poll_media": {"text": at.YES}},
                {"answer_id": 2, "poll_media": {"text": at.NO}},
            ],
        },
    }


def _thread(tid, name, tag, owner=FakeDiscord.BOT):
    return {"id": tid, "name": name, "tags": [tag], "owner_id": owner, "active": True}


def _polls(discord):
    out = io.StringIO()
    with (
        mock.patch.dict("os.environ", {"BOT_CONFIG": CFG, "DISCORD_BOT_TOKEN": "tok", "CI": "true"}),
        mock.patch.object(botmain, "_now", return_value=NOW),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(out),
    ):
        code = botmain.polls(types.SimpleNamespace(dry_run=False, config=None), discord=discord)
    return code, out.getvalue()


class FollowUpTest(unittest.TestCase):
    def test_pings_and_does_not_repeat(self):
        threads = [
            _thread("t1", "Kunnanhallituksen kokous 8.12.2026", KH_TAG),
            _thread("t2", "Kunnanvaltuuston kokous 7.12.2026", KV_TAG),
            _thread("t3", "Hallitus 9.12.", KH_TAG, owner="someone"),  # hand-made: ignored
            _thread("t4", "Kunnanhallituksen kokous 10.12.2026", KH_TAG),
        ]  # no poll yet
        msgs = {"t1": [_poll_msg("p1")], "t2": [_poll_msg("p2")], "t3": [], "t4": []}
        voters = {("t1", "p1", 2): [M, "555"], ("t2", "p2", 2): [L, R, V1]}
        discord = FakeDiscord(threads=threads, messages=msgs, voters=voters)
        code, log = _polls(discord)
        self.assertEqual(code, 0)
        replies = [(c, b["content"].split(",")[0]) for c, b in discord.sent if "content" in b]
        self.assertEqual(replies, [("t1", f"<@{D}>"), ("t2", f"<@{V1}>"), ("t2", f"<@{V2}>"), ("t2", f"<@{V3}>")])
        self.assertEqual([c for c, b in discord.sent if "poll" in b], ["t4"])
        self.assertEqual(log.strip(), "kyselyt=1 varapingit=4 virheita=0")
        self.assertIsNone(re.search(r"\d{3,}", log))

        # The replies are now in the threads: a second pass sends nothing new.
        for c, b in discord.sent:
            discord.messages_.setdefault(c, []).insert(
                0, {"author": {"id": FakeDiscord.BOT}, **b, **({"id": "pX"} if "poll" in b else {})}
            )
        if "t4" in discord.messages_:
            discord.messages_["t4"][0].update(_poll_msg("p4"))
        discord.sent.clear()
        _, log = _polls(discord)
        self.assertEqual(discord.sent, [])
        self.assertEqual(log.strip(), "kyselyt=0 varapingit=0 virheita=0")


class ThreadScopeTest(unittest.TestCase):
    def test_archived_future_thread_pinged_past_meeting_skipped(self):
        archived = {**_thread("t5", "Kunnanhallituksen kokous 8.12.2026", KH_TAG), "active": False}
        past = _thread("t6", "Kunnanhallituksen kokous 2.12.2026", KH_TAG)
        discord = FakeDiscord(
            threads=[archived, past],
            messages={"t5": [_poll_msg("p5")], "t6": [_poll_msg("p6")]},
            voters={("t5", "p5", 2): [M], ("t6", "p6", 2): [M]},
        )
        _, log = _polls(discord)
        self.assertEqual([c for c, _ in discord.sent], ["t5"])
        self.assertEqual(log.strip(), "kyselyt=0 varapingit=1 virheita=0")


class MessagesTest(unittest.TestCase):
    def test_reads_whole_thread_from_start(self):
        from bot.discord import Discord

        msgs = [{"id": str(1000 + i)} for i in range(1, 251)]  # 250 after the starter (id 1000)
        calls = []

        def fake_request(method, path, params=None, **kw):
            calls.append(params["after"])
            after = int(params["after"])
            return sorted([m for m in msgs if int(m["id"]) > after], key=lambda m: int(m["id"]))[:100]

        d = Discord("tok")
        with mock.patch.object(d, "_request", fake_request):
            out = d.messages("1000")
        self.assertEqual(len(out), 250)
        self.assertEqual(out[0]["id"], "1250")  # newest first
        self.assertEqual(calls, ["1000", "1100", "1200"])


if __name__ == "__main__":
    unittest.main()
