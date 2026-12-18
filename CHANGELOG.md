# Changelog - lab skill

The version lives in `version:` in `lab/SKILL.md` and in `SKILL_VERSION` in `lab/templates/labcore/__init__.py`; `build-release` stops when they differ or when the entry below is missing. PATCH is a fix, MINOR adds a command or changes what the skill writes, MAJOR changes the meaning of a command, a state field or a path. A published version never changes.

## [Unreleased]

## [0.6.1] - 2026-12-18

- Fix: `write_summary` given a plain string for `summary`, `answer`, `limits`, `hold` or `next_steps` made the report draw one letter per line. These fields are lists of lines; a single string is now accepted and stored as one line. The docstring and `references/deliverables.md` say so, and a test covers it.

- Fix: the report could stay closed when the main session ran steps in the background with `LAB_NO_OPEN=1`. SKILL.md now limits that variable to tests and sub-agents and asks for `open` right after the first `render`; a step run with it set now prints `!! report NOT opened yet` until the report has been opened once.

## [0.6.0] - 2026-12-18

First public release.
- What it is: `run_lab.py` (the lab file) plus the `labcore/` engine, fast and full mode, `doctor`, the live report, `handoff`, `lint`, `package` with a content check, lab memory in a vault.
- Install: one command, see README.md. The installer backs up an existing copy, runs the tests and `doctor`.
- Where state lives: the registry in `~/.config/elastic-lab/`, lab memory in a `vault/` folder. Nothing is written into the skill folder.
- Coming from a copy older than 0.5.0: lab memory that was kept inside the skill folder is not carried over. It stays in the backup the installer makes.
