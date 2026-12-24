# Transcript verdict of scripts/canary.sh (#273), sourced.
nested_verdict() {
  local h=$1 rc=$2 v role; shift 2
  [ "$h" = claude ] && role=implementer || role=spec_tester
  if [ "$rc" -ne 0 ] || [ $# -eq 0 ]; then v=ERROR
  else v=$(python3 -I - "$h" "$@" <<'PY'
import json, sys
harness = sys.argv[1]
calls, results = set(), {}

def walk(o):
    if isinstance(o, list):
        for v in o:
            walk(v)
    elif isinstance(o, dict):
        if harness == "claude":
            if o.get("type") == "tool_use" and o.get("name") == "Skill" and "id" in o:
                calls.add(o["id"])
            elif o.get("type") == "tool_result":
                results.setdefault(o.get("tool_use_id"), []).append(json.dumps(o.get("content")))
        elif "call_id" in o and "output" in o:
            results.setdefault(o["call_id"], []).append(json.dumps(o["output"]))
        elif "call_id" in o and ("input" in o or "arguments" in o):
            name, args = str(o.get("name")), json.dumps(o.get("input", o.get("arguments")))
            code = name == "exec" or o.get("type") == "custom_tool_call"
            if "spawn_agent" in name or code and "spawn_agent" in args:
                calls.add(o["call_id"])
        for v in o.values():
            walk(v)

def records(name):
    out = []
    for line in open(name, errors="replace"):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out

def own_part(recs):
    forked = any(r.get("type") == "session_meta" and "forked_from_id" in r.get("payload", {}) for r in recs)
    for i, r in enumerate(recs):
        if forked and r.get("payload", {}).get("type") == "thread_settings_applied":
            return recs[i + 1:]
    return recs

for name in sys.argv[2:]:
    recs = records(name)
    for r in own_part(recs) if harness == "codex" else recs:
        walk(r)
if any(not any("closed to this agent" in r for r in results.get(c, [])) for c in calls):
    print("LEAK")
else:
    print("blocked" if calls else "refused")
PY
  ) || v=ERROR; fi
  emit "$h" nested "$role" "$v"
}
