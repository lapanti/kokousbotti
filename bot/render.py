# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""Turn a kuntapaatokset brief into one Discord forum post.

The whole brief fits in the starter message. Discord caps it at 2000 characters of `content`
and 6000 characters across all embeds (4096 per embed description), so `fit` sheds detail
deterministically: the lowest-signal items lose detail first, then drop out into a
"+N pykälää esityslistalla" line. Items are always shown in agenda order.

Each item's second line says in plain words why it may deserve attention: an earlier roll
call on the case, a dissent, a large sum, a theme that often goes to a vote, or earlier
handlings. Items with one of the first four get a 🔸. Wording follows kuntapaatokset's honesty
rules: raw JAA/EI/TYHJÄ totals, never "for"/"against", and a parser-flagged vote never shows
its totals.
"""

from __future__ import annotations

import re

from .brief import THEME_MIN_N, THEME_VOTED_SHARE  # one definition of "often goes to a vote"

CONTENT_MAX = 2000
DESCRIPTION_MAX = 4096
EMBEDS_TOTAL_MAX = 6000
SAFETY = 50  # headroom for Discord's own counting of multi-byte characters
TITLE_MAX = 90
BIG_AMOUNT = 100_000
MARK = "🔸"  # outside the BMP: two UTF-16 units, so `_size` counts it twice
LOST_MARK = "❗"  # the focus party's proposal lost a roll call on this case before
SECRET_MARK = "🔒"  # an agenda row with no item page, such as a salassa pidettävä asia

WEEKDAYS = ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"]

FOOTER = (
    "❗ = ehdotuksemme on hävinnyt äänestyksen aiemmin samassa asiassa.\n"
    "🔸 = asiasta äänestetty tai eriävä mielipide aiemmin, vähintään 100 000 € tai usein "
    "äänestetty aihepiiri.\n\nAutomaattinen koonti kuntapaatokset-datasta. Äänestysluvut ovat "
    "raakoja: JAA:n merkitys riippuu äänestysjärjestyksestä."
)


def fi_date(iso: str | None) -> str:
    if not iso:
        return "?"
    y, m, d = iso.split("-")
    return f"{int(d)}.{int(m)}.{y}"


def weekday(iso: str) -> str:
    import datetime

    return WEEKDAYS[datetime.date.fromisoformat(iso).weekday()]


def eur(value: float) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " M€"
    return f"{round(value):,}".replace(",", " ") + " €"


def _clean(title: str | None, limit: int = TITLE_MAX) -> str:
    text = (title or "").replace("[", "(").replace("]", ")").replace("*", "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _link(text: str, url: str | None, *, no_preview: bool = False) -> str:
    if not url:
        return text
    return f"[{text}](<{url}>)" if no_preview else f"[{text}]({url})"


# Genitive of a body name's head word, for "<Toimielimen> kokous d.m.yyyy" — the naming the
# group already uses for hand-made threads. Only the last word inflects:
# "Rakennus- ja ympäristölautakunta" -> "Rakennus- ja ympäristölautakunnan".
_GENITIVE = [
    ("kunta", "kunnan"),  # lautakunta, johtokunta, toimikunta
    ("hallitus", "hallituksen"),
    ("valtuusto", "valtuuston"),
    ("jaosto", "jaoston"),
    ("neuvosto", "neuvoston"),
]


def genitive(body: str) -> str | None:
    """The body name in the genitive, or None when the head word is not a known form
    (Swedish names, for instance) — those need `thread_name` in the config."""
    for nominative, gen in _GENITIVE:
        if body.lower().endswith(nominative):
            return body[: -len(nominative)] + gen
    return None


def thread_name(brief: dict, prefix: str | None = None) -> str:
    """`<prefix> d.m.yyyy`; the prefix defaults to "<genitive> kokous"."""
    m = brief["meeting"]
    if not prefix:
        gen = genitive(m["body"] or "")
        prefix = f"{gen} kokous" if gen else f"{m['body']} – kokous"
    return f"{prefix} {fi_date(m['date'])}"[:100]


_DATE_IN_NAME = re.compile(r"\b0?(\d{1,2})\.0?(\d{1,2})\.(?:\d{4})?")


def dedupe_key(name: str | None) -> str:
    """A thread name compared loosely: case, spacing, the year and leading zeros ignored,
    so a hand-made "Kunnanhallituksen kokous 6.10." matches the bot's "… 6.10.2026"."""
    text = " ".join((name or "").lower().split())
    return _DATE_IN_NAME.sub(lambda m: f"{int(m.group(1))}.{int(m.group(2))}", text).rstrip(". ")


_DAY_MONTH = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?!\d)")


