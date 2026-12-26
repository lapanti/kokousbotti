# AGENTS.md

Discord bot that opens a forum post for each new agenda of a followed municipal body, with a
deterministic brief built from [kuntapaatokset](https://github.com/lapanti/kuntapaatokset) data.
Python 3.12, REST only. See `README.md` (Finnish) for setup, use cases, modules, config, data and
the attendance poll.

## Toolchain

| Intent | Command |
|---|---|
| Install | `pip install -r requirements-dev.txt` (plus a `../kuntapaatokset` checkout on `PYTHONPATH`) |
| Tests | `PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests` |
| Lint and format | `ruff check bot tests` and `ruff format bot tests` |
| Shell | `shellcheck scripts/*.sh` |
| Types | `MYPYPATH=../kuntapaatokset mypy` |
| Preview a post | `python -m bot run --dry-run --config <config> --meeting <id>` |
| Forum tags | `python -m bot tags --config <config>` |
| Refresh history | `scripts/sync-data.sh <kuntapaatokset-checkout> <kunta>` (also sets `KUNTAPAATOKSET_REF`) |

CI (`.github/workflows/poll.yml`) runs `python -m bot run` four times a day and `polls` hourly, then
commits newly crawled meetings as `chore(data): meetings crawled <date>`, and last pings the
`HEALTHCHECK_URL` secret (`/fail` on a failed run) so a dead man's switch alerts on runs that
never start. `test.yml` runs lint, types and tests on every pull request and push to `main`.

## Rules

- Public repo: real config and the bot token never enter it (`config.json`, `.env` are ignored).
  Nothing municipality-, party- or server-specific in code; it all comes from config.
- Nothing from a real deployment in tests, examples or docs either: no server, channel, tag or
  user ids, member names, thread names or screenshots. Use made-up values, and never read
  `~/.config/kokousbotti/` as a source for them.
- The Actions log is public: all output goes through `bot/log.py` as counts, HTTP statuses and
  exception type names only — never ids, names, message bodies or API error bodies. `--dry-run`
  and `tags` stay refused under CI.
- Vote figures stay raw JAA/EI/TYHJÄ counts. The bot never infers who was "for" something.
- Output is deterministic: no LLM calls, no guessing. Post and poll copy is Finnish.
- `data/` is derived from public minutes; change it via CI or `sync-data.sh`, not by hand.
  Both run `python -m bot trim`, which keeps only the fields the bot reads: when the brief starts
  to read a new field from history, add it to `bot/trim.py` and sync again.
- Run the tests, `ruff check`, `ruff format` and `mypy` before every commit. Tests read only the made-up
  `tests/fixtures/data` (`tests/fixture.py`), never `data/`; a test module imports `tests.fixture`.

## Git

- Feature branch off up-to-date `main`; never commit on `main`. Linear history (rebase, no merge commits).
- Commits are GPG-signed; never pass `--no-gpg-sign`. Check with `git log --format='%G? %s'` (`G` = good).
- Conventional Commits `type(scope): description` (scopes in use: `brief`, `render`, `attendance`,
  `dedupe`, `ci`, `data`); one concern per commit.
- Trailer on every AI commit: `Co-Authored-By: <model name> <noreply@anthropic.com>`.
