"""The public Actions log: bot.log's own guards, and that the error and refusal paths of
every command print counters, statuses and type names only.

Run: PYTHONPATH=../kuntapaatokset KUNTAPAATOKSET_DATA=data python -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import datetime
import io
import re
import types
import unittest
from unittest import mock

from bot import __main__ as botmain
from bot import log
from bot.discord import DiscordError
from tests.test_attendance import CFG, KH_TAG, NOW, _poll_msg, _thread
from tests.test_bot import FakeDiscord

SECRET = "Salainen testiotsikko 123456789012345678"


def _capture(fn, env: dict, *args, **kwargs) -> tuple[int, str]:
    out = io.StringIO()
    # run() crawls before it checks the token: never let a test reach the live portal.
    with mock.patch.dict("os.environ", env, clear=True), \
         mock.patch.object(botmain, "upcoming_meetings", return_value=[]), \
         mock.patch.object(botmain, "Fetcher", lambda **kw: object()), \
         mock.patch.object(botmain.datetime, "datetime", wraps=datetime.datetime) as dt, \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        dt.now.return_value = NOW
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
        self.assertEqual(err.getvalue().splitlines(),
                         ["virhe=ConnectionError", "virhe=DiscordError status=403", "virhe=Error"])


class GuardTest(unittest.TestCase):
    ARGS = types.SimpleNamespace(dry_run=False, config=None)

    def test_polls_dry_run_refused_in_ci(self):
        code, text = _capture(botmain.polls, {"CI": "true", "BOT_CONFIG": CFG},
                              types.SimpleNamespace(dry_run=True, config=None), discord=FakeDiscord())
        self.assertEqual((code, text), (2, "virhe=DryRunInCI\n"))

    def test_tags_refused_in_ci(self):
        code, text = _capture(botmain.tags, {"CI": "true", "BOT_CONFIG": CFG}, self.ARGS,
                              discord=FakeDiscord())
        self.assertEqual((code, text), (2, "virhe=TagsInCI\n"))

    def test_bad_config_and_missing_token(self):
        for fn in (botmain.polls, botmain.tags, botmain.run):
            args = types.SimpleNamespace(dry_run=False, config=None, meeting=None, since=None)
            code, text = _capture(fn, {"BOT_CONFIG": "{" + SECRET}, args)
            self.assertEqual((code, text), (2, "virhe=ConfigError\n"), fn.__name__)
            code, text = _capture(fn, {"BOT_CONFIG": CFG}, args)
            self.assertEqual((code, text), (2, "virhe=TokenMissing\n"), fn.__name__)

    def test_thread_listing_error_logs_status_only(self):
        class Forbidden(FakeDiscord):
            def threads(self, guild_id, forum_id):
                raise DiscordError(403)

        code, text = _capture(botmain.polls, {"BOT_CONFIG": CFG}, self.ARGS, discord=Forbidden())
        self.assertEqual((code, text), (1, "virhe=DiscordError status=403\n"))


class FollowUpErrorTest(unittest.TestCase):
    """A failure in one thread is counted, logged by type, and the other threads still run."""

    def test_exception_message_never_reaches_log(self):
        threads = [_thread("t1", "Kunnanhallituksen kokous 8.12.2026", KH_TAG),
                   _thread("t2", "Kunnanhallituksen kokous 9.12.2026", KH_TAG),
                   _thread("t3", "Kunnanhallituksen kokous 10.12.2026", KH_TAG)]

        class Flaky(FakeDiscord):
            def messages(self, channel_id, limit=100):
                if channel_id == "t1":
                    raise RuntimeError(SECRET)
                if channel_id == "t2":
                    raise DiscordError(500)
                return [_poll_msg("p3")]

        code, text = _capture(botmain.polls, {"BOT_CONFIG": CFG}, GuardTest.ARGS,
                              discord=Flaky(threads=threads))
        self.assertEqual(code, 1)
        self.assertEqual(text.splitlines(), ["virhe=RuntimeError", "virhe=DiscordError status=500",
                                             "kyselyt=0 varapingit=0 virheita=2"])
        _assert_clean(self, text)

    def test_tags_prints_locally(self):
        class Tagged(FakeDiscord):
            def forum_tags(self, forum_id):
                return [{"id": "11", "name": "Hallitus"}]

        code, text = _capture(botmain.tags, {"BOT_CONFIG": CFG}, GuardTest.ARGS, discord=Tagged())
        self.assertEqual((code, text), (0, "11  Hallitus\n"))


if __name__ == "__main__":
    unittest.main()
