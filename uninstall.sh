#!/usr/bin/env bash
# uninstall.sh - remove the "lab" Claude Code skill that install.sh installed.
#
#   bash uninstall.sh              move <claude folder>/skills/lab to <claude folder>/skill-backups/
#   bash uninstall.sh --delete     delete it instead of keeping a copy
#
# It removes only <claude folder>/skills/lab (default claude folder: ~/.claude). It does not touch other
# skills, settings, earlier backups, the lab registry (~/.config/elastic-lab), lab folders, vaults or Docker
# containers.
# Tear your labs down first: in each lab folder run  python3 -I run_lab.py teardown --yes
#
# Options
#   --target DIR   use DIR instead of ~/.claude
#   --delete       delete the skill folder instead of moving it to skill-backups/
#   --force        also remove a lab skill that this installer did not install (no .dist/INSTALLED inside)
#   -h, --help     show this text
#
# Exit codes: 0 removed or nothing to remove, 1 wrong usage, 3 refused.

set -euo pipefail

SKILL=lab
say()  { printf '%s\n' "$*"; }
stop() { code=$1; shift; printf '\n  [stop] %s\n' "$1" >&2; shift; for line in "$@"; do printf '         %s\n' "$line" >&2; done; exit "$code"; }
usage() { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; }

main() {
  local target="${LAB_SKILL_TARGET:-$HOME/.claude}" delete=0 force=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --target)  [ $# -ge 2 ] || stop 1 "--target needs a folder."; target=$2; shift 2 ;;
      --delete)  delete=1; shift ;;
      --force)   force=1; shift ;;
      -h|--help) usage; exit 0 ;;
      *)         stop 1 "Unknown option: $1" "Run: bash uninstall.sh --help" ;;
    esac
  done

  local dest="$target/skills/$SKILL" backups="$target/skill-backups"
  if [ -L "$dest" ]; then
    stop 3 "$dest is a link to $(readlink "$dest")." \
           "Another tool manages that copy. Remove it with that tool. Nothing was changed."
  fi
  if [ ! -e "$dest" ]; then
    say "The lab skill is not installed in $target/skills. Nothing to do."
    exit 0
  fi
  if [ ! -d "$dest" ]; then
    stop 3 "$dest is not a folder. Nothing was changed."
  fi
  if [ ! -f "$dest/.dist/INSTALLED" ] && [ "$force" -ne 1 ]; then
    stop 3 "$dest was not installed by this installer (no .dist/INSTALLED inside)." \
           "Nothing was changed. To remove it anyway, run again with --force."
  fi

  local ver=unknown
  if [ -f "$dest/.dist/VERSION" ]; then ver=$(head -n 1 "$dest/.dist/VERSION" | tr -d '[:space:]'); fi

  if [ "$delete" -eq 1 ]; then
    rm -rf "$dest"
    say "Removed lab skill $ver from $dest (deleted, no copy kept)."
  else
    mkdir -p "$backups"
    local stamp n=1 keep; stamp=$(date +%Y%m%d-%H%M%S)
    keep="$backups/$SKILL-$ver-uninstalled-$stamp"
    while [ -e "$keep" ]; do n=$((n + 1)); keep="$backups/$SKILL-$ver-uninstalled-$stamp-$n"; done
    mv "$dest" "$keep"
    say "Removed lab skill $ver from $dest."
    say "A copy is in $keep"
    say "Delete it when you no longer need it: rm -rf \"$keep\""
  fi
  say "In an open Claude Code session, type /reload-skills."
  say "Not touched: other skills, earlier copies in $backups, the lab registry (~/.config/elastic-lab), your lab folders,"
  say "vaults and Docker containers. Labs that still run: python3 -I run_lab.py teardown --yes in each lab folder."
  exit 0
}

main "$@"
