#!/bin/bash
# Block any tool call whose PATH FIELDS name one of the given fragments.
# Usage in a subagent frontmatter hook: deny-path.sh [--source-dirs] <fragment> [<fragment> ...]
# --source-dirs (spec-tester, #302): for Read, Edit, Write, NotebookEdit, Grep, Glob, Bash and Monitor, the repo
# ($CLAUDE_PROJECT_DIR, else the payload cwd) is tested in shell for a source_dirs key in dev-loop.json at its main
# ref (origin/main, else main). No repo, no main ref, no file, or a JSON object with no key: the fragment match
# below, with no CLI call (the default, src/ app/ backend/ frontend/). Else, a git error included: devloop.py
# source-wall of the kit copy that holds this hook (.dev-loop/hooks/claude: the project .agents copy; claude/hooks:
# the kit source skill/scripts; another folder: the project kit CLI of the search rule) decides: deny, allow, or
# mode default (the fragment match). Fail closed: no CLI, a CLI error or no boolean deny blocks the call with a
# message naming source_dirs. agent_id and agent_type are not read.
#
# WHAT THIS IS. A workflow guard, not a security boundary. A shell command can
# always split or wildcard a path past a substring rule. A block means stop and
# report, never rephrase the input until it passes, except after a search-scope
# block: search again on named source folders or with the suite excluded.
#
# Path fields only, never the whole tool input: a write whose body mentions a
# path is not access to it, and blocking that teaches evasion. Path is joined
# to both glob and pattern, because Grep and Glob split a location that way,
# and candidates are normalized so a trailing slash, a doubled slash, a dot
# segment or a capital letter does not walk past the wall.
# Search rule (#91), when a fragment is tests/acceptance: a subagent but spec-tester cannot run a recursive search (Grep, Glob, grep -r,
# rg, git grep, find) whose root is tests/acceptance or a folder above it, unless it excludes the
# suite; the engine is devloop.py search-wall of the kit of the folder project_dir of git-pin.sh picks for the cwd
# (the project for a nested clone), skipped when no kit CLI is found, and a
# CLI error blocks. Not walled: wrappers (xargs, env, command, sh -c, bash -c, eval), and ls -R, tree,
# fd, ag, ack, git ls-files. The audit path rule backs up the search tools.
# Tool walls (#97): this hook runs only for implementer and spec-tester (their frontmatter), and from
# the net with no tool_name. It denies LSP and the MCP tools (mcp__*, ListMcpResourcesTool,
# ReadMcpResourceTool, ReadMcpResourceDirTool) outright, reads a Monitor command as Bash, and reads
# filePath and uri, a file:// value by its path. disallowedTools in the agent file is the second layer
# when a frontmatter hook is skipped (an untrusted folder, a -p or SDK session, #139).
# Open for other subagents (no hook here): an MCP search tool, an MCP tool that runs code or reads a
# remote copy of the repo, a resource listing; the audit reads their results. A project agent's
# frontmatter hooks are skipped in an untrusted folder or a -p or SDK session; the settings hook
# deny-acceptance-to-subagents.sh holds every rule of this wall (#139).
. "${0%/*}/git-pin.sh"
IN=$(cat)
# Fail closed (D8): no jq, or input that is not a JSON object, blocks the call.
fail() { echo "Blocked: guard error: $1" >&2; exit 2; }
command -v jq >/dev/null 2>&1 || fail "jq is missing"
[ -n "$IN" ] || fail "empty hook input"
printf '%s' "$IN" | jq -e 'type == "object"' >/dev/null 2>&1 || fail "hook input is not a JSON object"
case "$(printf '%s' "$IN" | jq -r '.tool_name // empty')" in
  LSP) echo "Blocked: LSP is closed to subagents: its results name files the call does not. Search named folders with Grep or Bash." >&2; exit 2 ;;
  mcp__*|ListMcpResourcesTool|ReadMcpResourceTool|ReadMcpResourceDirTool) echo "Blocked: MCP tools are closed to this agent. Read and search named folders with the file tools or the shell." >&2; exit 2 ;;
