"""Bot tests: Discord limits, modes, dedupe, missing tags, and that the public log leaks nothing.

Run: PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import re
import types
import unittest
from unittest import mock

from bot import __main__ as botmain
from bot import render
from bot.config import ConfigError, parse
from bot.discord import Discord
from tests import fixture
from tests.test_brief import FakeFetcher

MEMBER = "123456789012345678"
TAG = "223456789012345678"
SECRET_TITLE = "Salainen testiotsikko Masalan hoivakoti"

CFG = json.dumps(
    {
        "municipality": "kirkkonummi",
        "focus": "vihr",
        "guild_id": "900000000000000001",
        "forum_id": "900000000000000002",
        "bodies": {
            "kunnanhallitus": {"tag": TAG, "mode": "full", "members": [MEMBER]},
            "vammaisneuvosto": {"mode": "short"},
        },
    }
)


def _item(n: int, **kw) -> dict:
    base = {
        "id": f"1-{n}",
        "ordinal": str(n),
        "title": f"{SECRET_TITLE} {n} " + "pitkä otsikko " * 5,
        "url": f"https://example.invalid/item/{n}",
        "routine": False,
        "case_no": None,
        "theme": "sote/hyvinvointi",
        "theme_voted": 3,
        "theme_n": 20,
        "contested_heuristic": n % 3 == 0,
        "max_amount": 1_250_000.0 if n % 2 else None,
        "history": [
            {
                "date": "2026-05-01",
                "body": "Kunnanvaltuusto",
                "body_slug": "kunnanvaltuusto",
                "ordinal": "4",
                "title": "x",
                "url": "https://example.invalid/h",
                "doctype": "Pöytäkirja",
                "outcome": "palautettu",
                "match": "case_no",
                "votes": [{"totals": {"jaa": 30, "ei": 20, "tyhja": 1}, "suspect": n == 4}],
            }
        ]
        * 3,
        "dissents": [{"date": "2026-05-01", "body": "Kunnanvaltuusto", "url": "u", "parties": ["vihr"]}],
    }
    base.update(kw)
    return base


def _brief(n_items: int) -> dict:
    items = [_item(1, routine=True, title="Kokouksen laillisuus")] + [_item(i) for i in range(2, n_items + 1)]
    return {
        "meeting": {
            "id": "1",
            "body": "Kunnanhallitus",
            "body_slug": "kunnanhallitus",
            "date": "2026-10-05",
            "doctype": "Esityslista",
            "url": "https://example.invalid/m",
        },
        "items": items,
        "alignment": {
            "focus": "vihr",
            "roll_calls": 29,
            "suspect_excluded": 1,
            "rows": [
                {"party": "vas", "same": 10, "total": 11, "rate": 0.909, "low_n": False},
                {"party": "kd", "same": 1, "total": 2, "rate": 0.5, "low_n": True},
            ],
        },
        "initiatives": [
            {
                "ref": "1/2026",
                "party": "vihr",
                "date": "2026-01-01",
                "title": "Aloite",
                "url": "https://example.invalid/a",
                "match": "case_no",
            }
        ],
    }


class RenderTest(unittest.TestCase):
    def test_full_fits_discord_limits(self):
        for n in (3, 12, 30, 60):
            msg = render.full_message(_brief(n), (MEMBER,))
            self.assertLessEqual(len(msg["content"]), render.CONTENT_MAX)
            self.assertLessEqual(render.embed_chars(msg), render.EMBEDS_TOTAL_MAX)
            for e in msg["embeds"]:
                self.assertLessEqual(render._size(e["description"]), render.DESCRIPTION_MAX)

    def test_marks_counted_as_two(self):
        self.assertEqual(render._size(render.MARK), 2)
        # Every item marked: the description must still fit when 🔸 counts double.
        brief = _brief(80)
        desc = render.full_message(brief, ())["embeds"][0]["description"]
        self.assertGreater(desc.count(render.MARK), 10)
        self.assertLessEqual(render._size(desc), render.DESCRIPTION_MAX)

    def test_overflow_sheds_detail_then_items(self):
        msg = render.full_message(_brief(60), (MEMBER,))
        self.assertIn("pykälää esityslistalla", msg["embeds"][0]["description"])

    def test_nonpublic_row_in_order_and_never_dropped(self):
        brief = _brief(60)
        row = {"id": "nonpublic-1-2-0", "ordinal": None, "title": "Kuvitteellinen hankinta", "url": None}
        brief["items"].insert(2, {**row, "ground": "Laki X (1/2000)", "nonpublic": True})
        desc = render.full_message(brief, ())["embeds"][0]["description"]
        self.assertIn("pykälää esityslistalla", desc)  # other items dropped, this one kept
        line = f"{render.SECRET_MARK} Kuvitteellinen hankinta *(salassa pidettävä)*"
        lines = desc.splitlines()
        self.assertIn(line, lines)
        self.assertNotIn("**§3**", "\n".join(lines[: lines.index(line)]))  # before §3, as listed
        self.assertEqual(render.full_message(brief, ())["content"].count("61 pykälää"), 1)

    def test_nonpublic_row_without_ground(self):
        item = {"id": "x", "ordinal": None, "title": "Salassa pidettävä asia", "url": None, "nonpublic": True}
        self.assertEqual(
            render.item_line(item, 3), f"{render.SECRET_MARK} Salassa pidettävä asia *(ei julkista asiasivua)*"
        )

    def test_agenda_order_kept(self):
        desc = render.full_message(_brief(8), ())["embeds"][0]["description"]
        ordinals = [int(x) for x in re.findall(r"\*\*§(\d+)\*\*", desc)]
        self.assertEqual(ordinals, sorted(ordinals))

    def test_mentions_only_members(self):
        msg = render.full_message(_brief(3), (MEMBER,))
        self.assertIn(f"<@{MEMBER}>", msg["content"])
        self.assertEqual(msg["allowed_mentions"], {"parse": [], "users": [MEMBER]})

    def test_honest_wording(self):
        text = json.dumps(render.full_message(_brief(12), ()), ensure_ascii=False).lower()
        for banned in ("puolesta", "vastaan", "kannatti", "vastusti"):
            self.assertNotIn(banned, text)
        self.assertIn("jaa 30 / ei 20 / tyhjä 1", text)

    def test_suspect_vote_totals_hidden(self):
        item = _item(4)  # its votes are parser-flagged
        attention, _ = render.reasons(item)
        self.assertIn("Asiasta äänestettiin aiemmin (Kunnanvaltuusto 1.5.2026)", attention)
        self.assertNotIn("JAA", " ".join(attention))

    def test_item_notes(self):
        attention, context = render.reasons(_item(2))
        self.assertEqual(
            attention[0], "Asiasta äänestettiin aiemmin (Kunnanvaltuusto 1.5.2026): JAA 30 / EI 20 / TYHJÄ 1"
        )
        self.assertEqual(attention[1], "Eriävä mielipide aiemmin (Kunnanvaltuusto 1.5.2026, vihr)")
        self.assertEqual(context, ["Käsitelty aiemmin (Kunnanvaltuusto 1.5.2026: palautettu), yhteensä 3 kertaa"])
        self.assertTrue(render.item_line(_item(2), 0).startswith(render.MARK))

    def test_focus_lost_first_with_own_mark(self):
        item = _item(
            2,
            focus_lost=[
                {"date": "2026-10-05", "body": "Kunnanhallitus", "proposer": "Maija Meikäläinen", "label": "x"},
                {"date": "2026-10-05", "body": "Kunnanhallitus", "proposer": "Maija Meikäläinen", "label": "x"},
                {"date": "2026-09-01", "body": "Kunnanhallitus", "proposer": "Maija Meikäläinen", "label": "y"},
            ],
        )
        attention, _ = render.reasons(item)
        self.assertEqual(
            attention[0],
            "Ehdotuksemme hävisi äänestyksessä (Kunnanhallitus 5.10.2026: Maija Meikäläinen), lisäksi kerran aiemmin",
        )
        self.assertTrue(render.item_line(item, 0).startswith(render.LOST_MARK))
        self.assertIn(render.LOST_MARK, render.FOOTER)

    def test_title_match_without_vote_is_silent(self):
        item = _item(
            2,
            dissents=[],
            max_amount=None,
            theme_n=0,
            history=[
                {"date": "2026-05-01", "body": "Kunnanhallitus", "match": "title", "outcome": "hyväksytty", "votes": []}
            ],
        )
        self.assertEqual(render.reasons(item), ([], []))
        self.assertNotIn("\n", render.item_line(item, 3))

    def test_short_mode_same_post_without_mentions(self):
        msg = render.message(_brief(20), "short", (MEMBER,))
        self.assertEqual([e["title"] for e in msg["embeds"]], ["Pykälät", "Tausta"])
        self.assertNotIn("<@", msg["content"])
        self.assertEqual(msg["allowed_mentions"], {"parse": [], "users": []})

    def test_routine_items_on_own_lines(self):
        desc = render.full_message(_brief(3), ())["embeds"][0]["description"]
        self.assertTrue(desc.startswith("**§1** [Kokouksen laillisuus]"), desc[:80])
        self.assertNotIn("Rutiiniasiat", desc)

    def test_member_line(self):
        msg = render.message(_brief(3), "full", (MEMBER,))
        self.assertIn(f"Varsinaiset jäsenet: <@{MEMBER}>", msg["content"])

    def test_background_bullets_without_legend(self):
        msg = render.full_message(_brief(3), ())
        bg = msg["embeds"][1]["description"]
        self.assertIn("\n• vas 91 % (10/11)", bg)
        self.assertNotIn("⚠", bg)
        self.assertNotIn("Aloit", bg)
        self.assertEqual(msg["embeds"][1]["footer"]["text"], render.FOOTER)

    def test_thread_name(self):
        self.assertEqual(render.thread_name(_brief(2)), "Kunnanhallituksen kokous 5.10.2026")
        self.assertEqual(
            render.thread_name(_brief(2), "Ympäristölautakunnan kokous"), "Ympäristölautakunnan kokous 5.10.2026"
        )

    def test_genitive(self):
        cases = {
            "Kunnanvaltuusto": "Kunnanvaltuuston",
            "Rakennus- ja ympäristölautakunta": "Rakennus- ja ympäristölautakunnan",
            "Kirkkonummen Vesi -liikelaitoksen johtokunta": "Kirkkonummen Vesi -liikelaitoksen johtokunnan",
            "Henkilöstöjaosto": "Henkilöstöjaoston",
            "Vammaisneuvosto": "Vammaisneuvoston",
            "Svenska nämnden för fostran och utbildning": None,
        }
        for body, want in cases.items():
            self.assertEqual(render.genitive(body), want, body)

    def test_dedupe_key_is_loose(self):
        key = render.dedupe_key("Ympäristölautakunnan kokous 6.10.2026")
        for variant in (
            "ympäristölautakunnan kokous 6.10.",
            "Ympäristölautakunnan  kokous 06.10.2026",
            "Ympäristölautakunnan kokous 6.10",
        ):
            self.assertEqual(render.dedupe_key(variant), key, variant)
        self.assertNotEqual(render.dedupe_key("Ympäristölautakunnan kokous 7.10.2026"), key)

    def test_thread_keys_read_dates_in_free_names(self):
        T = "55"
        for name, want in (
            ("Hallitus 30.11.", (30, 11)),
            ("Lautakunta ti 19.11.", (19, 11)),
            ("Kunnanvaltuusto 7.12.2026", (7, 12)),
            ("Sivistys 12.11", (12, 11)),
            ("Hallitus 28.9", (28, 9)),
            ("Ryhmän kokous 06.09.2026", (6, 9)),
        ):
            dates = {(k[2], k[3]) for k in render.thread_keys(name, [T]) if k[0] == "tag"}
            self.assertEqual(dates, {want}, name)
        self.assertEqual({k for k in render.thread_keys("Hallitus 30.11.", []) if k[0] == "tag"}, set())
        self.assertTrue(
            render.post_keys("Kunnanvaltuuston kokous 7.12.2026", T, "2026-12-07")
            & render.thread_keys("Kunnanvaltuusto 7.12.2026", [T])
        )


class FixtureDataTest(unittest.TestCase):
    def test_no_test_reads_the_real_data(self):
        self.assertEqual(fixture.data_roots(), {fixture.FIXTURE_DATA})


class DryRunTest(unittest.TestCase):
    """`run --dry-run --meeting` end to end on the fixture data: no token, no Discord."""

    def _dry_run(self, meeting: str) -> tuple[int, str]:
        args = types.SimpleNamespace(dry_run=True, config=None, meeting=meeting, since=None)
        out = io.StringIO()
        with (
            mock.patch.dict("os.environ", {"BOT_CONFIG": CFG}, clear=True),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = botmain.run(args)
        return code, out.getvalue()

    def test_prints_payload_with_lost_proposal_and_dissent(self):
        code, text = self._dry_run("9100")
        self.assertEqual(code, 0)
        payload = json.loads(text[: text.rindex("}") + 1])
        self.assertEqual(payload["name"], "Kunnanhallituksen kokous 5.10.2026")
        self.assertEqual(payload["tag"], TAG)
        self.assertIsNone(payload["thread_exists"])  # no token: the forum is not read
        desc = payload["message"]["embeds"][0]["description"]
        self.assertIn(f"{render.LOST_MARK} **§3**", desc)
        self.assertIn("Ehdotuksemme hävisi äänestyksessä (Kunnanhallitus 1.9.2026: Maija Meikäläinen)", desc)
        self.assertIn("Eriävä mielipide aiemmin (Kunnanhallitus 1.9.2026, vihr)", desc)
        self.assertIn("uusia=1 postattu=0", text)

    def test_meeting_not_on_disk(self):
        self.assertEqual(self._dry_run("1234"), (1, "virhe=MeetingNotOnDisk\n"))


class ConfigTest(unittest.TestCase):
    def test_parse(self):
        cfg = parse(CFG)
        self.assertEqual(cfg.bodies["kunnanhallitus"].members, (MEMBER,))
        self.assertIsNone(cfg.bodies["vammaisneuvosto"].tag)

    def test_rejects_bad(self):
        for raw in ("{", "{}", json.dumps({"guild_id": 1, "forum_id": 2, "bodies": {"x": {"tag": 1, "mode": "loud"}}})):
            with self.assertRaises(ConfigError):
                parse(raw)


class FakeDiscord(Discord):
    """In memory; overrides every public method, so the real client never makes a request."""

    BOT = "700000000000000001"

    def __init__(self, existing=(), tagged=(), threads=(), messages=None, voters=None):  # no super(): no session
        self.threads_ = (
            [{"name": n, "tags": [], "active": False} for n in existing]
            + [{"name": n, "tags": list(tags), "active": False} for n, tags in tagged]
            + list(threads)
        )
        self.messages_ = messages or {}
        self.voters = voters or {}
        self.posts, self.sent = [], []

    def threads(self, guild_id, forum_id):
        return list(self.threads_)

    def me(self):
        return self.BOT

    def messages(self, channel_id, max_pages=20):
        return list(self.messages_.get(channel_id, []))

    def send(self, channel_id, body):
        self.sent.append((channel_id, body))
        return f"m{len(self.sent)}"

    def poll_voters(self, channel_id, message_id, answer_id):
        return list(self.voters.get((channel_id, message_id, answer_id), []))

    def create_forum_post(self, forum_id, name, message, tag):
        self.posts.append((name, message, tag))
        return "1"

    def forum_tags(self, forum_id):
        return []


class FakeDiscordTest(unittest.TestCase):
    def test_matches_the_real_client(self):
        """A fake that drifts from bot.discord.Discord would let tests pass on calls that fail."""
        public = [n for n in vars(Discord) if not n.startswith("_")]
        self.assertTrue(public)
        for name in public:
            want = [p.name for p in inspect.signature(getattr(Discord, name)).parameters.values()]
            got = [p.name for p in inspect.signature(getattr(FakeDiscord, name)).parameters.values()]
            self.assertEqual(got, want, name)


def _found(slug, body, date, mid):
    items = [
        {
            "id": f"{mid}-1",
            "ordinal": "1",
            "title": SECRET_TITLE,
            "url": "https://example.invalid/i",
            "sections": {"paatosehdotus": "Lautakunta päättää 2 000 000 euroa."},
            "votes": [],
        }
    ]
    return {
        "body_slug": slug,
        "path": "x",
        "meeting": {
            "id": mid,
            "body": body,
            "doctype": "Esityslista",
            "date": date,
            "url": "https://example.invalid/m",
            "items": items,
        },
    }


class RunTest(unittest.TestCase):
    def _run(self, discord, found):
        args = types.SimpleNamespace(dry_run=False, config=None, meeting=None, since="2026-10-01")
        out, err = io.StringIO(), io.StringIO()
        env = {"BOT_CONFIG": CFG, "DISCORD_BOT_TOKEN": "tok-secret-value", "CI": "true"}
        with (
            mock.patch.dict("os.environ", env),
            mock.patch.object(botmain, "upcoming_meetings", return_value=found),
            mock.patch.object(botmain, "followed_body_ids", return_value=["2"]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = botmain.run(args, discord=discord, fetcher=FakeFetcher())
        return code, out.getvalue() + err.getvalue()

    def test_posts_dedupes_and_flags_missing_tag(self):
        found = [
            _found("kunnanhallitus", "Kunnanhallitus", "2026-10-05", "501"),
            _found("kunnanhallitus", "Kunnanhallitus", "2026-10-12", "502"),
            _found("vammaisneuvosto", "Vammaisneuvosto", "2026-10-06", "503"),
        ]
        discord = FakeDiscord(existing={"kunnanhallituksen kokous 12.10."})  # hand-made, no year
        code, log = self._run(discord, found)
        self.assertEqual([p[0] for p in discord.posts], ["Kunnanhallituksen kokous 5.10.2026"])
        self.assertEqual(discord.posts[0][2], TAG)
        self.assertIn("postattu=1", log)
        self.assertIn("jo_olemassa=1", log)
        self.assertIn("tagi_puuttuu=1", log)
        self.assertEqual(code, 1)  # a missing tag fails the run so it shows in Actions

    def test_hand_named_thread_with_tag_and_date_counts(self):
        found = [
            _found("kunnanhallitus", "Kunnanhallitus", "2026-10-05", "501"),
            _found("kunnanhallitus", "Kunnanhallitus", "2026-10-12", "502"),
            _found("kunnanhallitus", "Kunnanhallitus", "2026-10-19", "503"),
        ]
        discord = FakeDiscord(
            tagged=[
                ("Hallitus 5.10.", [TAG]),  # same tag and date: exists
                ("Tekninen 12.10.", ["999"]),  # other body's tag: not it
                ("Hallitus 19.10", [TAG]),
            ]
        )  # no trailing dot
        _, log = self._run(discord, found)
        self.assertEqual([p[0] for p in discord.posts], ["Kunnanhallituksen kokous 12.10.2026"])
        self.assertIn("jo_olemassa=2", log)

    def test_public_log_leaks_nothing(self):
        found = [_found("kunnanhallitus", "Kunnanhallitus", "2026-10-05", "501")]

        class Boom(FakeDiscord):
            def create_forum_post(self, *a):
                raise RuntimeError(f"failed for {MEMBER} {SECRET_TITLE} tok-secret-value")

        for discord in (FakeDiscord(), Boom()):
            _, log = self._run(discord, found)
            for secret in (MEMBER, TAG, SECRET_TITLE, "tok-secret-value", "example.invalid", "Kunnanhallitus"):
                self.assertNotIn(secret, log)
            self.assertIsNone(re.search(r"\d{17,20}", log))

    def test_network_error_traceback_does_not_reach_log(self):
        import requests

        class Down(FakeDiscord):
            def threads(self, guild_id, forum_id):
                raise requests.ConnectionError(f"https://discord.com/api/v10/guilds/{guild_id}/threads/active")

        out = io.StringIO()
        env = {"BOT_CONFIG": CFG, "DISCORD_BOT_TOKEN": "tok-secret-value", "CI": "true"}
        with (
            mock.patch.dict("os.environ", env),
            mock.patch.object(botmain, "Discord", lambda token: Down()),
            mock.patch.object(botmain, "upcoming_meetings", return_value=[]),
            mock.patch.object(botmain, "Fetcher", lambda **kw: object()),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = botmain.main(["run"])
        self.assertEqual(code, 1)
        self.assertIn("virhe=ConnectionError", out.getvalue())
        self.assertNotIn("900000000000000001", out.getvalue())

    def test_unfollowed_and_unknown_slug_are_counted(self):
        cfg = json.loads(CFG)
        cfg["bodies"]["kunnanhallitu"] = {"tag": TAG, "mode": "short"}  # typo
        # --meeting for a body the config does not follow: counted, not silently dropped.
        from pathlib import Path

        meeting = _found("perusturvalautakunta", "Perusturvalautakunta", "2026-10-05", "601")["meeting"]
        hit = (Path("meetings/perusturvalautakunta/601.json"), meeting)
        args = types.SimpleNamespace(dry_run=False, config=None, meeting="601", since=None)
        out = io.StringIO()
        with (
            mock.patch.dict("os.environ", {"BOT_CONFIG": json.dumps(cfg), "DISCORD_BOT_TOKEN": "t"}),
            mock.patch.object(botmain, "find_meeting", return_value=hit),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = botmain.run(args, discord=FakeDiscord(), fetcher=FakeFetcher())
        self.assertIn("ei_seurattu=1", out.getvalue())
        self.assertIn("tuntematon_slug=1", out.getvalue())
        self.assertEqual(code, 1)

    def test_dry_run_refused_in_ci(self):
        args = types.SimpleNamespace(dry_run=True, config=None, meeting=None, since=None)
        with (
            mock.patch.dict("os.environ", {"CI": "true", "BOT_CONFIG": CFG}),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(botmain.run(args), 2)


if __name__ == "__main__":
    unittest.main()
