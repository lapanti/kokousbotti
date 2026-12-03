# AGENTS.md

Discord bot that opens a forum post for each new agenda of a followed municipal body, with a
deterministic brief built from [kuntapaatokset](https://github.com/lapanti/kuntapaatokset) data.
Python 3.12, REST only. See `README.md` (Finnish) for modules, config, data and the attendance poll.

## Toolchain

| Intent | Command |
|---|---|
| Install | `pip install -r requirements.txt` (plus a `../kuntapaatokset` checkout on `PYTHONPATH`) |
| Tests | `PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests` |
| Preview a post | `python -m bot run --dry-run --config <config> --meeting <id>` |
| Forum tags | `python -m bot tags --config <config>` |
| Refresh history | `scripts/sync-data.sh <kuntapaatokset-checkout> <kunta>` |

CI (`.github/workflows/poll.yml`) runs `python -m bot run` four times a day and `polls` hourly, then
commits newly crawled meetings as `chore(data): meetings crawled <date>`.

## Rules

- Public repo: real config and the bot token never enter it (`config.json`, `.env` are ignored).
  Nothing municipality-, party- or server-specific in code; it all comes from config.
- The Actions log is public: the bot prints counts only. Keep it that way.
- Vote figures stay raw JAA/EI/TYHJÄ counts. The bot never infers who was "for" something.
- Output is deterministic: no LLM calls, no guessing. Post and poll copy is Finnish.
- `data/` is derived from public minutes; change it via CI or `sync-data.sh`, not by hand.
- Run the tests before every commit.

## Git

- Feature branch off up-to-date `main`; never commit on `main`. Linear history (rebase, no merge commits).
- Commits are GPG-signed; never pass `--no-gpg-sign`. Check with `git log --format='%G? %s'` (`G` = good).
- Conventional Commits `type(scope): description` (scopes in use: `brief`, `render`, `attendance`,
  `dedupe`, `ci`, `data`); one concern per commit.
- Trailer on every AI commit: `Co-Authored-By: <model name> <noreply@anthropic.com>`.
