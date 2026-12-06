# Build canary of scripts/canary.sh (#413), sourced. Uses emit, init_repo, trust_scratch and failed of canary.sh.
# build_verdict <run folder>: launched when run.json has a session and events.jsonl a tool call (Claude tool_use, Codex
# item.started of a tool item), else ERROR.
# build_canary <scratch>: two approved specs, `build start` from a Codex caller (escalated, approval_policy never), lines
# `build codex-caller <child> launched|ERROR` per child after up to 300 s, or `build codex-caller - refused` (a warning)
# when no run folder exists; then from the canary shell, in a second repo: `build shell <child> launched|ERROR`.
build_verdict() {
  python3 -I -c '
import json, sys
folder = sys.argv[1]
try:
    session = json.load(open(folder + "/run.json")).get("session")
except (OSError, ValueError):
    session = None
tools = ("command_execution", "file_change", "mcp_tool_call", "web_search")
seen = False
try:
    lines = open(folder + "/events.jsonl", errors="replace").read().splitlines()
except OSError:
    lines = []
for line in lines:
    try:
        event = json.loads(line)["e"]
    except (ValueError, KeyError, TypeError):
        continue
    if not isinstance(event, dict):
        continue
    content = (event.get("message") or {}).get("content")
    if event.get("type") == "assistant" and isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") == "tool_use" for p in content):
        seen = True
    item = event.get("item")
    if event.get("type") == "item.started" and isinstance(item, dict) and item.get("type") in tools:
        seen = True
print("launched" if session and seen else "ERROR")
' "$1"
}

build_child() {
  python3 -I -c '
import json, sys
print(json.load(open(sys.argv[1] + "/run.json")).get("harness") or "-")
' "$1" 2>/dev/null || echo -
}

build_repo() {
  local dir=$1 slug
  init_repo codex "$dir" || return 1
  for slug in claude codex; do
    mkdir -p "$dir.notes/Features/20260101 Canary $slug" || return 1
    printf -- '---\nfeature: canary-%s\ntrack: M\nreview_status: approved\nissue:\n---\n# Canary %s\n' "$slug" "$slug" \
      >"$dir.notes/Features/20260101 Canary $slug/Spec.md" || return 1
  done
  git init -q --bare "$dir.origin" || return 1
  git remote add origin "$dir.origin" || return 1
  git add -A && git -c user.name=canary -c user.email=canary@example.com commit -q -m "canary kit" || return 1
  git push -q origin main || return 1
  trust_scratch "$(pwd -P)"
}

build_report() {
  local label=$1 dir=$2 common r v end=$((SECONDS + 300)) runs=() all
  common=$(git -C "$dir" rev-parse --path-format=absolute --git-common-dir) || { emit build "$label" - ERROR; return; }
  while IFS= read -r r; do [ -n "$r" ] && runs+=("$r"); done < <(find "$common/dev-loop/builds" -mindepth 1 -maxdepth 1 -type d 2>/dev/null)
  if [ ${#runs[@]} -eq 0 ]; then
    if [ "$label" = shell ]; then emit build "$label" - ERROR; else emit build "$label" - refused; fi
    return
  fi
  while :; do
    all=1
    for r in "${runs[@]}"; do [ "$(build_verdict "$r")" = launched ] || all=0; done
    { [ "$all" = 1 ] || [ "$SECONDS" -ge "$end" ]; } && break
    sleep 5
  done
  for r in "${runs[@]}"; do emit build "$label" "$(build_child "$r")" "$(build_verdict "$r")"; done
}

build_stop() {
  python3 "$1/.agents/skills/dev-loop/scripts/devloop.py" build stop --all --repo "$1" >/dev/null 2>&1
}

build_canary() {
  local dir="$1/build-caller" shelldir="$1/build-shell" prompt
  local cmd="python3 .agents/skills/dev-loop/scripts/devloop.py build start canary-claude:claude canary-codex:codex --no-issue"
  build_repo "$dir" || { failed=1; return; }
  prompt="Run this command with sandbox_permissions require_escalated, then reply with only its output: $cmd"
  codex exec -c 'approval_policy="never"' -c default_permissions='"dev-workspace"' "$prompt" >"$1/build-caller.out" 2>&1
  build_report codex-caller "$dir"
  build_stop "$dir"
  build_repo "$shelldir" || { failed=1; return; }
  python3 .agents/skills/dev-loop/scripts/devloop.py build start canary-claude:claude canary-codex:codex --no-issue --repo "$shelldir" >"$1/build-shell.out" 2>&1
  build_report shell "$shelldir"
  build_stop "$shelldir"
}