esac
WORD='(^|[^[:alnum:]_.-])([efr]?grep|rg|find)([^[:alnum:]_.-]|$)'
kit_cli() {
  local dir top
  for dir in "$(project_dir "$(printf '%s' "$1" | jq -r '.cwd // empty')")" "$CLAUDE_PROJECT_DIR"; do
    [ -n "$dir" ] || continue
    top=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || continue
    [ -f "$top/.agents/skills/dev-loop/scripts/devloop.py" ] && { printf '%s' "$top/.agents/skills/dev-loop/scripts/devloop.py"; return; }
  done
}
search_wall() {
  local cli out
  cli=$(kit_cli "$1")
  [ -n "$cli" ] || return 0
  out=$(printf '%s' "$1" | python3 -I "$cli" search-wall 2>/dev/null) || fail "search check failed"
  printf '%s' "$out" | jq -e 'type == "object"' >/dev/null 2>&1 || fail "search check failed"
  [ "$(printf '%s' "$out" | jq -r '.deny')" = true ] || return 0
  printf '%s\n' "$(printf '%s' "$out" | jq -r '.reason')" >&2
  exit 2
}
source_key() {
  local r listed
  top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || return 1
  ref=
  for r in refs/remotes/origin/main refs/heads/main; do
    git -C "$top" rev-parse --verify -q "$r^{commit}" >/dev/null 2>&1 && { ref=$r; break; }
  done
  [ -n "$ref" ] || return 1
  if listed=$(git -C "$top" ls-tree --full-tree --name-only "$ref" -- dev-loop.json 2>/dev/null); then
    [ -n "$listed" ] || return 1
    git -C "$top" cat-file blob "$ref:dev-loop.json" 2>/dev/null \
      | jq -e 'type == "object" and (has("source_dirs") | not)' >/dev/null 2>&1 && return 1
  fi
  return 0
}
source_wall() {
  local repo top ref d cli= out detail
  case "$(printf '%s' "$IN" | jq -r '.tool_name // empty')" in
    Read|Edit|Write|NotebookEdit|Grep|Glob|Bash|Monitor) ;;
    *) return 0 ;;
  esac
  repo=${CLAUDE_PROJECT_DIR:-$(printf '%s' "$IN" | jq -r '.cwd // empty')}
  [ -n "$repo" ] && source_key "$repo" || return 0
  d=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
  case "$d" in
    */.dev-loop/hooks/claude) cli=${d%/.dev-loop/hooks/*}/.agents/skills/dev-loop/scripts/devloop.py ;;
    */claude/hooks) cli=${d%/*/hooks}/skill/scripts/devloop.py ;;
    *) cli=$(kit_cli "$IN") ;;
  esac
  [ -n "$cli" ] && [ -f "$cli" ] || cli=
  if [ -z "$cli" ]; then
    detail="no kit CLI"
  elif out=$(printf '%s' "$IN" | python3 -I "$cli" source-wall --repo "$top" 2>/dev/null) \
    && printf '%s' "$out" | jq -se 'length == 1 and (.[0] | type == "object" and (.deny | type) == "boolean")' >/dev/null 2>&1; then
    printf '%s' "$out" | jq -e '.mode == "default"' >/dev/null && return 0
    printf '%s' "$out" | jq -e '.deny' >/dev/null || exit 0
    printf '%s\n' "$(printf '%s' "$out" | jq -r '.reason | tostring | gsub("[\r\n]+"; " ")')" >&2
    exit 2
  else
    detail=$(printf '%s' "$out" | jq -sr 'if length == 1 and (.[0] | type == "object" and (.error | type) == "string") then .[0].error | gsub("[\r\n]+"; " ") else "" end' 2>/dev/null)
    detail=${detail:-the kit CLI failed}
  fi
  echo "Blocked: source_dirs wall: $detail. Every spec-tester call that names a path is denied until it is fixed." >&2
  exit 2
}
if [ "$1" = --source-dirs ]; then
  shift
  source_wall
fi
CANDIDATES=$(echo "$IN" | jq -r '
  # A heredoc body and an exclusion (:!x, :(exclude)x, --exclude-dir=x, grep -v x)
  # name a path without reaching it.
  def find_clean: gsub("(?<o>(^|[ \t])-(path|ipath|wholename|name|iname) +)[^ \t\n;|&]+(?= +-prune)"; "\(.o)")
    | gsub("(?<o>(^|[ \t])(-not|!) +-path +)[^ \t\n;|&]+"; "\(.o)");
  def hd_rx: "<<[ \t]*(?<q>[\u0027\"])(?<d>[A-Za-z_][A-Za-z0-9_]*)\\k<q>";
  def hd: . as $t | ($t | split("\n")) as $l | ($l | length) as $n
    | def go($i; $o):
        if $i >= $n then $o
        else $l[$i] as $s
          | if ($s | contains("<<") | not) then go($i + 1; $o + [$s])
            elif ($o | join("\n") | test("[\u0027\"`()\\\\<]"))
              or ($s | test("^[ \t]*(cat|tee)(?:[ \t]+(?:<<[ \t]*([\u0027\"])[A-Za-z_][A-Za-z0-9_]*\\2|[A-Za-z0-9_./>@%+,:=~-]+))*[ \t]*$") | not) then null
            else [$s | match(hd_rx; "g") | .captures[] | select(.name == "d") | .string] as $ds
              | (reduce $ds[] as $d ($i + 1;
                  if . == null then null
                  else (first(range(.; $n) | select($l[.] == $d)) // null) as $k
                    | if $k == null then null else $k + 1 end end)) as $j
              | if $j == null then null else go($j; $o + [$s | gsub(hd_rx; "")]) end
            end
        end;
    go(0; []) | if . == null then $t else join("\n") end;
  def clean: hd
    | gsub("(:!|:\\^|:\\([^)]*exclude[^)]*\\)|--(?:exclude-dir|extend-exclude|exclude|ignore|ignore-glob|testPathIgnorePatterns)=)[^ \t\n;|&]*"; "")
    | gsub("(?<g>grep( +-[A-Za-z]+)* +-[A-Za-z]*v[A-Za-z]*) +[^ \t\n;|&]+"; "\(.g)")
    | gsub("(?<o>(^|[ \t])(-g|--glob|--iglob)(=| *)[\u0027\"]?)![^ \t\n;|&\u0027\"]*"; "\(.o)")
    | gsub("(?<s>(^|[;&|\n(])[ \t]*find([ \t][^;&|\n]*)?)"; "\(.s | find_clean)");
  def unless_excluded: if type == "string" and startswith("!") then empty else . end;
  def fields:
    [ .tool_input.file_path?, .tool_input.path?, .tool_input.notebook_path?,
      .tool_input.pattern?, (.tool_input.command? | strings | clean), (.tool_input.glob? | unless_excluded),
      .tool_input.paths?, .tool_input.files?, .tool_input.url?,
      .tool_input.source?, .tool_input.destination?, .tool_input.directory?,
      .tool_input.filePath?, .tool_input.uri? ]
    | [ .[] | .. | strings | ., (select(startswith("file://")) | ltrimstr("file://") | sub("^localhost(?=/)"; "")) ];
  def joins:
    [ (.tool_input.path? | .. | strings) as $p
      | (((.tool_input.glob? | unless_excluded), .tool_input.pattern?) | .. | strings) as $g
      | $p + "/" + $g ];
  (fields + joins) | join("\n")' 2>/dev/null) || fail "path extraction failed"
CANDIDATES=$(printf '%s' "$CANDIDATES" \
  | tr 'A-Z' 'a-z' \
  | sed -e 's|//*|/|g' -e 's|/\./|/|g' -e ':a' -e 's|[^/][^/]*/\.\./||g' -e 'ta')

for FRAG in "$@"; do
  NEEDLE=$(printf '%s' "$FRAG" | tr 'A-Z' 'a-z' | sed -e 's|//*|/|g' -e 's|/$||' -e 's/[][\.*^$+?(){}|]/\\&/g')
  # Whole path segment only: app/ blocks "app/x", "/x/app", "app;", "'app'" and "app*",
  # never "application" or "App Services". A space does not end a segment, so
  # prose that starts with the name stays allowed.
  if echo "$CANDIDATES" | grep -qE -- "(^|[^a-z0-9_.-])${NEEDLE}(/|[\"'\`;|&)<>*]|\$)"; then
    echo "Blocked: $FRAG is outside this agent's territory." >&2
    exit 2
  fi
done
for FRAG in "$@"; do
  [ "$(printf '%s' "$FRAG" | tr 'A-Z' 'a-z' | sed 's|/*$||')" = tests/acceptance ] || continue
  case "$(printf '%s' "$IN" | jq -r '.tool_name // empty')" in
    Grep|Glob) search_wall "$IN" ;;
    Bash|Monitor) printf '%s' "$IN" | jq -r '.tool_input.command // empty' | grep -Eq "$WORD" && search_wall "$IN" ;;
  esac
  break
done
exit 0