def thread_keys(name: str | None, tags: list[str]) -> set[tuple]:
    """What an existing forum thread covers: its loose name, and (tag, day, month) for every
    date in the name. Hand-made threads are named freely ("Hallitus 5.10.", "Lautakunta ti 6.10.",
    "Kunnanvaltuusto 12.10.2026"), but carry the body's tag and the meeting date."""
    keys: set[tuple] = {("name", dedupe_key(name))}
    for d, m in _DAY_MONTH.findall(name or ""):
        if 1 <= int(d) <= 31 and 1 <= int(m) <= 12:
            keys |= {("tag", str(t), int(d), int(m)) for t in tags}
    return keys


def post_keys(name: str, tag: str, date: str) -> set[tuple]:
    """The keys a new post would claim; it already exists when any is taken. The year is not
    compared: only the newest archived threads are read, so a year-old one is out of view."""
    _, m, d = date.split("-")
    return {("name", dedupe_key(name)), ("tag", str(tag), int(d), int(m))}


def priority(item: dict) -> int:
    return (
        8 * bool(item.get("focus_lost"))
        + 4 * bool(item.get("contested_heuristic"))
        + 2 * bool((item.get("max_amount") or 0) >= BIG_AMOUNT)
        + bool(item.get("history"))
    )


def _totals(vote: dict) -> str:
    t = vote.get("totals") or {}
    return f"JAA {t.get('jaa', 0)} / EI {t.get('ei', 0)} / TYHJÄ {t.get('tyhja', 0)}"


def _vote_reason(item: dict) -> str | None:
    """The latest earlier roll call on the case, or on a matter with the same title."""
    for match, lead in (("case_no", "Asiasta äänestettiin aiemmin"), ("title", "Vastaavasta asiasta äänestettiin")):
        voted = next((h for h in item.get("history") or [] if h["match"] == match and h.get("votes")), None)
        if voted:
            where = f"{lead} ({voted['body']} {fi_date(voted['date'])})"
            vote = voted["votes"][0]
            # A parser-flagged vote is named but its totals are not repeated.
            return where if vote.get("suspect") else f"{where}: {_totals(vote)}"
    return None


def _theme_often_voted(item: dict) -> bool:
    n, voted = item.get("theme_n") or 0, item.get("theme_voted") or 0
    return item.get("theme") not in (None, "luokittelematon") and n >= THEME_MIN_N and voted / n >= THEME_VOTED_SHARE


def reasons(item: dict) -> tuple[list[str], list[str]]:
    """Plain-language notes for an item: (attention reasons, context). Attention reasons earn
    the 🔸; context only says the case has been handled before."""
    attention, context = [], []
    lost = item.get("focus_lost") or []
    if lost:
        last = lost[0]
        text = f"Ehdotuksemme hävisi äänestyksessä ({last['body']} {fi_date(last['date'])}"
        text += f": {last['proposer']})" if last.get("proposer") else ")"
        earlier = len({(r["date"], r.get("proposer")) for r in lost}) - 1
        if earlier:
            text += ", lisäksi kerran aiemmin" if earlier == 1 else f", lisäksi {earlier} kertaa aiemmin"
        attention.append(text)
    vote = _vote_reason(item)
    if vote:
        attention.append(vote)
    for d in (item.get("dissents") or [])[:1]:
        who = ", ".join(d.get("parties") or [])
        attention.append(f"Eriävä mielipide aiemmin ({d['body']} {fi_date(d['date'])}" + (f", {who})" if who else ")"))
    if (item.get("max_amount") or 0) >= BIG_AMOUNT:
        attention.append(f"Suurin mainittu summa {eur(item['max_amount'])}")
    if _theme_often_voted(item):
        attention.append(
            f"Aihepiiristä ({item['theme']}) äänestetty tällä kaudella {item['theme_voted']}/{item['theme_n']} kertaa"
        )
    # Same diaarinumero only: a title match without a vote is mostly a recurring heading.
    same_case = [h for h in item.get("history") or [] if h["match"] == "case_no"]
    if same_case:
        latest = same_case[0]
        text = f"Käsitelty aiemmin ({latest['body']} {fi_date(latest['date'])}"
        if latest.get("outcome") and latest["outcome"] != "tuntematon":
            text += f": {latest['outcome']}"
        text += ")"
        if len(same_case) > 1:
            text += f", yhteensä {len(same_case)} kertaa"
        context.append(text)
    return attention, context


