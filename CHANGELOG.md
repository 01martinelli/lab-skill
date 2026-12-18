# Changelog - lab skill

The version lives in `version:` in `lab/SKILL.md` and in `SKILL_VERSION` in `lab/templates/labcore/__init__.py`; `build-release` stops when they differ or when the entry below is missing. PATCH is a fix, MINOR adds a command or changes what the skill writes, MAJOR changes the meaning of a command, a state field or a path. A published version never changes.

## [Unreleased]

## [0.6.0] - 2026-12-18

First public release.
- What it is: `run_lab.py` (the lab file) plus the `labcore/` engine, fast and full mode, `doctor`, the live report, `handoff`, `lint`, `package` with a content check, lab memory in a vault.
- Install: one command, see README.md. The installer backs up an existing copy, runs the tests and `doctor`.
- Where state lives: the registry in `~/.config/elastic-lab/`, lab memory in a `vault/` folder. Nothing is written into the skill folder.
- Coming from a copy older than 0.5.0: lab memory that was kept inside the skill folder is not carried over. It stays in the backup the installer makes.
