"""The public Actions log: bot.log's own guards, and that the error and refusal paths of
every command print counters, statuses and type names only.

Run: PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import requests
from kuntapaatokset import config as kconfig
from kuntapaatokset import crawl

from bot import __main__ as botmain
from bot import log, upcoming
from bot.discord import DiscordError
from tests.test_attendance import CFG, KH_TAG, NOW, _poll_msg, _thread
from tests.test_bot import FakeDiscord
from tests.test_brief import FakeFetcher, _meeting_page

SECRET = "Salainen testiotsikko 123456789012345678"


def _capture(fn, env: dict, *args, **kwargs) -> tuple[int, str]:
    out = io.StringIO()
    # Never let a test reach the live portal.
    with (
        mock.patch.dict("os.environ", env, clear=True),
        mock.patch.object(botmain, "upcoming_meetings", return_value=[]),
        mock.patch.object(botmain, "Fetcher", lambda **kw: object()),
        mock.patch.object(botmain, "_now", return_value=NOW),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(out),
    ):
        code = fn(*args, **kwargs)
    return code, out.getvalue()


def _assert_clean(test: unittest.TestCase, text: str) -> None:
    test.assertNotIn("Salainen", text)
    test.assertNotIn("tok-secret-value", text)
    test.assertIsNone(re.search(r"\d{4,}", text), text)


class LogTest(unittest.TestCase):
    def test_counts_format(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            log.counts(uusia=1, virheita=0)
        self.assertEqual(out.getvalue(), "uusia=1 virheita=0\n")

    def test_counts_refuse_strings_and_odd_keys(self):
        for kwargs in ({"uusia": SECRET}, {"Uusia": 1}, {"x" * 41: 1}):
            with self.assertRaises(ValueError):
                log.counts(**kwargs)

    def test_error_kind_is_sanitised(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            log.error("ConnectionError")
            log.error("DiscordError", 403)
            log.error(SECRET)
        self.assertEqual(
            err.getvalue().splitlines(), ["virhe=ConnectionError", "virhe=DiscordError status=403", "virhe=Error"]
        )


class GuardTest(unittest.TestCase):
    ARGS = types.SimpleNamespace(dry_run=False, config=None)

    def test_polls_dry_run_refused_in_ci(self):
        code, text = _capture(
            botmain.polls,
            {"CI": "true", "BOT_CONFIG": CFG},
            types.SimpleNamespace(dry_run=True, config=None),
            discord=FakeDiscord(),
        )
        self.assertEqual((code, text), (2, "virhe=DryRunInCI\n"))

    def test_tags_refused_in_ci(self):
        code, text = _capture(botmain.tags, {"CI": "true", "BOT_CONFIG": CFG}, self.ARGS, discord=FakeDiscord())
        self.assertEqual((code, text), (2, "virhe=TagsInCI\n"))

    def test_bad_config_and_missing_token(self):
        for fn in (botmain.polls, botmain.tags, botmain.run):
            args = types.SimpleNamespace(dry_run=False, config=None, meeting=None, since=None)
            code, text = _capture(fn, {"BOT_CONFIG": "{" + SECRET}, args)
            self.assertEqual((code, text), (2, "virhe=ConfigError\n"), fn.__name__)
            code, text = _capture(fn, {"BOT_CONFIG": CFG}, args)
            self.assertEqual((code, text), (2, "virhe=TokenMissing\n"), fn.__name__)

    def test_missing_token_stops_before_the_crawl(self):
        args = types.SimpleNamespace(dry_run=False, config=None, meeting=None, since=None)
        with (
            mock.patch.dict("os.environ", {"BOT_CONFIG": CFG}, clear=True),
            mock.patch.object(botmain, "upcoming_meetings") as crawl_mock,
            mock.patch.object(botmain, "Fetcher") as fetcher_mock,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(botmain.run(args), 2)
        crawl_mock.assert_not_called()
        fetcher_mock.assert_not_called()

    def test_identity_error_still_logs_the_counts(self):
        class NoMe(FakeDiscord):
            def me(self):
                raise DiscordError(502)

        code, text = _capture(botmain.polls, {"BOT_CONFIG": CFG}, self.ARGS, discord=NoMe())
        self.assertEqual(
            (code, text.splitlines()), (1, ["virhe=DiscordError status=502", "kyselyt=0 varapingit=0 virheita=1"])
        )

    def test_thread_listing_error_logs_status_only(self):
        class Forbidden(FakeDiscord):
            def threads(self, guild_id, forum_id):
                raise DiscordError(403)

        code, text = _capture(botmain.polls, {"BOT_CONFIG": CFG}, self.ARGS, discord=Forbidden())
        self.assertEqual((code, text), (1, "virhe=DiscordError status=403\n"))


class MutedTest(unittest.TestCase):
    def test_counts_lines_and_keeps_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            with log.muted() as sink:
                print(SECRET, file=sys.stderr)
                print("a\nb")
                sys.stderr.write("no newline")
        self.assertEqual(out.getvalue(), "")
        self.assertEqual((sink.lines, sink.total), (3, 4))


class NotPublished404Fetcher(FakeFetcher):
    """The agenda lists an item whose page 404s: kuntapaatokset prints a warning with the
    item id and the portal URL."""

    def get(self, url: str, *, force: bool = False) -> str:
        if "meetingitem" in url:
            resp = requests.Response()
            resp.status_code, resp.url = 404, url
            raise requests.HTTPError(response=resp)
        return super().get(url, force=force)


class CrawlOutputTest(unittest.TestCase):
    """The real crawl's own print()s stay out of the log; only their count is shown."""

    def test_crawl_warning_is_counted_not_shown(self):
        text = self._crawl(dry_run=False)
        self.assertIn("crawl_varoituksia=1", text)
        for leak in ("WARNING", "400-1", "DREQUEST", "http"):
            self.assertNotIn(leak, text)

    def test_local_dry_run_shows_crawl_warnings(self):
        text = self._crawl(dry_run=True)
        self.assertIn("WARNING 400-1", text)
        self.assertIn("crawl_varoituksia=0", text)

    def _crawl(self, *, dry_run: bool) -> str:
        muni = kconfig.load("kirkkonummi")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / muni.slug / "meetings").mkdir(parents=True)
            (root / muni.slug / "bodies.json").write_text(json.dumps([{"id": "77", "name": "Testilautakunta"}]))
            fetcher = NotPublished404Fetcher(
                {
                    "page=meetings&id=77": (
                        "<title>Testilautakunta | x</title><a href='DREQUEST.PHP?page=meeting&id=400'>"
                    ),
                    "page=meeting&id=400": _meeting_page("Esityslista", "08.10.2026", "400"),
                }
            )
            fetcher.cache_dir = root / "cache"
            args = types.SimpleNamespace(dry_run=dry_run, config=None, meeting=None, since="2026-09-29")
            out = io.StringIO()
            with (
                mock.patch.dict("os.environ", {"BOT_CONFIG": CFG, "DISCORD_BOT_TOKEN": "tok"}, clear=True),
                mock.patch.object(crawl, "DATA_ROOT", root),
                mock.patch.object(upcoming, "DATA_ROOT", root),
                mock.patch.object(botmain, "followed_body_ids", return_value=["77"]),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(out),
            ):
                botmain.run(args, discord=FakeDiscord(), fetcher=fetcher)
            # The crawl did run and wrote the meeting: the warning came from real code.
            self.assertTrue((root / muni.slug / "meetings" / "testilautakunta" / "400.json").exists())
        return out.getvalue()


