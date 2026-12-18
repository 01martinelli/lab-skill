# lab-skill

A Claude Code skill that builds a real local lab on Docker (Elasticsearch, Kibana, Fleet Server, Elastic Agent, Logstash at the versions you name), tests competing explanations of a problem one change at a time, and shows the result in one HTML report. It is a personal project, not an Elastic product, and it comes with no support.

## You need

Claude Code (started at least once), Docker with a running engine and about 6 GiB of memory, and python3 3.9 or newer. macOS or Linux; on Windows use WSL2. Nothing to install with pip.

## Install

```sh
d=$(mktemp -d) && cd "$d" && curl -fsSLO https://github.com/01martinelli/lab-skill/releases/latest/download/lab-skill.tar.gz -O https://github.com/01martinelli/lab-skill/releases/latest/download/lab-skill.tar.gz.sha256 && shasum -a 256 -c lab-skill.tar.gz.sha256 && tar -xzf lab-skill.tar.gz && bash lab-skill-*/install.sh
```

On Linux without `shasum`, use `sha256sum -c`. The installer copies the skill to `~/.claude/skills/lab`, runs the skill's tests and its `doctor`, and tells you in plain words whether the computer is ready. Then type `/reload-skills` and `/lab` in Claude Code.

If a `lab` skill is already there and this installer did not put it there, it stops and changes nothing. Add `--replace` to the last command to move that copy to `~/.claude/skill-backups/` and install this one.

## Update

Run the install command again. The copy you have moves to `~/.claude/skill-backups/` and the new one takes its place. With an archive you already downloaded: `bash ~/.claude/skills/lab/.dist/install.sh --archive lab-skill.tar.gz`.

## Uninstall

```sh
bash ~/.claude/skills/lab/.dist/uninstall.sh
```

It keeps a copy in `~/.claude/skill-backups/`; add `--delete` to keep none.

## First use

In Claude Code, ask for a lab ("build a lab to test why X happens on 9.5.4"), or run the three commands yourself:

```sh
python3 -I ~/.claude/skills/lab/templates/run_lab.py new ~/labs/demo/lab/lab1   # create the lab
cd ~/labs/demo/lab/lab1                                                         # then edit run_lab.py
python3 -I run_lab.py plan                                                      # check the plan
python3 -I run_lab.py all                                                       # run it, report.html follows
python3 -I run_lab.py teardown --yes                                            # remove this lab's containers
```

`lab/SKILL.md` is the manual the agent follows; `lab/references/method.md` explains the method.

## What it never does

It sends, uploads and posts nothing. It touches only containers that carry its own lab prefix, and publishes ports on 127.0.0.1 only. It writes nothing into the skill folder. The installer uses no network and no sudo, and changes only `~/.claude/skills/lab` and `~/.claude/skill-backups/`.

## Where data lives

| What | Where |
|---|---|
| The skill | `~/.claude/skills/lab` (install record in `.dist/`) |
| Earlier copies | `~/.claude/skill-backups/` |
| Each lab | the folder you gave to `new` (`run_lab.py`, `labcore/`, `conf/`, `data/`, `results/`, `report.html`) |
| Registry of labs (prefix, ports, path) | `~/.config/elastic-lab/registry.json` (`LAB_HOME` moves it) |
| Lab memory (`remember`) | a `vault/` folder next to your lab folders (`LAB_VAULT` moves it) |

## Works without other skills

The lab needs no other skill. `SKILL.md` names kinds of companion skills (case reading, research, critique, fact check, KB, escalation); when your agent has none of them you do that step yourself and nothing fails. `gh` and `jq` are optional too, and `doctor` says so.

## More

- Repository: https://github.com/01martinelli/lab-skill
- Changes: [CHANGELOG.md](CHANGELOG.md). Data rules and reporting a problem: [SECURITY.md](SECURITY.md).
- Build a release from a checkout: `python3 build-release` (runs the tests and the leak gate, writes `dist/`).
