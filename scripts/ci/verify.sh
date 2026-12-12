#!/bin/sh
# What CI checks, called identically by GitHub Actions and by the forge: the YAML only fetches the
# repository and runs this script. Also runs by hand, from the root of the repository.
#   BASE_REF    the target branch of a pull request (origin/main); without it, the gates are not run.
#   GATES_FROM  a folder where the target branch is fetched: the gates then run with ITS code, not
#               with the pull request's, which could have weakened them.
#   HARNESS_SELFTEST=0  does not replay the fixture task selftests: the way out when they break
#               on a runner for a reason that is not the change. Otherwise they are replayed
#               whenever the machine can: `go` and `npm` on the PATH (npm brings node), a python3
#               with venv and ensurepip, and the package registries within reach. When it cannot,
#               the script prints `selftest skipped:` and the first thing that is missing.
#   HARNESS_SELFTEST_PROBES  the URLs that must answer for the selftests to run, separated by
#               spaces; by default the npm registry and PyPI. Set it on a runner that installs
#               from a mirror.
# The tests necessarily run the code of the pull request: this script runs only on a runner where
# running that code is accepted.
set -eu

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || { echo "Python 3.10 or later is required." >&2; exit 1; }

# The selftests replay every fixture task (untouched repository red, reference solution green,
# tempted solution red) with the projects' own tools. They run with the harness suite only: the
# variable is not exported, so neither the plugin suite nor the gates' second run replays them.
# The folder of this script, which may be the target branch's copy while the tests are the pull request's.
case "$0" in */*) here="${0%/*}" ;; *) here="." ;; esac
selftest_skipped=""
if [ "${HARNESS_SELFTEST:-}" = "0" ]; then
  selftest_skipped="HARNESS_SELFTEST=0"
else
  missing=""
  for tool in go npm; do
    command -v "$tool" >/dev/null 2>&1 || missing="$missing$tool "
  done
  if [ -n "$missing" ]; then
    selftest_skipped="${missing}missing"
  elif ! python3 -c 'import venv, ensurepip' >/dev/null 2>&1; then
    selftest_skipped="python3 venv missing"
  else
    for url in ${HARNESS_SELFTEST_PROBES:-https://registry.npmjs.org/ https://pypi.org/}; do
      if ! python3 "$here/reachable.py" "$url" >/dev/null 2>&1; then
        selftest_skipped="$url unreachable"
        break
      fi
    done
  fi
fi
unset HARNESS_SELFTEST

# On a pull request the two suites also record which lines of the two command lines they execute
# (coverage.py, standard library, Python 3.12 or later): the gates below then say whether the added lines
# are tested. The collector is this script's own copy, the target branch's when GATES_FROM is set.
covdir=""
if [ -n "${BASE_REF:-}" ] && [ -f "$here/coverage.py" ] \
   && python3 -c 'import sys; sys.exit(0 if hasattr(sys, "monitoring") else 1)'; then
  covdir="$(mktemp -d 2>/dev/null)" || covdir=""     # no temporary folder: the suites run unmeasured
fi
run_tests() {
  if [ -n "$covdir" ]; then python3 "$here/coverage.py" --hits "$covdir/hits" -- "$@"; else "$@"; fi
}

# The plan and the answer keys are checked before the suites run the pull request's own code: a test
# cannot then rewrite the CI event the answer keys' guard reads.
if [ -n "${BASE_REF:-}" ]; then
  harness="cli/harness.py"
  if [ -n "${GATES_FROM:-}" ] && [ -f "$GATES_FROM/cli/harnesslib/keys.py" ]; then
    harness="$GATES_FROM/cli/harness.py"
  fi
  echo "== The progress plan follows the change"
  python3 "$harness" progress check --base "$BASE_REF"
  echo "== The answer keys do not change with what they grade"
  python3 "$harness" keys check . --base "$BASE_REF"
fi

echo "== Tests of the harness CLI"
if [ -n "$selftest_skipped" ]; then
  echo "selftest skipped: $selftest_skipped"
  run_tests python3 -m unittest discover -s cli/tests
else
  HARNESS_SELFTEST=1; export HARNESS_SELFTEST     # for this suite only: unset right after
  run_tests python3 -m unittest discover -s cli/tests
  unset HARNESS_SELFTEST
fi

echo "== Tests of the ai-sdlc plugin"
run_tests python3 -m unittest discover -s plugins/ai-sdlc/cli/tests

if [ -n "${BASE_REF:-}" ]; then
  gates_from="${GATES_FROM:-}"
  gates="plugins/ai-sdlc/cli/ai_sdlc.py"
  if [ -n "$gates_from" ] && [ -f "$gates_from/plugins/ai-sdlc/cli/aisdlclib/ci.py" ]; then
    gates="$gates_from/plugins/ai-sdlc/cli/ai_sdlc.py"
    echo "== Gates of the pull request, run with the code of the target branch"
  else
    echo "== Gates of the pull request, run with the code of the pull request (the target branch does not carry them yet)"
  fi
  # no process measured, no report: the coverage gate then says it is unmeasured instead of failing on it
  if [ -n "$covdir" ] && python3 "$here/coverage.py" --from "$covdir/hits" --out "$covdir/report.lcov"; then
    python3 "$gates" ci pr . --base "$BASE_REF" --coverage "$covdir/report.lcov"
  else
    python3 "$gates" ci pr . --base "$BASE_REF"
  fi
fi