class FollowUpErrorTest(unittest.TestCase):
    """A failure in one thread is counted, logged by type, and the other threads still run."""

    def test_exception_message_never_reaches_log(self):
        threads = [
            _thread("t1", "Kunnanhallituksen kokous 8.12.2026", KH_TAG),
            _thread("t2", "Kunnanhallituksen kokous 9.12.2026", KH_TAG),
            _thread("t3", "Kunnanhallituksen kokous 10.12.2026", KH_TAG),
        ]

        class Flaky(FakeDiscord):
            def messages(self, channel_id, max_pages=20):
                if channel_id == "t1":
                    raise RuntimeError(SECRET)
                if channel_id == "t2":
                    raise DiscordError(500)
                return [_poll_msg("p3")]

        code, text = _capture(botmain.polls, {"BOT_CONFIG": CFG}, GuardTest.ARGS, discord=Flaky(threads=threads))
        self.assertEqual(code, 1)
        self.assertEqual(
            text.splitlines(),
            ["virhe=RuntimeError", "virhe=DiscordError status=500", "kyselyt=0 varapingit=0 virheita=2"],
        )
        _assert_clean(self, text)

    def test_tags_prints_locally(self):
        class Tagged(FakeDiscord):
            def forum_tags(self, forum_id):
                return [{"id": "11", "name": "Hallitus"}]

        code, text = _capture(botmain.tags, {"BOT_CONFIG": CFG}, GuardTest.ARGS, discord=Tagged())
        self.assertEqual((code, text), (0, "11  Hallitus\n"))


if __name__ == "__main__":
    unittest.main()
