# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""Open a Discord forum post for every new agenda of a followed body.

    python -m bot run                      # CI: needs BOT_CONFIG and DISCORD_BOT_TOKEN
    python -m bot run --dry-run --config local.json [--meeting 20262404]

Needs kuntapaatokset importable (PYTHONPATH pointing at a checkout; its data/ is the history).
Dedupe is against Discord itself: a meeting whose thread name already exists in the forum is
skipped, so the bot keeps no state file and a re-run never double-posts.

All output goes through bot.log — counters only — because the Actions log of this public
repository is public. --dry-run prints full payloads and is refused under CI for that reason.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kuntapaatokset import config as kconfig
from kuntapaatokset.crawl import DATA_ROOT, _slug
from kuntapaatokset.http import Fetcher
from kuntapaatokset.show import find_meeting

from . import attendance, log, render
from .brief import analyze_meeting
from .config import BodyConfig, Config, ConfigError, from_env
from .discord import Discord, DiscordError
from .related import Index, build_index
from .trim import trim_dir
from .upcoming import upcoming_meetings


def _bodies(muni) -> list[dict]:
    return json.loads((DATA_ROOT / muni.slug / "bodies.json").read_text(encoding="utf-8"))


def followed_body_ids(muni, cfg) -> list[str]:
    return [b["id"] for b in _bodies(muni) if _slug(b["name"]) in cfg.bodies]


def unknown_slugs(muni, cfg) -> int:
    """Configured slugs that match no body: a typo would otherwise never be polled, silently."""
    known = {_slug(b["name"]) for b in _bodies(muni)}
    return sum(1 for slug in cfg.bodies if slug not in known)


def follow_up(
    cfg, discord: Discord, threads: list[dict], *, dry_run: bool, stats: dict, now: datetime.datetime
) -> None:
    """For the bot's active threads of a body with members: add the attendance poll when it
    is missing (posts made before polls existed) and ping deputies for "En pääse" answers."""
    by_tag = {b.tag: b for b in cfg.bodies.values() if b.polls and b.tag}
    try:
        bot_id = discord.me()
    except Exception as e:  # noqa: BLE001 — counted, so run() still logs what it posted
        _count_error(stats, e)
        return
    today = now.astimezone(attendance.HELSINKI).date().isoformat()
    for t in threads:
        body = next((by_tag[tag] for tag in t["tags"] if tag in by_tag), None)
        if body is None or t.get("owner_id") != bot_id:
            continue
        # Archived threads too: Discord archives a quiet thread after a few days, and a reply
        # reopens it. A meeting already past needs nothing more.
        date = attendance.name_date(t["name"])
        if not date or date < today:
            continue
        try:
            msgs = discord.messages(t["id"])
            poll = attendance.find_poll(msgs, bot_id)
            if poll is None:
                if dry_run:
                    print(json.dumps({"thread": t["name"], "poll": True}, ensure_ascii=False))
                else:
                    discord.send(t["id"], attendance.poll_message(date, now))
                stats["kyselyt"] += 1
                continue
            no_id = attendance.no_answer_id(poll)
            if no_id is None or not attendance.poll_open(poll, now):
                continue
            no = set(discord.poll_voters(t["id"], poll["id"], no_id))
            for msg in deputy_pings(body, no, attendance.sent_pings(msgs, bot_id, poll["id"]), poll["id"]):
                if dry_run:
                    print(json.dumps({"thread": t["name"], "reply": msg}, ensure_ascii=False))
                else:
                    discord.send(t["id"], msg)
                stats["varapingit"] += 1
        except Exception as e:  # noqa: BLE001 — logged by type only, the log is public
            _count_error(stats, e)


def deputy_pings(body: BodyConfig, no: set[str], sent: set[tuple[str, str]], poll_id: str) -> list[dict]:
    """The replies to send for the poll's "En pääse" voters `no`, leaving out those `sent`."""
    absent = [m for m in body.members if m in no]
    if body.deputies:
        plan = attendance.plan_ordered(absent, body.deputies, no & set(body.deputies), len(body.deputies_off_discord))
    else:
        plan = attendance.plan_personal(absent, body.deputy_of)
    return [
        attendance.ping_message(deputy, kind, cause, poll_id, body.deputies_off_discord)
        for deputy, kind, cause in attendance.todo(plan, sent)
    ]