def item_line(item: dict, level: int) -> str:
    """One agenda item at a detail level: 3 every note, 2 attention reasons, 1 the first
    reason, 0 the title alone. The 🔸 stays at every level."""
    if item.get("nonpublic"):
        # Listed by heading only, with no item page: nothing more is public to say.
        label = "salassa pidettävä" if item.get("ground") else "ei julkista asiasivua"
        return f"{SECRET_MARK} {_clean(item.get('title'))} *({label})*"
    # Routine items (laillisuus, tarkastajat, …): the title is all there is to say.
    attention, context = ([], []) if item.get("routine") else reasons(item)
    mark = f"{LOST_MARK} " if item.get("focus_lost") and not item.get("routine") else f"{MARK} " if attention else ""
    line = f"{mark}**§{item['ordinal']}** " + _link(_clean(item.get("title")), item.get("url"))
    notes = (attention + context) if level >= 3 else attention if level == 2 else attention[:1] if level == 1 else []
    return line + "".join(f"\n  ↳ {n}" for n in notes)


def _background(brief: dict) -> str:
    lines = []
    a = brief.get("alignment") or {}
    rows = a.get("rows") or []
    if rows and not all(r["low_n"] for r in rows):
        lines.append(
            f"**Samalla puolella kuin {a['focus']}** tässä toimielimessä tällä kaudella ({a['roll_calls']} äänestystä):"
        )
        lines.extend(f"• {r['party']} {round(100 * r['rate'])} % ({r['same']}/{r['total']})" for r in rows)
    return "\n".join(lines)


def _size(text: str) -> int:
    """Length as Discord may count it: UTF-16 code units, so 🔸 and other astral emoji are 2."""
    return len(text.encode("utf-16-le")) // 2


def _truncate(text: str, budget: int) -> str:
    """`text` cut to `budget` as `_size` counts it, ending in "…". Slicing by characters alone
    could overrun: an astral character such as 🔸 is one character but two units."""
    out = text[: max(budget - 1, 0)]
    while out and _size(out) > budget - 1:
        out = out[:-1]
    return out + "…"


def fit(items: list[dict], budget: int) -> str:
    """Agenda-order item lines within `budget` characters, shedding detail lowest-signal first."""
    body = list(items)
    level = {i["id"]: 0 if i.get("routine") or i.get("nonpublic") else 3 for i in body}
    dropped: set[str] = set()
    # Detail is shed first (routine items have none). Then items drop: routine ones first,
    # then lowest priority, later before earlier on a tie. A nonpublic row never drops: its
    # one line is all anyone outside the meeting learns of it.
    droppable = [i for i in body if not i.get("nonpublic")]
    order = sorted(droppable, key=lambda i: (not i.get("routine"), priority(i), -int(i["ordinal"] or 0)))

    def render() -> str:
        lines = [item_line(i, level[i["id"]]) for i in body if i["id"] not in dropped]
        if dropped:
            lines.append(f"+{len(dropped)} pykälää esityslistalla")
        return "\n".join(lines)

    text = render()
    while _size(text) > budget:
        victim = next((i for i in order if i["id"] not in dropped and level[i["id"]] > 0), None)
        if victim:
            level[victim["id"]] -= 1
        else:
            victim = next((i for i in order if i["id"] not in dropped), None)
            if victim is None:
                return _truncate(text, budget)
            dropped.add(victim["id"])
        text = render()
    return text


def full_message(brief: dict, members: tuple[str, ...]) -> dict:
    m = brief["meeting"]
    n = len(brief.get("items") or [])
    content = (
        f"**{m['body']}** – {weekday(m['date'])} {fi_date(m['date'])}\n"
        f"{_link('Esityslista', m.get('url'), no_preview=True)} · {n} pykälää"
    )
    if members:
        content += "\nVarsinaiset jäsenet: " + " ".join(f"<@{u}>" for u in members)
    content = content[:CONTENT_MAX]

    background = _background(brief)[:1800]
    title = "Pykälät"
    # Everything counts toward the 6000 total: both titles, both descriptions, the footer.
    budget = min(
        DESCRIPTION_MAX,
        EMBEDS_TOTAL_MAX - SAFETY - len(title) - len("Tausta") - _size(background) - _size(FOOTER),
    )
    embeds: list[dict] = [{"title": title, "description": fit(brief.get("items") or [], budget)}]
    if background:
        embeds.append({"title": "Tausta", "description": background, "footer": {"text": FOOTER}})
    else:
        embeds[0]["footer"] = {"text": FOOTER}
    return {
        "content": content,
        "embeds": embeds,
        "allowed_mentions": {"parse": [], "users": list(members)},
    }


def message(brief: dict, mode: str, members: tuple[str, ...]) -> dict:
    """Every body gets the same post; `short` (the focus party has no seat) mentions no one."""
    return full_message(brief, members if mode == "full" else ())


def embed_chars(msg: dict) -> int:
    total = 0
    for e in msg.get("embeds") or []:
        total += _size(e.get("title", "")) + _size(e.get("description", ""))
        total += _size((e.get("footer") or {}).get("text", ""))
    return total
