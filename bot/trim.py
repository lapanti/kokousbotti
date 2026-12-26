# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""Cut the decision history in data/<muni>/ down to what the bot reads. Offline.

The history serves one purpose here, the brief, which reads no body text, attachment lists or
individual votes from an earlier meeting. This public repository does not republish them:

  - minutes and past agendas keep the fields in the tuples below. The two things the brief
    derives from an item's sections, the case number and which parties filed a dissent, are
    stored in their place.
  - an agenda dated today or later stays whole: a run that failed to post it reads it from disk
    again. It is trimmed on the first run after the meeting.
  - a body whose slug is in data/<muni>/EXCLUDE (one per line) is dropped with its meetings.

Trimming is idempotent, so `python -m bot trim` runs after every sync and every crawl.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from kuntapaatokset.crawl import _slug
from kuntapaatokset.parse import parse_dissents

from .caseno import case_no_of

MEETING_FIELDS = ("id", "body", "date", "doctype", "url")
ITEM_FIELDS = ("id", "ordinal", "title", "url", "decision")
PROPOSAL_FIELDS = ("proposer", "party", "kind")
INITIATIVE_FIELDS = ("ref", "party", "name")
DIRECTION_FIELDS = ("winner", "jaa_label", "ei_label", "jaa_kind", "ei_kind")
OUTCOMES = ("jaa", "ei", "tyhja")


def _pick(d: dict, fields: tuple[str, ...]) -> dict:
    return {k: d[k] for k in fields if k in d}


def item_dissents(item: dict) -> list[dict]:
    """`[{"parties": [...]}]` per eriävä mielipide: as stored by a trim, else read from the
    sections."""
    if "dissents" in item:
        return item["dissents"]
    text = " ".join(str(v) for v in (item.get("sections") or {}).values())
    return [{"parties": d["parties"]} for d in parse_dissents(text)]


def trim_vote(vote: dict) -> dict:
    """Totals and per-party counts, without the voters' names."""
    out = {
        "totals": vote.get("totals") or {o: len(vote.get(o) or []) for o in OUTCOMES},
        "parties": vote.get("parties") or {},
    }
    if vote.get("suspect"):
        out["suspect"] = True
    if vote.get("direction"):
        out["direction"] = _pick(vote["direction"], DIRECTION_FIELDS)
    return out


def trim_item(item: dict) -> dict:
    out = _pick(item, ITEM_FIELDS)
    case = case_no_of(item)
    if case:
        out["case_no"] = case
    dissents = item_dissents(item)
    if dissents:
        out["dissents"] = dissents
    if item.get("votes"):
        out["votes"] = [trim_vote(v) for v in item["votes"]]
    if item.get("proposals"):
        out["proposals"] = [_pick(p, PROPOSAL_FIELDS) for p in item["proposals"]]
    if item.get("initiative"):
        # Every key, also when null: the item stays marked as an initiative.
        out["initiative"] = {k: item["initiative"].get(k) for k in INITIATIVE_FIELDS}
    return out


def trim_meeting(meeting: dict, today: str) -> dict:
    """`meeting` with the fields the brief reads; unchanged when it is an agenda still to come."""
    if meeting.get("doctype") != "Pöytäkirja" and (meeting.get("date") or "") >= today:
        return meeting
    return {**_pick(meeting, MEETING_FIELDS), "items": [trim_item(i) for i in meeting.get("items", [])]}


def excluded(root: Path) -> set[str]:
    path = root / "EXCLUDE"
    return set(path.read_text(encoding="utf-8").split()) if path.exists() else set()


def trim_dir(root: Path, today: str) -> dict[str, int]:
    """Trim one data/<muni>/ in place. Returns counters."""
    drop = excluded(root)
    bodies_path = root / "bodies.json"
    bodies = json.loads(bodies_path.read_text(encoding="utf-8"))
    kept = [b for b in bodies if _slug(b["name"]) not in drop]
    if len(kept) != len(bodies):
        _write(bodies_path, kept)
    for slug in drop:
        shutil.rmtree(root / "meetings" / slug, ignore_errors=True)
    trimmed = 0
    for path in sorted((root / "meetings").glob("*/*.json")):
        meeting = json.loads(path.read_text(encoding="utf-8"))
        out = trim_meeting(meeting, today)
        if out != meeting:
            _write(path, out)
            trimmed += 1
    return {"toimielimia_pois": len(bodies) - len(kept), "karsittu": trimmed}


def _write(path: Path, obj: object) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
