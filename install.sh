#!/usr/bin/env bash
# install.sh - install or upgrade the "lab" Claude Code skill.
#
#   bash install.sh                         install from the release folder this script sits in
#   bash install.sh --archive FILE.tar.gz   verify FILE.tar.gz against FILE.tar.gz.sha256, then install from it
#
# What it does, and nothing else:
#   - checks python3 (3.9 or newer) and that the Claude Code folder exists
#   - copies the skill to <claude folder>/skills/lab            (default claude folder: ~/.claude)
#   - if a lab skill is already there, moves it to <claude folder>/skill-backups/ first, and says so
#   - runs the skill's own tests and its `doctor` from the installed copy, and prints the result
# It uses no network and no sudo. It never touches other skills, settings, plugins, your lab folders,
# the lab registry (~/.config/elastic-lab) or any Docker container.
#
# Options
#   --target DIR        use DIR instead of ~/.claude (the skill goes to DIR/skills/lab)
#   --archive FILE      install from a release archive instead of this folder
#   --sha256 HEX        expected SHA-256 of --archive, when the .sha256 file is not beside it
#   --replace           replace a lab skill that this installer did not install (it is backed up first)
#   --allow-downgrade   install even when the installed version is newer
#   --no-selftest       do not run the skill tests after installing
#   --dry-run           run the checks and say what would happen, change nothing
#   -h, --help          show this text
#
# Exit codes: 0 done or nothing to do, 1 wrong usage, 2 a requirement is missing, 3 refused to touch what is
# installed, 4 installed but the skill tests failed, 5 a file did not match its checksum.

set -euo pipefail

SKILL=lab
MIN_PY_MAJOR=3
MIN_PY_MINOR=9

say()  { printf '%s\n' "$*"; }
ok()   { printf '  [ok]   %s\n' "$*"; }
note() { printf '  [note] %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
stop() { code=$1; shift; printf '\n  [stop] %s\n' "$1" >&2; shift; for line in "$@"; do printf '         %s\n' "$line" >&2; done; exit "$code"; }

usage() { sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; }

sha_of() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else stop 2 "No SHA-256 tool found (shasum or sha256sum). Cannot verify the files, so nothing was installed."
  fi
}

# verify_tree DIR SUMS: every file listed in SUMS must exist under DIR with that SHA-256.
verify_tree() {
  local dir=$1 sums=$2 hash path bad=0
  while read -r hash path; do
    [ -n "$hash" ] || continue
    if [ ! -f "$dir/$path" ] || [ "$(sha_of "$dir/$path")" != "$hash" ]; then bad=1; break; fi
  done < "$sums"
  return $bad
}

version_of_installed() {
  local dir=$1 v=""
  if [ -f "$dir/.dist/VERSION" ]; then v=$(head -n 1 "$dir/.dist/VERSION" | tr -d '[:space:]'); fi
  if [ -z "$v" ] && [ -f "$dir/SKILL.md" ]; then
    v=$(awk '/^version:/ {gsub(/["\047]/, "", $2); print $2; exit}' "$dir/SKILL.md")
  fi
  printf '%s' "${v:-unknown}"
}

# run_doctor PY DEST: the skill's own first-run check, read-only. Prints its lines and one plain sentence.
run_doctor() {
  local py=$1 dest=$2 log rc=0 verdict
  log=$(mktemp "${TMPDIR:-/tmp}/lab-skill-doctor.XXXXXX")
  LAB_NO_OPEN=1 LAB_SKILL_DIR="$dest" "$py" -I -B "$dest/templates/run_lab.py" doctor >"$log" 2>&1 || rc=$?
  say ""
  say "Doctor (is this computer ready to run a lab?)"
  sed 's/^/  /' "$log"
  verdict=$(grep -E '^(ready|ready with warnings|not ready: .*)$' "$log" | tail -n 1 || true)
  rm -f "$log"
  case "$verdict" in
    ready)                 say "Result: ready. You can run a lab now." ;;
    "ready with warnings") say "Result: ready, with warnings. A lab can run; read the WARN lines above." ;;
    "not ready"*)          say "Result: the skill is installed, but this computer is ${verdict}."
                           say "        Fix each FAIL line above (the arrow says how), then check again:"
                           say "        python3 -I $dest/templates/run_lab.py doctor" ;;
    *)                     say "Result: doctor did not finish (exit $rc). The skill is installed; run it yourself to see why:"
                           say "        python3 -I $dest/templates/run_lab.py doctor" ;;
  esac
}

