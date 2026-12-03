# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
"""The bot's only output channel.

This repository is public, and so are its Actions logs. Everything printed here is readable
by anyone, so the log carries counters, HTTP status codes and exception type names only —
never a name, a Discord id, a meeting title, a message body or an API error body.
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
from collections.abc import Iterator

_SAFE_KEY = re.compile(r"^[a-z_]{1,40}$")


class LineCount(io.TextIOBase):
    """A text sink that keeps nothing but the number of lines written to it."""

    def __init__(self) -> None:
        super().__init__()
        self.lines = 0
        self._open_line = False

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        for ch in s:
            if ch == "\n":
                self.lines += 1
                self._open_line = False
            else:
                self._open_line = True
        return len(s)

    @property
    def total(self) -> int:
        """Lines, counting a last one without its newline."""
        return self.lines + self._open_line


@contextlib.contextmanager
def muted() -> Iterator[LineCount]:
    """Swallow everything library code prints to stdout or stderr, and count the lines.

    kuntapaatokset reports crawl problems with print(): item ids, portal URLs, attachment
    titles, unresolved surnames. That is fine on a terminal and not in a public log. Call
    counts() or error() only after the block: inside it they would be swallowed too."""
    sink = LineCount()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        yield sink


def counts(**values: int) -> None:
    """One line of integer counters, e.g. `uusia=1 postattu=1 tagi_puuttuu=0`."""
    parts = []
    for key, value in values.items():
        if not _SAFE_KEY.match(key) or not isinstance(value, int):
            raise ValueError("log.counts takes lowercase keys and int values only")
        parts.append(f"{key}={value}")
    print(" ".join(parts), flush=True)


def error(kind: str, status: int | None = None) -> None:
    """An error by kind (an exception class name) and optional HTTP status. No message text:
    exception messages can carry URLs, ids or response bodies."""
    kind = kind if _SAFE_KEY.match(kind.lower()) else "Error"
    print(f"virhe={kind}" + (f" status={status}" if status is not None else ""),
          file=sys.stderr, flush=True)