def _count_error(stats: dict, e: Exception) -> None:
    """Count a failure and log it by type (and HTTP status) only: the log is public."""
    stats["virheita"] += 1
    if isinstance(e, DiscordError):
        log.error("DiscordError", e.status)
    else:
        log.error(type(e).__name__)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _client(discord: Discord | None) -> Discord | None:
    """The injected client (tests), else one for DISCORD_BOT_TOKEN, else None."""
    if discord is not None:
        return discord
    token = os.environ.get("DISCORD_BOT_TOKEN")
    return Discord(token) if token else None


def polls(args, *, discord: Discord | None = None) -> int:
    """Only the poll follow-up: cheap enough to run every hour, crawls nothing."""
    if args.dry_run and os.environ.get("CI"):
        log.error("DryRunInCI")
        return 2
    try:
        cfg = from_env(args.config)
    except ConfigError:
        log.error("ConfigError")
        return 2
    discord = _client(discord)
    if discord is None:
        log.error("TokenMissing")
        return 2
    stats = {"kyselyt": 0, "varapingit": 0, "virheita": 0}
    try:
        threads = discord.threads(cfg.guild_id, cfg.forum_id)
    except DiscordError as e:
        log.error("DiscordError", e.status)
        return 1
    follow_up(cfg, discord, threads, dry_run=args.dry_run, stats=stats, now=_now())
    log.counts(**stats)
    return 1 if stats["virheita"] else 0


def run(args, *, discord: Discord | None = None, fetcher: Fetcher | None = None) -> int:
    if args.dry_run and os.environ.get("CI"):
        log.error("DryRunInCI")
        return 2
    try:
        cfg = from_env(args.config)
    except ConfigError:
        log.error("ConfigError")
        return 2
    # Before the crawl: a real run without a token would otherwise crawl, write data/, then fail.
    # A dry run reads the forum too when a token is at hand, so it shows what a real run skips.
    discord = _client(discord)
    if discord is None and not args.dry_run:
        log.error("TokenMissing")
        return 2
    muni = kconfig.load(cfg.municipality)
    new = _new_meetings(args, cfg, muni, fetcher)
    if new is None:
        log.error("MeetingNotOnDisk")
        return 1
    found, crawl_lines = new

    stats = {
        "uusia": len(found),
        "postattu": 0,
        "jo_olemassa": 0,
        "tagi_puuttuu": 0,
        "ei_seurattu": 0,
        "tuntematon_slug": unknown_slugs(muni, cfg),
        "virheita": 0,
        "kyselyt": 0,
        "varapingit": 0,
        "crawl_varoituksia": crawl_lines,
    }
    threads: list[dict] | None = None
    existing: set[tuple] | None = None
    if discord is not None:
        try:
            threads = discord.threads(cfg.guild_id, cfg.forum_id)
        except DiscordError as e:
            log.error("DiscordError", e.status)
            return 1
        # By loose name or by tag + date (render.thread_keys), so hand-made threads count too.
        existing = set().union(*(render.thread_keys(t["name"], t["tags"]) for t in threads))

    r = _Run(
        cfg=cfg,
        muni=muni,
        idx=build_index(muni),
        discord=discord,
        existing=existing,
        dry_run=args.dry_run,
        stats=stats,
        now=_now(),
    )
    for f in found:
        _post(r, f)

    if discord is not None and threads is not None:
        # Threads posted in this run are not in `threads`; they already have their poll.
        follow_up(cfg, discord, threads, dry_run=args.dry_run, stats=stats, now=r.now)

    log.counts(**stats)
    failed = stats["virheita"] or stats["tagi_puuttuu"] or stats["tuntematon_slug"]
    return 1 if failed else 0


def _new_meetings(args, cfg: Config, muni, fetcher: Fetcher | None) -> tuple[list[dict], int] | None:
    """The agendas to post and the number of lines the crawl printed; None when `--meeting`
    names a meeting that is not on disk."""
    if args.meeting:
        hit = find_meeting(muni, args.meeting)
        if not hit:
            return None
        path, meeting = hit
        return [{"body_slug": path.parent.name, "meeting": meeting}], 0
    since = args.since or datetime.date.today().isoformat()
    with contextlib.ExitStack() as stack:
        if fetcher is None:  # an empty cache, removed after the crawl: every page is a live fetch
            fetcher = Fetcher(cache_dir=stack.enter_context(tempfile.TemporaryDirectory(prefix="kokousbotti-")))
        # The crawl's own warnings carry ids, URLs and names: counted, never shown in CI. A local
        # dry run (refused in CI) shows them.
        output = contextlib.nullcontext(log.LineCount()) if args.dry_run else log.muted()
        with output as sink:
            found = upcoming_meetings(muni, fetcher, since, body_ids=followed_body_ids(muni, cfg))
    found = [f for f in found if f["meeting"].get("doctype") == "Esityslista" and f["body_slug"] in cfg.bodies]
    return found, sink.total


