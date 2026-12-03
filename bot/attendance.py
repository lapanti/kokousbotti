# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""Attendance poll and deputy pings.

After a post for a body with members, the bot adds a poll to the thread: "Varsinaiset jäsenet:
pääsettekö kokoukseen?" with 👍 Pääsen / 😢 En pääse, open until noon on the meeting day.
On every run it reads the "En pääse" voters of its open polls and pings deputies with a reply
to the poll:

- A body with personal deputies (`deputy_of`): a member who cannot come -> their deputy.
- A council-style body (`deputies` in order, `deputies_off_discord` ahead of them): the
  invitation goes down the list, and the bot only sees the Discord deputies. Each off-Discord
  deputy may fill one seat, so with N members away, N - len(off) Discord deputies are invited
  for certain and the next one possibly. A Discord deputy who answers "En pääse" was invited:
  their seat passes on, and if no certain seat was left for them, an off-Discord deputy
  declined, so the possible one becomes certain.

State lives in the thread: the poll is the bot's own message with the poll, and the deputies
already pinged are the first mentions in the bot's replies to it. A re-run never pings twice.
"""

from __future__ import annotations

import datetime
import math
import re
from zoneinfo import ZoneInfo

HELSINKI = ZoneInfo("Europe/Helsinki")
QUESTION = "Varsinaiset jäsenet: pääsettekö kokoukseen?"
YES, NO = "Pääsen", "En pääse"
POLL_HOURS_MAX = 768  # Discord's limit: 32 days
POSSIBLE = "Kutsu menee ensin"  # marks a "possibly invited" ping
_FIRST_MENTION = re.compile(r"<@!?(\d+)>")
_NAME_DATE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$")


def poll_hours(meeting_date: str, now: datetime.datetime) -> int:
    """Hours from `now` to noon on the meeting day (Helsinki), within Discord's 1..768."""
    end = datetime.datetime.combine(datetime.date.fromisoformat(meeting_date),
                                    datetime.time(12), tzinfo=HELSINKI)
    hours = math.ceil((end - now).total_seconds() / 3600)
    return max(1, min(POLL_HOURS_MAX, hours))


def poll_message(meeting_date: str, now: datetime.datetime) -> dict:
    return {"poll": {
        "question": {"text": QUESTION},
        "answers": [{"poll_media": {"text": YES, "emoji": {"name": "👍"}}},
                    {"poll_media": {"text": NO, "emoji": {"name": "😢"}}}],
        "duration": poll_hours(meeting_date, now),
        "allow_multiselect": False,
    }}


def name_date(thread_name: str | None) -> str | None:
    """The ISO meeting date at the end of a bot thread name ("… kokous 8.12.2026")."""
    m = _NAME_DATE.search(thread_name or "")
    if not m:
        return None
    try:
        return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


def find_poll(messages: list[dict], bot_id: str) -> dict | None:
    """The bot's attendance poll among a thread's messages."""
    for msg in messages:
        poll = msg.get("poll") or {}
        if str((msg.get("author") or {}).get("id")) == bot_id and \
                (poll.get("question") or {}).get("text") == QUESTION:
            return msg
    return None


def poll_open(msg: dict, now: datetime.datetime) -> bool:
    expiry = (msg.get("poll") or {}).get("expiry")
    if not expiry:
        return True
    return datetime.datetime.fromisoformat(expiry.replace("Z", "+00:00")) > now


def no_answer_id(msg: dict) -> int | None:
    for a in (msg.get("poll") or {}).get("answers") or []:
        if (a.get("poll_media") or {}).get("text") == NO:
            return a.get("answer_id")
    return None


def sent_pings(messages: list[dict], bot_id: str, poll_id: str) -> set[tuple[str, str]]:
    """(deputy, kind) of the bot's earlier replies to the poll; kind is certain or possible."""
    out = set()
    for msg in messages:
        ref = (msg.get("message_reference") or {}).get("message_id")
        if str((msg.get("author") or {}).get("id")) != bot_id or str(ref) != str(poll_id):
            continue
        m = _FIRST_MENTION.search(msg.get("content") or "")
        if m:
            out.add((m.group(1), "possible" if POSSIBLE in msg["content"] else "certain"))
    return out


def plan_personal(absent: list[str], deputy_of: dict[str, str]) -> list[tuple[str, str, str]]:
    """(deputy, "certain", absent member) for each absent member with a personal deputy."""
    return [(deputy_of[m], "certain", m) for m in absent if m in deputy_of]


def plan_ordered(absent: list[str], deputies: tuple[str, ...], declined: set[str],
                 n_off: int) -> list[tuple[str, str, str]]:
    """(deputy, kind, cause) down an ordered deputy list; `cause` is whose seat it is."""
    queue = list(absent)
    held, queue = queue[:n_off], queue[n_off:]  # seats an off-Discord deputy may fill
    plan = []
    for d in deputies:
        if queue:
            plan.append((d, "certain", queue.pop(0)))
        elif held and d in declined:
            # Invited with no certain seat left: an off-Discord deputy declined.
            plan.append((d, "certain", held.pop(0)))
        elif held:
            plan.append((d, "possible", held[0]))
            break
        else:
            break
        if d in declined:
            queue.insert(0, d)  # their seat passes to the next deputy
    return plan


def todo(plan: list[tuple[str, str, str]], sent: set[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """The planned pings not yet sent. A certain ping follows an earlier possible one."""
    return [(d, kind, cause) for d, kind, cause in plan
            if (d, kind) not in sent and (d, "certain") not in sent]


def ping_message(deputy: str, kind: str, cause: str, poll_id: str, off_names: tuple[str, ...]) -> dict:
    """A reply to the poll that notifies the deputy only; `cause` is shown, not notified."""
    text = f"<@{deputy}>, <@{cause}> ei pääse kokoukseen. "
    if kind == "possible":
        who = " ja ".join(off_names)
        pron = "Jos hän ei pääse" if len(off_names) == 1 else "Jos he eivät pääse"
        text += (f"{POSSIBLE}: {who}. {pron}, kutsu tulee sinulle. "
                 "Jos et pääse, vastaa yllä olevaan kyselyyn.")
    else:
        text += "Pääsetkö sinä? Vastaa yllä olevaan kyselyyn."
    return {"content": text,
            "message_reference": {"message_id": poll_id, "fail_if_not_exists": False},
            "allowed_mentions": {"parse": [], "users": [deputy], "replied_user": False}}
