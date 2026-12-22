#!/bin/sh
# Stop and SubagentStop gate. Run a dirty repository's commands.gate from
# dev-loop.json (sh -c) when mapped, else its executable scripts/gate.sh.
# The hook asks for the selective gate (GATE_SCOPE=changed). A full gate is a direct call.
# The main checkout of the launcher comes from KIT_MAIN, else from the first worktree of the hook cwd (a direct run).
. "${0%/*}/git-pin.sh"
input=$(cat)
# Refresh the progress board in the background. Called on every path that does not block.
board() {
  ev=stop
  [ "$(printf '%s' "$input" | jq -r '.hook_event_name // empty' 2>/dev/null)" = SubagentStop ] && ev=subagent-stop
  printf '%s' "$input" | sh "$(dirname "$0")/board.sh" "$ev"
}
[ "$(printf '%s' "$input" | jq -r '.stop_hook_active // false' 2>/dev/null)" = true ] && { board; exit 0; }
cwd=$(printf '%s' "$input" | jq -r '.cwd // empty' 2>/dev/null)
[ -n "$cwd" ] || { board; exit 0; }
cd "$cwd" 2>/dev/null || { board; exit 0; }
gate=$(python3 -I -c 'import json; c = json.load(open("dev-loop.json")).get("commands", {}).get("gate"); print(c if isinstance(c, str) else "")' 2>/dev/null)
[ -n "$gate" ] || [ -x scripts/gate.sh ] || { board; exit 0; }
git_pin_repo .
dirty=$(git status --porcelain --ignore-submodules=dirty 2>/dev/null) && [ -z "$dirty" ] && { board; exit 0; }

if [ -n "$gate" ]; then set -- sh -c "$gate"; else set -- scripts/gate.sh; fi
main=$KIT_MAIN
[ -n "$main" ] || main=$(git -C "$cwd" worktree list --porcelain 2>/dev/null | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}')
# The gate writes to an unnamed temp file this hook holds open (#200): no path for the confined gate to swap, and a
# child it leaves running neither holds the hook nor adds to the status, the launcher's own exit.
# https://github.com/tayebchlyah/heldout-dev-loop/issues/457
agent=$(printf '%s' "$input" | jq -r '.agent_type // empty' 2>/dev/null)
reason=$(GATE_SCOPE=changed python3 -I -c 'import re, subprocess, sys, tempfile
with tempfile.TemporaryFile() as out:
    code = subprocess.run(sys.argv[2:], stdin=subprocess.DEVNULL, stdout=out, stderr=out).returncode
    out.seek(0)
    text = out.read()
    named = rb"tests/acceptance/[^\s\"\x27*]*\.[a-z0-9]|^(?:FAIL|ok|#)[ \t]+\S*/tests/acceptance(?:/|(?!\S))"
    if sys.argv[1] != "spec_tester" and re.search(named, text, re.I | re.M):
        text = b"The output names the held-out suite tests/acceptance, so it is withheld. Never read the gate log or its failures key. Run your unit tests, lint and type check on named source folders to see your own errors. If they pass, stop and report: a gate step reads the suite and must exclude it."
    sys.stdout.buffer.write(text[-3000:])
sys.exit(code)' "$agent" python3 -I "$(dirname "$0")/sandbox.py" "$main" "$cwd" -- "$@")
status=$?
if [ "$status" -eq 0 ]; then
  board
else
  lead="Gate failed. Fix it. Do not weaken or skip tests."
  if [ "$status" -eq 125 ] && printf '%s' "$reason" | grep -q 'Sandbox startup failed'; then
    lead="The sandbox could not start. This is an environment problem, not a test failure."
  fi
  jq -n --arg lead "$lead" --arg reason "$reason" '{decision:"block",reason:($lead + "\n\n" + $reason)}'
fi
exit 0
