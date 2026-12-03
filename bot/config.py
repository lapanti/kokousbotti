# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""Bot configuration, read from the BOT_CONFIG environment variable (a GitHub secret).

Nothing deployment-specific lives in this repository: which municipality, which party, which
Discord server and which bodies all come from configuration. BOT_CONFIG is one line of JSON —
GitHub masks a multi-line secret line by line, which is unreliable — shaped like:

    {"municipality": "<kuntapaatokset config slug>", "guild_id": "…", "forum_id": "…",
     "focus": "<party code>",
     "bodies": {
       "<body-slug>": {"tag": "<forum tag id>", "mode": "full", "members": ["<user id>", …]},
       "<body-slug>": {"tag": "<forum tag id>", "mode": "short"},
       "<body-slug>": {"tag": "…", "mode": "full", "members": […], "thread_name": "<prefix>"}
     }}

Thread names are "<thread_name> d.m.yyyy"; without `thread_name` the prefix is the body name
in the genitive + " kokous" ("Kunnanhallituksen kokous").

`municipality` is a kuntapaatokset `config/municipalities/<slug>.yaml` slug. `focus` is the
party code (as kuntapaatokset normalises it) whose same-side shares the brief shows. Keys of
`bodies` are body slugs, the directory names under kuntapaatokset's data/<muni>/meetings/.
Only listed bodies are followed. `mode` is `full` (the focus party sits on the body: its
members are mentioned) or `short` (no representation: nobody is mentioned); the post is
otherwise the same.

Attendance poll: a `full` body with members gets a poll after its post. A member is a user id,
or `{"id": "…", "deputy": "<user id>"}` to have the personal deputy (henkilökohtainen
varajäsen) pinged when the member answers "En pääse". A council-style body whose deputies come
in order instead lists them:

    "deputies": ["<user id>", …],            # the group's deputies on Discord, in order
    "deputies_off_discord": ["<name>", …]     # deputies ahead of them who are not on Discord
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

MODES = ("full", "short")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class BodyConfig:
    tag: str | None
    mode: str
    members: tuple[str, ...] = ()
    thread_name: str | None = None  # e.g. "Ympäristölautakunnan kokous"; date is appended
    deputy_of: dict[str, str] = field(default_factory=dict)  # member id -> personal deputy id
    deputies: tuple[str, ...] = ()  # ordered deputies (council), on Discord
    deputies_off_discord: tuple[str, ...] = ()  # ordered deputies ahead of them, not on Discord

    @property
    def polls(self) -> bool:
        return self.mode == "full" and bool(self.members)


@dataclass(frozen=True)
class Config:
    municipality: str
    guild_id: str
    forum_id: str
    focus: str
    bodies: dict[str, BodyConfig] = field(default_factory=dict)


def parse(raw: str) -> Config:
    try:
        data = json.loads(raw)
    except ValueError:
        raise ConfigError("BOT_CONFIG is not valid JSON") from None
    try:
        bodies = {}
        for slug, b in data["bodies"].items():
            mode = b.get("mode", "full")
            if mode not in MODES:
                raise ConfigError(f"mode must be one of {MODES}")
            members, deputy_of = [], {}
            for m in b.get("members", []):
                if isinstance(m, dict):
                    members.append(str(m["id"]))
                    if m.get("deputy"):
                        deputy_of[str(m["id"])] = str(m["deputy"])
                else:
                    members.append(str(m))
            deputies = tuple(str(d) for d in b.get("deputies", []))
            if not all(i.isdigit() for i in [*members, *deputy_of.values(), *deputies]):
                raise ConfigError("members and deputies must be numeric Discord user ids")
            bodies[slug] = BodyConfig(
                tag=str(b["tag"]) if b.get("tag") else None,
                mode=mode,
                members=tuple(members),
                thread_name=b.get("thread_name"),
                deputy_of=deputy_of,
                deputies=deputies,
                deputies_off_discord=tuple(str(n) for n in b.get("deputies_off_discord", [])),
            )
        return Config(
            municipality=str(data["municipality"]),
            guild_id=str(data["guild_id"]),
            forum_id=str(data["forum_id"]),
            focus=str(data["focus"]),
            bodies=bodies,
        )
    except (KeyError, TypeError, AttributeError):
        raise ConfigError("BOT_CONFIG is missing municipality, guild_id, forum_id, focus or bodies") from None


def from_env(path: str | None = None) -> Config:
    """From a local file when `path` is given (local dry runs), else from BOT_CONFIG."""
    if path:
        with open(path, encoding="utf-8") as fh:
            return parse(fh.read())
    raw = os.environ.get("BOT_CONFIG")
    if not raw:
        raise ConfigError("BOT_CONFIG is not set")
    return parse(raw)
