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
import datetime
import json
import os
import sys
import tempfile

from kuntapaatokset import config as kconfig
from kuntapaatokset.crawl import DATA_ROOT, _slug
from kuntapaatokset.http import Fetcher
from kuntapaatokset.show import find_meeting

from . import attendance, log, render
from .brief import analyze_meeting
from .config import ConfigError, from_env
from .discord import Discord, DiscordError
from .related import build_index
from .upcoming import upcoming_meetings


def _bodies(muni) -> list[dict]:
    return json.loads((DATA_ROOT / muni.slug / "bodies.json").read_text(encoding="utf-8"))


def followed_body_ids(muni, cfg) -> list[str]:
    return [b["id"] for b in _bodies(muni) if _slug(b["name"]) in cfg.bodies]


def unknown_slugs(muni, cfg) -> int:
    """Configured slugs that match no body: a typo would otherwise never be polled, silently."""
    known = {_slug(b["name"]) for b in _bodies(muni)}
    return sum(1 for slug in cfg.bodies if slug not in known)


def follow_up(cfg, discord: Discord, threads: list[dict], *, dry_run: bool, stats: dict,
              now: datetime.datetime) -> None:
    """For the bot's active threads of a body with members: add the attendance poll when it
    is missing (posts made before polls existed) and ping deputies for "En pääse" answers."""
    by_tag = {b.tag: b for b in cfg.bodies.values() if b.polls and b.tag}
    bot_id = discord.me()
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
            absent = [m for m in body.members if m in no]
            if body.deputies:
                plan = attendance.plan_ordered(absent, body.deputies, no & set(body.deputies),
                                               len(body.deputies_off_discord))
            else:
                plan = attendance.plan_personal(absent, body.deputy_of)
            for deputy, kind, cause in attendance.todo(plan, attendance.sent_pings(msgs, bot_id, poll["id"])):
                msg = attendance.ping_message(deputy, kind, cause, poll["id"], body.deputies_off_discord)
                if dry_run:
                    print(json.dumps({"thread": t["name"], "reply": msg}, ensure_ascii=False))
                else:
                    discord.send(t["id"], msg)
                stats["varapingit"] += 1
        except DiscordError as e:
            stats["virheita"] += 1
            log.error("DiscordError", e.status)
        except Exception as e:  # noqa: BLE001 — logged by type only, the log is public
            stats["virheita"] += 1
            log.error(type(e).__name__)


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
    follow_up(cfg, discord, threads, dry_run=args.dry_run, stats=stats,
              now=datetime.datetime.now(datetime.UTC))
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
    muni = kconfig.load(cfg.municipality)

    if args.meeting:
        hit = find_meeting(muni, args.meeting)
        if not hit:
            log.error("MeetingNotOnDisk")
            return 1
        path, meeting = hit
        found: list[dict] = [{"body_slug": path.parent.name, "meeting": meeting}]
        crawl_lines = 0
    else:
        since = args.since or datetime.date.today().isoformat()
        fetcher = fetcher or Fetcher(cache_dir=tempfile.mkdtemp(prefix="kokousbotti-"))
        # The crawl's own warnings carry ids, URLs and names: counted, never shown.
        with log.muted() as crawl_output:
            found = upcoming_meetings(muni, fetcher, since, body_ids=followed_body_ids(muni, cfg))
        crawl_lines = crawl_output.total
        found = [f for f in found if f["meeting"].get("doctype") == "Esityslista"
                 and f["body_slug"] in cfg.bodies]

    stats = {"uusia": len(found), "postattu": 0, "jo_olemassa": 0, "tagi_puuttuu": 0,
             "ei_seurattu": 0, "tuntematon_slug": unknown_slugs(muni, cfg), "virheita": 0,
             "kyselyt": 0, "varapingit": 0, "crawl_varoituksia": crawl_lines}
    idx = build_index(muni)
    now = datetime.datetime.now(datetime.UTC)
    threads: list[dict] | None = None

    # A dry run reads the forum too when a token is at hand, so it shows what a real run skips.
    discord = _client(discord)
    if discord is None and not args.dry_run:
        log.error("TokenMissing")
        return 2
    existing: set[tuple] | None = None
    if discord is not None:
        try:
            # By loose name or by tag + date (render.thread_keys), so hand-made threads count too.
            existing = set()
            threads = discord.threads(cfg.guild_id, cfg.forum_id)
            for t in threads:
                existing |= render.thread_keys(t["name"], t["tags"])
        except DiscordError as e:
            log.error("DiscordError", e.status)
            return 1

    for f in found:
        body = cfg.bodies.get(f["body_slug"])
        if body is None:
            stats["ei_seurattu"] += 1
            continue
        if not body.tag:
            stats["tagi_puuttuu"] += 1
            continue
        try:
            brief = analyze_meeting(muni, f["meeting"], f["body_slug"], idx=idx, focus=cfg.focus)
            name = render.thread_name(brief, body.thread_name)
            keys = render.post_keys(name, body.tag, f["meeting"]["date"])
            msg = render.message(brief, body.mode, body.members)
            if args.dry_run:
                print(json.dumps({"name": name, "tag": body.tag, "message": msg,
                                  "embed_chars": render.embed_chars(msg), "poll": body.polls,
                                  "thread_exists": None if existing is None else bool(keys & existing)},
                                 ensure_ascii=False, indent=2))
                continue
            assert discord is not None and existing is not None  # a real run has a client
            if keys & existing:
                stats["jo_olemassa"] += 1
                continue
            thread_id = discord.create_forum_post(cfg.forum_id, name, msg, body.tag)
            existing |= keys
            stats["postattu"] += 1
            if body.polls:
                # If this fails, the next run's follow-up adds the poll to the thread.
                discord.send(thread_id, attendance.poll_message(f["meeting"]["date"], now))
                stats["kyselyt"] += 1
        except DiscordError as e:
            stats["virheita"] += 1
            log.error("DiscordError", e.status)
        except Exception as e:  # noqa: BLE001 — logged by type only, the log is public
            stats["virheita"] += 1
            log.error(type(e).__name__)

    if discord is not None and threads is not None:
        # Threads posted in this run are not in `threads`; they already have their poll.
        follow_up(cfg, discord, threads, dry_run=args.dry_run, stats=stats, now=now)

    log.counts(**stats)
    failed = stats["virheita"] or stats["tagi_puuttuu"] or stats["tuntematon_slug"]
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bot")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="post new agendas")
    p_run.add_argument("--dry-run", action="store_true", help="print payloads, post nothing (local only)")
    p_run.add_argument("--config", default=None, help="local config JSON instead of BOT_CONFIG")
    p_run.add_argument("--meeting", default=None,
                       help="post (or with --dry-run, print) this on-disk meeting; for testing")
    p_run.add_argument("--since", default=None, help="ISO date (default: today)")
    p_polls = sub.add_parser("polls", help="attendance polls and deputy pings only (no crawl)")
    p_polls.add_argument("--dry-run", action="store_true", help="print replies, send nothing (local only)")
    p_polls.add_argument("--config", default=None, help="local config JSON instead of BOT_CONFIG")
    p_tags = sub.add_parser("tags", help="list the forum's tag names and ids (local only)")
    p_tags.add_argument("--config", default=None, help="local config JSON instead of BOT_CONFIG")
    args = parser.parse_args(argv)
    # Last line of defence for the public log: a traceback would print exception messages,
    # and a requests error's message carries the URL with the guild or forum id in it.
    try:
        return {"tags": tags, "polls": polls, "run": run}[args.command](args)
    except Exception as e:  # noqa: BLE001
        log.error(type(e).__name__)
        return 1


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
