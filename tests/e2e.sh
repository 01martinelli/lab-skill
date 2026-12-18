#!/usr/bin/env bash
# End-to-end test of build-release, install.sh and uninstall.sh. Everything happens in a scratch folder: HOME is
# pointed at a temp folder for every install, and the last test checks that the real Claude folder was not touched.
#   bash tests/e2e.sh /path/to/empty/scratch/folder
# No container is started. Docker is only asked what exists (doctor, `new`). About 4 minutes.
set -u
[ $# -ge 1 ] || { echo "usage: bash tests/e2e.sh SCRATCH_DIR"; exit 1; }
mkdir -p "$1"; S=$(cd "$1" && pwd); E=$(cd "$(dirname "$0")/.." && pwd)
export LAB_NO_OPEN=1
REAL_HOME=$HOME; REAL=$REAL_HOME/.claude
PASS=0; FAIL=0
t()  { printf '\n===== %s =====\n' "$*"; }
ck() { if eval "$2"; then PASS=$((PASS+1)); echo "  PASS: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1"; fi; }
tree_hash() { (cd "$1" 2>/dev/null && find . -type f -not -path '*/__pycache__/*' -print0 | sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-16) || echo none; }
real_state() {
  printf 'claude: %s\n' "$(ls -a "$REAL" | tr '\n' ' ')"
  printf 'skills: %s\n' "$(ls -a "$REAL/skills" 2>&1 | tr '\n' ' ')"
  printf 'skills/lab: %s\n' "$(tree_hash "$REAL/skills/lab")"
  printf 'skill-backups: %s\n' "$(ls -a "$REAL/skill-backups" 2>&1 | tr '\n' ' ')"
  printf 'lab registry: %s\n' "$(ls -a "$REAL_HOME/.config/elastic-lab" 2>&1 | tr '\n' ' ')"
}
real_before=$(real_state)
copy_repo() { rm -rf "$1"; mkdir -p "$1"; (cd "$E" && tar -cf - --exclude ./dist --exclude '__pycache__' --exclude .git --exclude 'KB-*.md' --exclude OWNER-CHECKLIST.md --exclude .DS_Store .) | (cd "$1" && tar -xf -); }
build() { python3 -I -B "$1/build-release" --allow-placeholders --out "$2"; }

# --- prepare: the real release, and a fake 0.7.0 built from a copy of the repository, for the upgrade tests ---
rm -rf "$S/dist" "$S/dist-b" "$S/dist7" "$S/repo7" "$S/gate" "$S/run"
t "G1 release gate on the real tree, twice: same SHA-256"
build "$E" "$S/dist" | tee "$S/build.log"; rc=${PIPESTATUS[0]}
ck "build exit 0" "[ $rc -eq 0 ]"
V=$(sed -n 's/^lab skill \([0-9.]*\)$/\1/p' "$S/build.log"); NTESTS=$(sed -n 's/.*Ran \([0-9]*\) tests - OK.*/\1/p' "$S/build.log")
ck "the skill's unit tests ran in the gate ($NTESTS tests)" "[ -n \"$NTESTS\" ] && [ \"$NTESTS\" -gt 100 ]"
build "$E" "$S/dist-b" >/dev/null
ck "two builds, same SHA-256" "[ -n \"$V\" ] && cmp -s $S/dist/lab-skill-$V.tar.gz $S/dist-b/lab-skill-$V.tar.gz"
ck "versioned and unversioned archive are the same bytes, both checksums verify" "cmp -s $S/dist/lab-skill-$V.tar.gz $S/dist/lab-skill.tar.gz && (cd $S/dist && shasum -a 256 -c lab-skill-$V.tar.gz.sha256 >/dev/null && shasum -a 256 -c lab-skill.tar.gz.sha256 >/dev/null)"
ck "archive holds the new layout and nothing local" "tar -tzf $S/dist/lab-skill.tar.gz | grep -q 'lab/templates/labcore/report_ui.html' && tar -tzf $S/dist/lab-skill.tar.gz | grep -q 'lab/templates/run_lab.py' && ! tar -tzf $S/dist/lab-skill.tar.gz | grep -Eq 'lab-index|__pycache__|OWNER-CHECKLIST|KB-|build-release|\.DS_Store'"
python3 -I -B "$E/build-release" --check >"$S/gate.log" 2>&1; rc=$?
if grep -q '{RELEASE_URL}\|{REPO_URL}\|{KB_URL}' "$E/README.md"; then
  ck "placeholders left in README.md stop a build without --allow-placeholders" "[ $rc -eq 1 ] && grep -q 'placeholders' $S/gate.log"
else
  ck "no placeholders left: the plain gate passes" "[ $rc -eq 0 ]"
fi

t "G2 release gate refuses doctored trees (each on its own copy)"
gate_fails() {   # name, expected text, command that doctors the copy in $S/gate
  copy_repo "$S/gate"; (cd "$S/gate" && eval "$3")
  python3 -I -B "$S/gate/build-release" --allow-placeholders --out "$S/gate/dist" >"$S/gate.log" 2>&1; local rc=$?
  ck "$1: build stops" "[ $rc -eq 1 ] && grep -q '$2' $S/gate.log && [ ! -e $S/gate/dist ]"
}
gate_fails "a file that is not in the manifest" "not in release-manifest.txt" "echo x > lab/references/notes.md"
gate_fails "lab memory inside the skill" "not in release-manifest.txt" "echo '{}' > lab/references/lab-index.jsonl"
gate_fails "a home folder path" "home folder path" "printf 'see /%s/someone/cases\n' Users >> lab/references/method.md"
gate_fails "a linux home folder path" "home folder path" "printf 'see /%s/someone/cases\n' home >> lab/SKILL.md"
gate_fails "a case number" "case number" "printf 'as in case 0%s\n' 2345678 >> lab/references/stack-recipes.md"
gate_fails "an e-mail address" "e-mail address" "printf 'ask someone%scorp.io\n' @ >> README.md"
gate_fails "a token (the skill's leak scanner)" "scanner: API key or bearer token" "printf 'Authorization: %s abcDEF123456ghiJKL789mnoPQR\n' Bearer >> lab/references/method.md"
gate_fails "a failing unit test" "skill tests fail" "printf 'raise SystemExit(3)\n' > t.py && cat lab/tests/test_lab.py >> t.py && mv t.py lab/tests/test_lab.py"
gate_fails "SKILL.md and labcore disagree on the version" "must be the same" "sed -i.bak 's/^version: .*/version: 9.9.9/' lab/SKILL.md && rm lab/SKILL.md.bak"
gate_fails "a version without a changelog entry" "CHANGELOG.md has no" "sed -i.bak 's/^version: .*/version: 9.9.9/' lab/SKILL.md && sed -i.bak 's/^SKILL_VERSION = .*/SKILL_VERSION = \"9.9.9\"/' lab/templates/labcore/__init__.py && rm lab/SKILL.md.bak lab/templates/labcore/__init__.py.bak"

copy_repo "$S/repo7"
(cd "$S/repo7" && sed -i.bak 's/^version: .*/version: 0.7.0/' lab/SKILL.md && sed -i.bak 's/^SKILL_VERSION = .*/SKILL_VERSION = "0.7.0"/' lab/templates/labcore/__init__.py \
  && rm lab/SKILL.md.bak lab/templates/labcore/__init__.py.bak && printf '\n## [0.7.0] - test\n\nTest release for the upgrade path.\n' >> CHANGELOG.md && echo "- new line in 0.7.0" >> lab/references/stack-recipes.md)
build "$S/repo7" "$S/dist7" | grep -E "^lab|tests|sha256" || { echo "build of the fake 0.7.0 failed"; exit 1; }

mkdir -p "$S/run/h1/.claude" && cd "$S/run"
export HOME=$S/run/h1              # even the default target is a temp folder
T=$HOME/.claude

t "T1 fresh install with the install command of README.md (RELEASE_URL is a file:// URL), default target (HOME is temp)"
line=$(grep -m1 '^d=\$(mktemp -d)' "$E/README.md")
ck "README.md has the one-line install command" "[ -n \"\$line\" ]"
line=$(printf '%s' "$line" | sed "s|{RELEASE_URL}|file://$S/dist|g; s|https://[^ ]*/releases/latest/download|file://$S/dist|g")
(eval "$line") >"$S/t1.log" 2>&1; rc=$?; cat "$S/t1.log"
ck "exit 0" "[ $rc -eq 0 ]"
ck "SKILL.md, run_lab.py and the labcore engine installed" "[ -f $T/skills/lab/SKILL.md ] && [ -f $T/skills/lab/templates/run_lab.py ] && [ -f $T/skills/lab/templates/labcore/core.py ] && [ -f $T/skills/lab/templates/labcore/report_ui.html ]"
ck ".dist/INSTALLED written" "grep -q '^version=$V' $T/skills/lab/.dist/INSTALLED"
ck "installed files match SHA256SUMS" "(cd $T/skills && shasum -a 256 -c lab/.dist/SHA256SUMS >/dev/null 2>&1)"
ck "no backup created on fresh install" "[ -z \"\$(ls $T/skill-backups 2>/dev/null)\" ]"
ck "nothing else created in the claude folder" "[ \"\$(ls -A $T | tr '\n' ' ')\" = 'skill-backups skills ' ]"
ck "no __pycache__ left by the self-test or doctor" "[ -z \"\$(find $T/skills/lab -name __pycache__)\" ]"
ck "self-test ran the $NTESTS tests" "grep -q 'Self-test: Ran $NTESTS tests' $S/t1.log"
ck "doctor ran and its result is in plain words" "grep -q '^Doctor' $S/t1.log && grep -Eq '^Result: (ready|the skill is installed, but this computer is not ready)' $S/t1.log"
ck "the uninstall command is shown" "grep -q 'Uninstall:  bash $T/skills/lab/.dist/uninstall.sh' $S/t1.log"
ck "doctor wrote nothing: no lab registry in the temp HOME" "[ ! -e $HOME/.config/elastic-lab ]"
h1=$(tree_hash $T)
mkdir -p dl && tar -xzf $S/dist/lab-skill.tar.gz -C dl && REL=$S/run/dl/lab-skill-$V     # an unpacked release for the next tests

t "T2 run it twice"
bash $REL/install.sh >"$S/t2.log" 2>&1; rc=$?; tail -n 6 "$S/t2.log"
ck "exit 0, says nothing to do, tree unchanged" "[ $rc -eq 0 ] && grep -q 'Nothing to do' $S/t2.log && [ $(tree_hash $T) = $h1 ]"

t "T3 dry run changes nothing"
bash $REL/install.sh --dry-run | tail -2
ck "tree unchanged" "[ $(tree_hash $T) = $h1 ]"

t "T4 from the installed copy: unit tests, doctor, new, plan, demo, render"
(cd $T/skills/lab && python3 -I -B tests/test_lab.py) >"$S/t4.log" 2>&1; rc=$?; tail -n 3 "$S/t4.log"
ck "python3 -I tests/test_lab.py: exit 0, $NTESTS tests" "[ $rc -eq 0 ] && grep -q '^Ran $NTESTS tests' $S/t4.log"
python3 -I -B $T/skills/lab/templates/run_lab.py doctor >"$S/t4d.log" 2>&1; rc=$?; tail -n 1 "$S/t4d.log"
ck "doctor ends with a verdict and names the installed skill folder" "grep -Eq '^(ready|ready with warnings|not ready: .*)$' $S/t4d.log && grep -q 'Skill folder: $T/skills/lab ($V)' $S/t4d.log"
LABDIR=$S/run/ws/01234567-demo/lab/lab1
python3 -I -B $T/skills/lab/templates/run_lab.py new $LABDIR --case=01234567 >"$S/t4n.log" 2>&1; rc=$?; head -n 5 "$S/t4n.log"
ck "new: exit 0, run_lab.py and labcore/ copied, own password, registered in the temp HOME" "[ $rc -eq 0 ] && [ -f $LABDIR/run_lab.py ] && [ -f $LABDIR/labcore/report_ui.html ] && [ -s $LABDIR/conf/.lab-secret ] && grep -q lab1 $HOME/.config/elastic-lab/registry.json"
(cd $LABDIR && python3 -I -B run_lab.py plan) >"$S/t4p.log" 2>&1; rc=$?
ck "plan on the untouched template: exit 1 and it names the placeholders" "[ $rc -eq 1 ] && grep -q 'placeholder' $S/t4p.log"
(cd $LABDIR && python3 -I -B run_lab.py demo) >"$S/t4m.log" 2>&1; rc=$?
ck "demo: exit 0 and report.html written, no browser" "[ $rc -eq 0 ] && [ -s $LABDIR/report.html ] && grep -q 'not opened' $S/t4m.log"
(cd $LABDIR && python3 -I -B run_lab.py render) >"$S/t4r.log" 2>&1; rc=$?
ck "render: exit 0 and state stored" "[ $rc -eq 0 ] && [ -s $LABDIR/results/state.json ]"
ck "the lab wrote nothing into the installed skill" "[ $(tree_hash $T) = $h1 ]"
find $T/skills/lab -name __pycache__ -exec rm -rf {} + 2>/dev/null

t "T5 update to 0.7.0: the install command of README.md again, now against the newer release"
line7=$(printf '%s' "$line" | sed "s|file://$S/dist/|file://$S/dist7/|g")
(eval "$line7") >"$S/t5.log" 2>&1; rc=$?; grep -Ev '^  (OK|WARN|FAIL|     ->)' "$S/t5.log"
ck "exit 0" "[ $rc -eq 0 ]"
ck "now 0.7.0" "grep -q '^version: 0.7.0' $T/skills/lab/SKILL.md && [ \"\$(cat $T/skills/lab/.dist/VERSION)\" = 0.7.0 ]"
ck "one backup named lab-$V-*, and the output names it" "[ \$(ls -d $T/skill-backups/lab-$V-* | wc -l) -eq 1 ] && grep -q 'Previous copy ($V): $T/skill-backups/lab-$V-' $S/t5.log"
ck "backup holds the old copy, whole" "grep -q '^version: $V' $T/skill-backups/lab-$V-*/SKILL.md && [ -f $T/skill-backups/lab-$V-*/.dist/INSTALLED ]"
ck "no staging folder left" "[ -z \"\$(ls -A $T/skill-backups | grep staging)\" ]"
ck "the lab created with $V still runs after the upgrade (it keeps its own engine)" "(cd $LABDIR && python3 -I -B run_lab.py render >/dev/null 2>&1)"
h5=$(tree_hash $T)

t "T6 upgrade a second time, with the installed updater and the same archive"
bash $T/skills/lab/.dist/install.sh --archive $S/dist7/lab-skill-0.7.0.tar.gz >/dev/null 2>&1; rc=$?
ck "exit 0 and tree unchanged" "[ $rc -eq 0 ] && [ $(tree_hash $T) = $h5 ]"
ck "temp unpack folder removed" "[ -z \"\$(ls -d \${TMPDIR:-/tmp}/lab-skill-install.* 2>/dev/null)\" ]"

t "T7 older release over a newer one"
bash $REL/install.sh; rc=$?
ck "refused with exit 3, tree unchanged" "[ $rc -eq 3 ] && [ $(tree_hash $T) = $h5 ]"

t "T8 python3 missing (PATH holds every tool the installer needs except python3 and docker)"
mkdir -p $S/run/bin; for c in bash sh cat cp mv rm mkdir date shasum perl sed awk grep uname tar gzip find dirname basename mktemp cmp tr head tail wc sort cut readlink chmod sleep env ls kill; do p=$(command -v $c) && ln -sf "$p" $S/run/bin/$c; done
mkdir -p $S/run/home8/.claude
PATH=$S/run/bin HOME=$S/run/home8 bash $REL/install.sh; rc=$?
ck "exit 2" "[ $rc -eq 2 ]"
ck "nothing installed" "[ -z \"\$(ls -A $S/run/home8/.claude)\" ]"

t "T9 python3 too old / python3 present but not runnable"
printf '#!/bin/sh\necho 3.7.9\n' > $S/run/py37; printf '#!/bin/sh\necho "xcode-select: note: no developer tools were found" >&2\nexit 1\n' > $S/run/pystub; chmod +x $S/run/py37 $S/run/pystub
LAB_PYTHON=$S/run/py37 HOME=$S/run/home8 bash $REL/install.sh 2>&1 | tail -3; rc=${PIPESTATUS[0]}
ck "old python: exit 2, nothing installed" "[ $rc -eq 2 ] && [ -z \"\$(ls -A $S/run/home8/.claude)\" ]"
LAB_PYTHON=$S/run/pystub HOME=$S/run/home8 bash $REL/install.sh 2>&1 | tail -3; rc=${PIPESTATUS[0]}
ck "stub python: exit 2, nothing installed" "[ $rc -eq 2 ] && [ -z \"\$(ls -A $S/run/home8/.claude)\" ]"

t "T10 docker missing only (python present): install goes on, doctor says what to fix"
PYDIR=$(dirname "$(command -v python3)")
if [ -x "$PYDIR/docker" ]; then echo "  skipped: docker sits in the same folder as python3 ($PYDIR)"; else
  PATH=$S/run/bin:$PYDIR HOME=$S/run/home8 bash $REL/install.sh --no-selftest >"$S/t10.log" 2>&1; rc=$?; grep -E "Docker|Installed|Result|Fix each" "$S/t10.log"
  ck "exit 0 and installed" "[ $rc -eq 0 ] && [ -f $S/run/home8/.claude/skills/lab/SKILL.md ]"
  ck "doctor names Docker as the problem, in plain words" "grep -q 'FAIL Docker CLI: not found' $S/t10.log && grep -q 'Result: the skill is installed, but this computer is not ready' $S/t10.log"
fi

t "T11 damaged archive / missing checksum file / edited release folder"
mkdir -p $S/run/bad && cp $S/dist/lab-skill-$V.tar.gz* $S/run/bad/ && printf 'x' >> $S/run/bad/lab-skill-$V.tar.gz
bash $REL/install.sh --archive $S/run/bad/lab-skill-$V.tar.gz 2>&1 | tail -5; rc=${PIPESTATUS[0]}
ck "damaged: exit 5, tree unchanged" "[ $rc -eq 5 ] && [ $(tree_hash $T) = $h5 ]"
rm $S/run/bad/lab-skill-$V.tar.gz.sha256
bash $REL/install.sh --archive $S/run/bad/lab-skill-$V.tar.gz 2>&1 | tail -4; rc=${PIPESTATUS[0]}
ck "no checksum: exit 5" "[ $rc -eq 5 ]"
cp -R $REL $S/run/tampered && echo "# changed" >> $S/run/tampered/lab/templates/labcore/lab_tools.py
bash $S/run/tampered/install.sh 2>&1 | tail -2; rc=${PIPESTATUS[0]}
ck "edited release folder: exit 5, tree unchanged" "[ $rc -eq 5 ] && [ $(tree_hash $T) = $h5 ]"
cp -R $REL $S/run/extra && echo "x" > $S/run/extra/lab/references/lab-index.jsonl
bash $S/run/extra/install.sh 2>&1 | tail -2; rc=${PIPESTATUS[0]}
ck "release folder with an added file: exit 5" "[ $rc -eq 5 ]"

t "T12 existing lab is a symlink (managed by another tool)"
mkdir -p $S/run/home12/.claude/skills $S/run/home12/.agents/skills/lab && ln -s ../../.agents/skills/lab $S/run/home12/.claude/skills/lab
bash $REL/install.sh --target $S/run/home12/.claude --replace 2>&1 | tail -4; rc=${PIPESTATUS[0]}
ck "install refused even with --replace, exit 3, link intact" "[ $rc -eq 3 ] && [ -L $S/run/home12/.claude/skills/lab ]"
bash $REL/uninstall.sh --target $S/run/home12/.claude 2>&1 | tail -3; rc=${PIPESTATUS[0]}
ck "uninstall refused, exit 3, link intact" "[ $rc -eq 3 ] && [ -L $S/run/home12/.claude/skills/lab ]"

t "T13 a hand-made lab skill is already there (no .dist), plus a neighbour skill and a settings file"
mkdir -p $S/run/home13/.claude/skills/other && cp -R "$E/lab" $S/run/home13/.claude/skills/lab && echo "my own edit" >> $S/run/home13/.claude/skills/lab/SKILL.md \
  && echo keep > $S/run/home13/.claude/skills/other/SKILL.md && echo '{}' > $S/run/home13/.claude/settings.json
before=$(tree_hash $S/run/home13/.claude/skills/lab); nb=$(tree_hash $S/run/home13/.claude/skills/other)
bash $REL/uninstall.sh --target $S/run/home13/.claude 2>&1 | tail -3; rc=${PIPESTATUS[0]}
ck "uninstall refuses a copy it did not install (exit 3)" "[ $rc -eq 3 ] && [ $(tree_hash $S/run/home13/.claude/skills/lab) = $before ]"
bash $REL/install.sh --target $S/run/home13/.claude 2>&1 | tail -5; rc=${PIPESTATUS[0]}
ck "install refuses to overwrite it silently (exit 3, copy intact, no backup folder made)" "[ $rc -eq 3 ] && [ $(tree_hash $S/run/home13/.claude/skills/lab) = $before ] && [ ! -e $S/run/home13/.claude/skill-backups ]"
bash $REL/install.sh --target $S/run/home13/.claude --replace --no-selftest >"$S/t13.log" 2>&1; rc=$?; grep -E "note|Installed|Previous" "$S/t13.log"
ck "with --replace: exit 0" "[ $rc -eq 0 ]"
ck "hand-made copy kept byte for byte in skill-backups" "[ \$(tree_hash $S/run/home13/.claude/skill-backups/lab-$V-*) = $before ]"
ck "neighbour skill and settings.json untouched" "[ $(tree_hash $S/run/home13/.claude/skills/other) = $nb ] && [ \"\$(cat $S/run/home13/.claude/settings.json)\" = '{}' ]"
echo "# local edit" >> $S/run/home13/.claude/skills/lab/references/method.md
bash $REL/install.sh --target $S/run/home13/.claude --no-selftest >"$S/t13c.log" 2>&1; rc=$?; grep -E "note|Previous" "$S/t13c.log"
ck "same version with an edited file: repaired, the edited copy is kept in backups and named" "[ $rc -eq 0 ] && grep -q 'files differ from this release' $S/t13c.log && grep -q '# local edit' $S/run/home13/.claude/skill-backups/lab-$V-*/references/method.md && ! grep -q '# local edit' $S/run/home13/.claude/skills/lab/references/method.md"

t "T13b dry run on a folder with nothing installed"
mkdir -p $S/run/home13b/.claude
bash $REL/install.sh --target $S/run/home13b/.claude --dry-run | tail -3; rc=${PIPESTATUS[0]}
ck "exit 0 and nothing created" "[ $rc -eq 0 ] && [ -z \"\$(ls -A $S/run/home13b/.claude)\" ]"

t "T14 claude folder does not exist"
bash $REL/install.sh --target $S/run/nowhere/.claude 2>&1 | tail -4; rc=${PIPESTATUS[0]}
ck "exit 2 and folder not created" "[ $rc -eq 2 ] && [ ! -e $S/run/nowhere ]"

t "T15 downgrade on purpose"
bash $REL/install.sh --allow-downgrade --no-selftest | grep -E "note|Installed|Previous"; rc=${PIPESTATUS[0]}
ck "exit 0, back on the real version, 0.7.0 kept in backups" "[ $rc -eq 0 ] && [ \"\$(cat $T/skills/lab/.dist/VERSION)\" = $V ] && [ -d \"\$(ls -d $T/skill-backups/lab-0.7.0-*)\" ]"

t "T16 uninstall, twice, then reinstall and uninstall --delete"
bash $T/skills/lab/.dist/uninstall.sh; rc=$?
ck "exit 0, skill gone, copy kept" "[ $rc -eq 0 ] && [ ! -e $T/skills/lab ] && [ -f \"\$(ls -d $T/skill-backups/lab-$V-uninstalled-*)/SKILL.md\" ]"
ck "uninstall left the lab folder and the registry alone" "[ -f $LABDIR/run_lab.py ] && [ -f $HOME/.config/elastic-lab/registry.json ]"
bash $REL/uninstall.sh; rc=$?
ck "second uninstall: exit 0, nothing to do" "[ $rc -eq 0 ]"
nbk=$(ls $T/skill-backups | wc -l)
bash $REL/install.sh --no-selftest >/dev/null 2>&1 && bash $T/skills/lab/.dist/uninstall.sh --delete; rc=$?
ck "--delete: exit 0, skill gone, no new backup, skills/ folder still there" "[ $rc -eq 0 ] && [ ! -e $T/skills/lab ] && [ \$(ls $T/skill-backups | wc -l) -eq $nbk ] && [ -d $T/skills ]"

t "T17 the real Claude folder was not touched by any of this"
real_after=$(real_state)
echo "$real_before" | cut -c1-300 | sed 's/^/  before  /'; echo "$real_after" | cut -c1-300 | sed 's/^/  after   /'
ck "same entries in the real claude folder, skills/, skill-backups/ and lab registry; same content hash of the real skills/lab" "[ \"$real_before\" = \"$real_after\" ]"

printf '\n===== RESULT: %s passed, %s failed =====\n' $PASS $FAIL
[ "$FAIL" -eq 0 ]
