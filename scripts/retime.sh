#!/bin/bash
# commands.gate_retime of this repo: runs the one test id of DEVLOOP_TEST_IDS alone and writes its JUnit XML
# to DEVLOOP_REPORT_DIR. Ids: a skill suite id <module>.<Class>::<test>, or a node id <file>::test::<name>.
# It takes the suite lock (scripts/suite_lock.sh, when beside this file) so the re-time runs alone and serial.
set -u
cd "$(dirname "$0")/.."
id=${DEVLOOP_TEST_IDS:?} report=${DEVLOOP_REPORT_DIR:?}
case "$id" in
  tests/unit/node/*.test.mjs::test::*|test_*.*::*)
    if [ -f scripts/suite_lock.sh ]; then
      . scripts/suite_lock.sh
      suite_lock || exit 1
    fi
    ;;
esac
case "$id" in
  tests/unit/node/*.test.mjs::test::*)
    file=${id%%::test::*} name=${id#*::test::}
    pattern=$(printf '%s' "$name" | sed 's/[][\.*^$+?(){}|/]/\\&/g')
    node --test --test-name-pattern="^$pattern\$" --test-reporter=junit \
      --test-reporter-destination="$report/node.xml" "$file" 9>&-
    exit $?
    ;;
  test_*.*::*)
    outcomes=$(mktemp -d)
    trap 'rm -rf "$outcomes"' EXIT
    python3 tests/unit/python/test_dev_loop.py --chunk "$outcomes/chunk.json" "${id%%::*}.${id#*::}" >&2 9>&-
    status=$?
    python3 -c 'import sys; sys.path.insert(0, "tests/unit/python")
from pathlib import Path
from junit_report import write_junit
write_junit(Path(sys.argv[1]), Path(sys.argv[2]))' "$report/skill.xml" "$outcomes" || status=1
    exit $status
    ;;
  *)
    echo "retime.sh: not a skill or node test id: $id" >&2
    exit 2
    ;;
esac