closing() {
  local dest=$1 target=$2 t_opt=""
  [ "$target" = "$HOME/.claude" ] || t_opt=" --target $target"
  say ""
  say "Next steps"
  say "  1. Open Claude Code. In a session that is already open, type /reload-skills."
  say "  2. Type /lab, or ask: \"build a lab for this case\"."
  [ -z "$t_opt" ] || say "  Note: with a custom target, set LAB_SKILL_DIR=$dest so that labs find the skill."
  say "Update:     run the install command of the new release, or: bash $dest/.dist/install.sh --archive FILE.tar.gz$t_opt"
  say "Uninstall:  bash $dest/.dist/uninstall.sh$t_opt"
}

main() {
  local target="${LAB_SKILL_TARGET:-$HOME/.claude}" archive="" want_sha="" downgrade=0 selftest=1 dry=0 replace=0
  local passthru=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --target)           [ $# -ge 2 ] || stop 1 "--target needs a folder."; target=$2; passthru+=("$1" "$2"); shift 2 ;;
      --archive)          [ $# -ge 2 ] || stop 1 "--archive needs a file."; archive=$2; shift 2 ;;
      --sha256)           [ $# -ge 2 ] || stop 1 "--sha256 needs a value."; want_sha=$2; shift 2 ;;
      --replace)          replace=1; passthru+=("$1"); shift ;;
      --allow-downgrade)  downgrade=1; passthru+=("$1"); shift ;;
      --no-selftest)      selftest=0; passthru+=("$1"); shift ;;
      --dry-run)          dry=1; passthru+=("$1"); shift ;;
      -h|--help)          usage; exit 0 ;;
      *)                  stop 1 "Unknown option: $1" "Run: bash install.sh --help" ;;
    esac
  done

  # ---- archive mode: verify the checksum, unpack to a temp folder, hand over to the installer inside it ----
  if [ -n "$archive" ]; then
    [ -f "$archive" ] || stop 1 "Archive not found: $archive"
    if [ -z "$want_sha" ]; then
      [ -f "$archive.sha256" ] || stop 5 "No checksum for this archive." \
        "Put $(basename "$archive").sha256 in the same folder, or pass --sha256 with the value from the release page." \
        "Nothing was installed."
      want_sha=$(awk '{print $1; exit}' "$archive.sha256")
    fi
    local got; got=$(sha_of "$archive")
    if [ "$got" != "$(printf '%s' "$want_sha" | tr 'A-F' 'a-f')" ]; then
      stop 5 "The archive does not match its checksum. It may be incomplete or changed." \
        "expected $want_sha" "got      $got" "Download it again. Nothing was installed."
    fi
    say "Archive checksum matches ($got)."
    local tmp; tmp=$(mktemp -d "${TMPDIR:-/tmp}/lab-skill-install.XXXXXX")
    if ! tar -xzf "$archive" -C "$tmp"; then rm -rf "$tmp"; stop 5 "Could not unpack $archive. Nothing was installed."; fi
    local inner; inner=$(find "$tmp" -mindepth 2 -maxdepth 2 -name install.sh | head -n 1)
    if [ -z "$inner" ]; then rm -rf "$tmp"; stop 5 "This archive is not a lab skill release (no install.sh inside). Nothing was installed."; fi
    LAB_INSTALL_TMP="$tmp" exec bash "$inner" ${passthru[@]+"${passthru[@]}"}
  fi

  local here; here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  if [ -n "${LAB_INSTALL_TMP:-}" ]; then
    case "$LAB_INSTALL_TMP" in */lab-skill-install.*) trap 'rm -rf "$LAB_INSTALL_TMP"' EXIT ;; esac
  fi
  if [ ! -f "$here/$SKILL/SKILL.md" ] || [ ! -f "$here/SHA256SUMS" ] || [ ! -f "$here/VERSION" ]; then
    stop 1 "This script must run from an unpacked lab skill release (the folder that holds lab/, VERSION and SHA256SUMS)," \
           "or with --archive FILE.tar.gz. A git checkout is not a release: run 'python3 build-release' first."
  fi
  local new_ver; new_ver=$(head -n 1 "$here/VERSION" | tr -d '[:space:]')
  local dest="$target/skills/$SKILL" backups="$target/skill-backups"

  say "lab skill $new_ver - installer"
  say "Checking this computer"

  # ---- 1. the release itself is intact ----
  local listed found
  listed=$(grep -c . "$here/SHA256SUMS" || true)
  found=$(find "$here/$SKILL" -type f | wc -l | tr -d ' ')
  if [ "$listed" != "$found" ] || ! verify_tree "$here" "$here/SHA256SUMS"; then
    stop 5 "The release files do not match their checksums (SHA256SUMS). Unpack the archive again. Nothing was installed."
  fi
  ok "Release files are intact ($found files)."

  # ---- 2. python3 ----
  local py="${LAB_PYTHON:-python3}" pyver=""
  if ! command -v "$py" >/dev/null 2>&1; then
    stop 2 "python3 was not found. The lab skill runs its labs with Python $MIN_PY_MAJOR.$MIN_PY_MINOR or newer." \
           "Install it (macOS: 'xcode-select --install' or 'brew install python'; Linux: your package manager)," \
           "open a new terminal and run this installer again. Nothing was installed."
  fi
  if ! pyver=$("$py" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null) || [ -z "$pyver" ]; then
    stop 2 "python3 exists but does not run. On macOS this means the Command Line Tools are missing:" \
           "run 'xcode-select --install', wait for it to finish, then run this installer again. Nothing was installed."
  fi
  local pymaj pymin
  pymaj=$(printf '%s' "$pyver" | cut -d. -f1); pymin=$(printf '%s' "$pyver" | cut -d. -f2)
  if [ "$pymaj" -lt "$MIN_PY_MAJOR" ] || { [ "$pymaj" -eq "$MIN_PY_MAJOR" ] && [ "$pymin" -lt "$MIN_PY_MINOR" ]; }; then
    stop 2 "python3 is version $pyver. The lab skill needs $MIN_PY_MAJOR.$MIN_PY_MINOR or newer." \
           "Install a newer Python, open a new terminal and run this installer again. Nothing was installed."
  fi
  ok "python3 $pyver."

  # ---- 3. where it goes, and what is there now ----
  if [ ! -d "$target" ]; then
    stop 2 "The Claude Code folder was not found: $target" \
           "Install Claude Code and start it once, then run this installer again." \
           "(To install somewhere else on purpose, pass --target DIR with a folder that exists.) Nothing was installed."
  fi
  if [ -L "$dest" ]; then
    stop 3 "$dest is a link to $(readlink "$dest")." \
           "Another tool manages that copy. Remove it with that tool first." \
           "Nothing was changed."
  fi
  if [ -e "$dest" ] && [ ! -d "$dest" ]; then
    stop 3 "$dest exists and is not a folder. Move it away and run this again. Nothing was changed."
  fi

  local old_ver="" backup=""
  if [ -d "$dest" ]; then
    old_ver=$(version_of_installed "$dest")
    if [ "$old_ver" = "$new_ver" ] && [ -f "$dest/.dist/INSTALLED" ] && [ -f "$dest/.dist/SHA256SUMS" ] \
       && cmp -s "$dest/.dist/SHA256SUMS" "$here/SHA256SUMS" && verify_tree "$dest/.." "$here/SHA256SUMS"; then
      say ""
      say "lab skill $new_ver is already installed in $dest and its files are intact. Nothing to do."
      [ "$dry" -eq 1 ] || run_doctor "$py" "$dest"
      closing "$dest" "$target"
      exit 0
    fi
    if [ ! -f "$dest/.dist/INSTALLED" ] && [ "$replace" -ne 1 ]; then
      stop 3 "A lab skill (version $old_ver) is already in $dest, and this installer did not put it there." \
             "It may hold your own changes, so it was not touched. To replace it, run again with --replace:" \
             "that copy is then moved, whole, to $backups/ before the new one is installed." \
             "Nothing was changed."
    fi
    local order
    order=$("$py" -c '
import sys
try:
    a, b = [tuple(int(x) for x in v.split(".")) for v in sys.argv[1:3]]
    print("older" if a < b else ("newer" if a > b else "same"))
except ValueError:
    print("unknown")' "$new_ver" "$old_ver")
    if [ "$order" = older ] && [ "$downgrade" -ne 1 ]; then
      stop 3 "Version $old_ver is installed and this release is $new_ver, which is older." \
             "Nothing was changed. To go back on purpose, run again with --allow-downgrade."
    fi
    local stamp n=1; stamp=$(date +%Y%m%d-%H%M%S)
    backup="$backups/$SKILL-$old_ver-$stamp"
    while [ -e "$backup" ]; do n=$((n + 1)); backup="$backups/$SKILL-$old_ver-$stamp-$n"; done
    case "$order" in
      same)  note "Version $old_ver is installed but its files differ from this release. It will be replaced." ;;
      older) note "Going back from $old_ver to $new_ver, as asked." ;;
      *)     note "Version $old_ver is installed. It will be replaced by $new_ver." ;;
    esac
    note "The installed copy will be kept, whole, in $backup"
  else
    ok "No lab skill installed yet in $target/skills."
  fi

  if [ "$dry" -eq 1 ]; then
    say ""
    say "Dry run: nothing was changed. Without --dry-run this would install lab skill $new_ver to $dest."
    exit 0
  fi

  # ---- 4. stage the new copy outside skills/, then swap ----
  mkdir -p "$target/skills" "$backups"
  local stage="$backups/.staging-$SKILL-$$"
  rm -rf "$stage"
  cp -R "$here/$SKILL" "$stage"
  mkdir -p "$stage/.dist"
  cp "$here/VERSION" "$here/SHA256SUMS" "$here/install.sh" "$here/uninstall.sh" "$stage/.dist/"
  [ -f "$here/CHANGELOG.md" ] && cp "$here/CHANGELOG.md" "$stage/.dist/"
  chmod 755 "$stage/.dist/install.sh" "$stage/.dist/uninstall.sh"
  printf 'version=%s\ninstalled=%s\nprevious=%s\n' "$new_ver" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${old_ver:-none}" > "$stage/.dist/INSTALLED"

  if [ -n "$backup" ] && ! mv "$dest" "$backup"; then
    rm -rf "$stage"
    stop 3 "Could not move the installed copy to $backup. Nothing was changed."
  fi
  if ! mv "$stage" "$dest"; then
    [ -n "$backup" ] && mv "$backup" "$dest"
    rm -rf "$stage"
    stop 3 "Could not put the new copy in place. The previous copy was put back. Nothing was changed."
  fi

  say ""
  say "Installed lab skill $new_ver in $dest"
  [ -z "$backup" ] || say "  Previous copy ($old_ver): $backup"

  # ---- 5. the skill's own tests, from the installed copy ----
  local rc=0
  if [ "$selftest" -eq 1 ] && [ -f "$dest/tests/test_lab.py" ]; then
    local log; log=$(mktemp "${TMPDIR:-/tmp}/lab-skill-selftest.XXXXXX")
    if (cd "$dest" && LAB_NO_OPEN=1 "$py" -I -B tests/test_lab.py) >"$log" 2>&1; then
      say "  Self-test: $(grep -E '^Ran [0-9]+ tests' "$log" | tail -n 1) - OK"
    else
      rc=4
      say ""
      say "  [warn] The skill's self-test FAILED on this computer. Last lines:"
      tail -n 12 "$log" | sed 's/^/         /'
      say "  The skill is installed, but report this before you rely on it (send the lines above)."
      [ -z "$backup" ] || say "  To go back: bash $dest/.dist/uninstall.sh --delete, then mv \"$backup\" \"$dest\""
    fi
    rm -f "$log"
  fi

  # ---- 6. doctor, then what to do next ----
  run_doctor "$py" "$dest"
  closing "$dest" "$target"
  exit $rc
}

main "$@"
