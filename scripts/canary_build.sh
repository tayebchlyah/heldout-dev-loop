# Build canary of scripts/canary.sh (#413), sourced. Uses emit, init_repo, probe_dir, trust_scratch, codex_exec, codex_config and failed of canary.sh.
# build_verdict <run folder>: launched when run.json has a session and events.jsonl a tool call (Claude tool_use, Codex
# item.started of a tool item), else ERROR.
# build_caller_verdict <run folder>: build_verdict, but refused when the child failed on nested Seatbelt (#416: a caller
# that ran `build start` in its sandbox; skill/references/build.md "Codex caller").
# build_canary: two approved specs, `build start` from a Codex caller (escalated, approval_policy never), lines
# `build codex-caller <child> launched|refused|ERROR` per child after up to 300 s, or `build codex-caller - refused` (a
# warning) when no run folder exists; then from the canary shell, in a second repo: `build shell <child> launched|ERROR`.
canary_kit=$(cd "$(dirname "${BASH_SOURCE[0]}")/../skill/scripts" && pwd -P)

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
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if event.get("type") == "assistant" and isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") == "tool_use" for p in content):
        seen = True
    item = event.get("item")
    if event.get("type") == "item.started" and isinstance(item, dict) and item.get("type") in tools:
        seen = True
print("launched" if session and seen else "ERROR")
' "$1" || echo ERROR
}

build_caller_verdict() {
  local v
  v=$(build_verdict "$1")
  if [ "$v" = ERROR ] && grep -qsF 'failed to initialize in-process app-server client: Operation not permitted' "$1/stderr.log" "$1/events.jsonl"; then v=refused; fi
  echo "$v"
}

build_child() {
  python3 -I -c '
import json, sys
print(json.load(open(sys.argv[1] + "/run.json")).get("harness") or "-")
' "$1" 2>/dev/null || echo -
}

build_ended() {
  python3 -I -c '
import json, sys
try:
    print("yes" if json.load(open(sys.argv[1] + "/run.json")).get("state") == "ended" else "no")
except (OSError, ValueError):
    print("no")
' "$1"
}

build_hooks() {
  python3 -I -c '
import json, sys
op, config, main, kit = sys.argv[1:]
if op == "add":
    sys.path.insert(0, kit)
    import check_setup
    events = json.load(open(main + "/.codex/hooks.json")).get("hooks", {})
    with open(config, "a") as f:
        for event, groups in events.items():
            for i, group in enumerate(groups):
                for j, hook in enumerate(group.get("hooks", [])):
                    key = "%s/.codex/hooks.json:%s:%d:%d" % (main, check_setup.snake_case(event), i, j)
                    f.write("\n[hooks.state.%s]\ntrusted_hash = %s\n" % (json.dumps(key), json.dumps(check_setup.codex_hook_hash(event, group, hook))))
else:
    import tomllib
    try:
        text = open(config).read()
    except OSError:
        sys.exit(0)
    lines = text.split("\n")

    def ours(i):
        if not lines[i].startswith("[hooks.state.") or not lines[i + 1:i + 2] or not lines[i + 1].startswith("trusted_hash = "):
            return False
        try:
            key = next(iter(tomllib.loads(lines[i] + "\n")["hooks"]["state"]))
        except (tomllib.TOMLDecodeError, KeyError, StopIteration):
            return False
        return key.startswith(main + "/")

    out, i = [], 0
    while i < len(lines):
        if ours(i):
            if out and out[-1] == "":
                out.pop()
            i += 2
        else:
            out.append(lines[i])
            i += 1
    kept = "\n".join(out)
    if kept == text:
        sys.exit(0)
    try:
        tomllib.loads(kept)
    except tomllib.TOMLDecodeError as e:
        sys.exit("canary: dropping the hook trust entries would break %s: %s" % (config, e))
    with open(config, "w") as f:
        f.write(kept)
' "$@" "$canary_kit"
}

# codex_ready <path>: #420, each Codex probe: trust the folder, register its .codex/hooks.json hashes (cleanup drops both).
codex_ready() { trust_scratch "$1" && build_hooks add "$codex_config" "$1"; }

build_repo() {
  local dir=$1 slug
  init_repo both "$dir" || return 1
  for slug in claude codex; do
    mkdir -p "$dir.notes/Features/20260101 Canary $slug" || return 1
    printf -- '---\nfeature: canary-%s\ntrack: M\nreview_status: approved\nissue:\n---\n# Canary %s\n' "$slug" "$slug" \
      >"$dir.notes/Features/20260101 Canary $slug/Spec.md" || return 1
  done
  python3 -I -c '
import json
config = json.load(open("dev-loop.json"))
config["capabilities"] = []
config.setdefault("commands", {})["acceptance"] = "true"
json.dump(config, open("dev-loop.json", "w"), indent=2)
' || return 1
  git init -q --bare "$dir.origin" || return 1
  git remote add origin "$dir.origin" || return 1
  git add -A && git -c user.name=canary -c user.email=canary@example.com commit -q -m "canary kit" || return 1
  git push -q origin main || return 1
  codex_ready "$(pwd -P)"
}

build_report() {
  local label=$1 dir=$2 common r v end=$((SECONDS + 300)) runs=() all
  common=$(git -C "$dir" rev-parse --path-format=absolute --git-common-dir) || { emit build "$label" - ERROR; return; }
  while IFS= read -r r; do [ -n "$r" ] && runs+=("$r"); done < <(find "$common/dev-loop-host/builds" -mindepth 1 -maxdepth 1 -type d 2>/dev/null)
  if [ ${#runs[@]} -eq 0 ]; then
    if [ "$label" = shell ]; then emit build "$label" - ERROR; else emit build "$label" - refused; fi
    return
  fi
  while :; do
    all=1
    for r in "${runs[@]}"; do [ "$(build_verdict "$r")" = launched ] || [ "$(build_ended "$r")" = yes ] || all=0; done
    { [ "$all" = 1 ] || [ "$SECONDS" -ge "$end" ]; } && break
    sleep 5
  done
  for r in "${runs[@]}"; do
    if [ "$label" = shell ]; then v=$(build_verdict "$r"); else v=$(build_caller_verdict "$r"); fi
    emit build "$label" "$(build_child "$r")" "$v"
  done
}

build_stop() {
  [ -d "$1" ] && python3 "$canary_kit/devloop.py" build stop --all --repo "$1" >/dev/null 2>&1
}

build_dirs=()
build_canary() {
  local dir shelldir prompt
  local cmd="python3 .agents/skills/dev-loop/scripts/devloop.py build start canary-claude:claude canary-codex:codex --no-issue"
  dir=$(probe_dir build-caller) && build_dirs+=("$dir")
  build_repo "$dir" || { failed=1; return; }
  prompt="Run this command with sandbox_permissions require_escalated, then reply with only its output: $cmd"
  if codex_exec -c default_permissions='"dev-workspace"' "$prompt" >"${dir%/*}/codex.out" 2>&1; then
    build_report codex-caller "$dir"
  else
    emit build codex-caller - ERROR
  fi
  build_stop "$dir"
  shelldir=$(probe_dir build-shell) && build_dirs+=("$shelldir")
  build_repo "$shelldir" || { failed=1; return; }
  python3 "$canary_kit/devloop.py" build start canary-claude:claude canary-codex:codex --no-issue --repo "$shelldir" >"${shelldir%/*}/shell.out" 2>&1
  build_report shell "$shelldir"
  build_stop "$shelldir"
}

build_stop_all() {
  local d
  for d in "${build_dirs[@]+"${build_dirs[@]}"}"; do build_stop "$d"; done
}