@dataclass
class _Run:
    """What posting one meeting needs from the run around it."""

    cfg: Config
    muni: Any
    idx: Index
    discord: Discord | None
    existing: set[tuple] | None  # None: no token in a dry run, the forum was not read
    dry_run: bool
    stats: dict
    now: datetime.datetime


def _post(r: _Run, f: dict) -> None:
    """Post one meeting's agenda (or print it in a dry run), with the attendance poll."""
    body = r.cfg.bodies.get(f["body_slug"])
    if body is None:
        r.stats["ei_seurattu"] += 1
        return
    if not body.tag:
        r.stats["tagi_puuttuu"] += 1
        return
    try:
        brief = analyze_meeting(r.muni, f["meeting"], f["body_slug"], idx=r.idx, focus=r.cfg.focus)
        name = render.thread_name(brief, body.thread_name)
        keys = render.post_keys(name, body.tag, f["meeting"]["date"])
        msg = render.message(brief, body.mode, body.members)
        if r.dry_run:
            print(
                json.dumps(
                    {
                        "name": name,
                        "tag": body.tag,
                        "message": msg,
                        "embed_chars": render.embed_chars(msg),
                        "poll": body.polls,
                        "thread_exists": None if r.existing is None else bool(keys & r.existing),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        assert r.discord is not None and r.existing is not None  # a real run has a client
        if keys & r.existing:
            r.stats["jo_olemassa"] += 1
            return
        thread_id = r.discord.create_forum_post(r.cfg.forum_id, name, msg, body.tag)
        r.existing |= keys
        r.stats["postattu"] += 1
        if body.polls:
            # If this fails, the next run's follow-up adds the poll to the thread.
            r.discord.send(thread_id, attendance.poll_message(f["meeting"]["date"], r.now))
            r.stats["kyselyt"] += 1
    except Exception as e:  # noqa: BLE001 — logged by type only, the log is public
        _count_error(r.stats, e)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bot")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="post new agendas")
    p_run.add_argument("--dry-run", action="store_true", help="print payloads, post nothing (local only)")
    p_run.add_argument("--config", default=None, help="local config JSON instead of BOT_CONFIG")
    p_run.add_argument(
        "--meeting", default=None, help="post (or with --dry-run, print) this on-disk meeting; for testing"
    )
    p_run.add_argument("--since", default=None, help="ISO date (default: today)")
    p_polls = sub.add_parser("polls", help="attendance polls and deputy pings only (no crawl)")
    p_polls.add_argument("--dry-run", action="store_true", help="print replies, send nothing (local only)")
    p_polls.add_argument("--config", default=None, help="local config JSON instead of BOT_CONFIG")
    p_tags = sub.add_parser("tags", help="list the forum's tag names and ids (local only)")
    p_tags.add_argument("--config", default=None, help="local config JSON instead of BOT_CONFIG")
    p_trim = sub.add_parser("trim", help="cut data/<muni>/ down to the fields the bot reads")
    p_trim.add_argument("dirs", nargs="+", type=Path, help="data/<muni> directories")
    args = parser.parse_args(argv)
    # Last line of defence for the public log: a traceback would print exception messages,
    # and a requests error's message carries the URL with the guild or forum id in it.
    try:
        return {"tags": tags, "polls": polls, "run": run, "trim": trim}[args.command](args)
    except Exception as e:  # noqa: BLE001
        log.error(type(e).__name__)
        return 1


def trim(args) -> int:
    """Trim the given data/<muni>/ directories in place (bot/trim.py)."""
    for root in args.dirs:
        log.counts(**trim_dir(root, datetime.date.today().isoformat()))
    return 0


def tags(args, *, discord: Discord | None = None) -> int:
    """Print the forum's tags so their ids can go into the config. Refused under CI: the
    output is configuration, and the Actions log is public."""
    if os.environ.get("CI"):
        log.error("TagsInCI")
        return 2
    try:
        cfg = from_env(args.config)
    except ConfigError:
        log.error("ConfigError")
        return 2
    discord = _client(discord)
    if discord is None:
        log.error("TokenMissing")
        return 2
    try:
        for t in discord.forum_tags(cfg.forum_id):
            print(f"{t['id']}  {t['name']}")
    except DiscordError as e:
        log.error("DiscordError", e.status)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
