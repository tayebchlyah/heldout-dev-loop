#!/bin/sh
# Codex PreToolUse wall (D9), matcher .* : every tool call that fires a hook, because a future tool
# name cannot be listed.
# agent_id is present only in a subagent call.
# spec_tester: no path names src/, app/, backend/ or frontend/. Any other subagent: no path names
# tests/acceptance. Main session: no apply_patch of a file under tests/acceptance/. Its Bash read, search and
# run rule (#421): in a walled worktree (a linked worktree on a branch with a / whose first segment is not
# release, dev-loop.json at its top) Bash goes to devloop.py search-wall: no read, search or run of the suite
# until the first Stage 6 review table of review-save. A release/ branch and the main checkout stay open; the
# hook cwd is the session cwd, so a session started in the main checkout is open. Read: every word of
# every command in a simple command is an operand but options, non-path positions and echo/printf words.
# Run: no word position. Written gaps: a path in a variable or a substitution but $PWD and $HOME, input
# redirection, git object syntax (git show HEAD:path), a $( ) inside double quotes, paths xargs reads
# from stdin, a run through a command word of the run exception list (git bisect run), an early
# review-save, a path into a walled worktree from a cwd outside it.
# Subagent run rule: every subagent but spec_tester, in every checkout, cannot run the suite.
# apply_patch (and its Edit, Write aliases): the paths are the patch file headers, never the body.
# Every caller: no apply_patch of an installed kit file (kit files change only by upgrade).
# Deny: exit 2 and one stderr line. The path match is deny-path.sh, in this folder.
# source_dirs (#302): spec_tester only, for Bash, apply_patch, Edit, Write, view_image and skillsread, after the kit
# file rule, on the original input. Repo: the first worktree of cwd. A source_dirs key at its main ref: devloop.py
# source-wall of the kit copy that holds this hook decides (deny, allow, or mode default: the four-folder match);
# no CLI or a CLI error blocks with a message naming source_dirs. No key: the four-folder match, no CLI call.
#
# A workflow guard, not a security boundary: a block means stop and report, never rephrase the call.
# One exception: after a search-scope block, search again on named source folders or with the suite excluded.
# Search rule (#91): the Bash of a subagent but spec_tester cannot run a recursive search (grep -r, rg,
# git grep, find) whose root is tests/acceptance or a folder above it, unless it excludes the
# suite; the engine is devloop.py search-wall of the main checkout (a bare first entry of git worktree list:
# the first worktree on branch main, when KIT_ROOT is not set), called on every subagent Bash, and
# no CLI or a CLI error blocks; with a bare layout and no worktree of main that holds the kit, the line is
# "Blocked: guard error: search check failed: no worktree of main holds the kit". Not walled: wrappers (xargs, env, command, sh -c, bash -c, eval), and ls -R, tree,
# fd, ag, ack, git ls-files. The audit path rule backs up the search tools.
# Tool walls (#97): MCP tools (mcp__*, read_mcp_resource, list_mcp_resources, list_mcp_resource_templates)
# are denied to implementer and spec_tester; any other subagent gets the name rule on the path fields,
# filePath and uri included, a file:// value by its path. view_image is walled by path: spec_tester the
# source folders, any other subagent tests/acceptance. The main session keeps every tool. Code mode: no
# hook fires on exec, one fires on each inner tool call. No hook fires on write_stdin: the kit config
# sets features.unified_exec_tty = false, so no tty shell stays open to type into (#140). Not walled:
# for other subagents an MCP search tool, an MCP tool that runs code or reads a remote copy, a resource
# listing; the audit reads their results.
# Web tools (#240): a tool whose name starts with web (web.*) is denied to implementer and spec_tester with
# agent_id set, whatever its input; every other caller exits 0 with no path rule. The hosted web
# search tool reaches no hook. The denial names the NEEDS_FACT exit.
# Role tool list (#283): implementer and spec_tester with agent_id set may call only Bash, apply_patch,
# Edit, Write, view_image, update_plan, clockcurr_time, clocksleep, get_context_remaining, skillslist,
# skillsread and skillsinstallations, after the web and MCP rules above. Edit and Write are matcher
# aliases of apply_patch and take its patch rule; skillsread gets the path rule on every input string,
# at any depth. Every other name, a missing one included, is denied to them, whatever its input: the
# codex_tui task tools (codex_tuicreate_thread, codex_tuifork_thread, ...), the collaboration and
# multi_agent tools, a future tool. The denial names the NEEDS_FACT exit. Every other caller exits 0 on
# an unlisted name, with no path rule. Written gaps: no hook fires on write_stdin, the outer exec and
# wait of code mode, tool_search, the hosted web search tool or a freeform extension tool; a subagent
# other than these 2 keeps the TUI task tools, and a TUI thread has no agent_id, so it gets the main
# session rules.
# Collaboration tools (#273): Codex 0.166.0 gives the v1 spawn bare, every other v1 tool as
# multi_agent_v1<name>; no role setting closes these tools; collaboration.*, the multi_agent names and
# the bare v1 names fall under the role tool list, which denies them. An mcp__ tool
# keeps the MCP rule, whatever its name ends with. No tools key or skill list in the Codex agent files:
# Codex has no Skill tool that starts a fork. Written gap: a subagent other than these 2 keeps the
# tools, and can still start a spec_tester child.
# No wall on a nested harness started from the shell (claude -p, codex exec, another agent CLI): the
# child has no agent_id, so it gets the main session rules, reads open. The audit does not read its
# transcript, only what it prints to the parent. A deny by name does not close the route.
. "${0%/*}/git-pin.sh"
input=$(cat)
# Fail closed (D8): no jq, or input that is not a JSON object, blocks the call.
fail() { echo "Blocked: guard error: $1" >&2; exit 2; }
command -v jq >/dev/null 2>&1 || fail "jq is missing"
[ -n "$input" ] || fail "empty hook input"
printf '%s' "$input" | jq -e 'type == "object"' >/dev/null 2>&1 || fail "hook input is not a JSON object"
field() { printf '%s' "$input" | jq -r "$1 // empty"; }
agent_id=$(field .agent_id) agent_type=$(field .agent_type) tool=$(field .tool_name) cwd=$(field .cwd)
walled() {
  [ -n "$cwd" ] || return 1
  w_git=$(git -C "$cwd" rev-parse --absolute-git-dir 2>/dev/null) || return 1
  w_common=$(cd "$cwd" && cd "$(git rev-parse --git-common-dir 2>/dev/null)" 2>/dev/null && pwd -P) || return 1
  [ "$(cd "$w_git" && pwd -P)" != "$w_common" ] || return 1
  w_branch=$(git -C "$cwd" symbolic-ref --short -q HEAD 2>/dev/null)
  if [ -z "$w_branch" ]; then
    for w_state in rebase-merge rebase-apply; do
      [ -d "$w_git/$w_state" ] || continue
      [ -f "$w_git/$w_state/head-name" ] && w_name=$(cat "$w_git/$w_state/head-name") && w_branch=${w_name#refs/heads/}
      break
    done
  fi
  case "$w_branch" in */*) ;; *) return 1 ;; esac
  [ "$(printf '%s' "${w_branch%%/*}" | tr 'A-Z' 'a-z')" != release ] || return 1
  w_top=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || return 1
  [ -f "$w_top/dev-loop.json" ]
}
search_check() {
  main=$KIT_MAIN
  [ -n "$main" ] || main=$(git -C "$cwd" worktree list --porcelain 2>/dev/null | awk 'NR==1{first=substr($0,10)} /^worktree /{p=substr($0,10);b=""} /^bare$/{bare=1} /^branch /{b=substr($0,8)} /^$/{if(!bare)exit; if(b=="refs/heads/main"){print p;exit}} END{if(!bare)print first}')
  cli=${KIT_ROOT:-$main}/.agents/skills/dev-loop/scripts/devloop.py
  if [ ! -f "$cli" ]; then
    [ -z "$KIT_ROOT" ] && git -C "$cwd" worktree list --porcelain 2>/dev/null | grep -qx bare \
      && fail "search check failed: no worktree of main holds the kit"
    fail "search check failed"
  fi
  out=$(printf '%s' "$input" | python3 -I "$cli" search-wall 2>/dev/null) || fail "search check failed"
  printf '%s' "$out" | jq -e 'type == "object"' >/dev/null 2>&1 || fail "search check failed"
  if [ "$(printf '%s' "$out" | jq -r '.deny')" = true ]; then
    printf '%s\n' "$(printf '%s' "$out" | jq -r '.reason')" >&2
    exit 2
  fi
}

case "$tool" in
  web*)
    if [ -n "$agent_id" ]; then
      case "$agent_type" in
        implementer|spec_tester)
          echo "Blocked: $tool is closed to this agent: the web holds a public copy of the repository. For an outside fact the brief and the repository do not give, stop and report NEEDS_FACT: <question>." >&2
          exit 2 ;;
      esac
    fi
    exit 0 ;;
  mcp__*|read_mcp_resource|list_mcp_resources|list_mcp_resource_templates) ;;
  *)
    if [ -n "$agent_id" ]; then
      case "$agent_type" in
        implementer|spec_tester)
          case "$tool" in
            Bash|apply_patch|Edit|Write|view_image|update_plan|clockcurr_time|clocksleep|get_context_remaining|skillslist|skillsread|skillsinstallations) ;;
            *)
              echo "Blocked: ${tool:-(no tool name)} is closed to this agent: it is not on the tool list of this role. For an outside fact the brief and the repository do not give, stop and report NEEDS_FACT: <question>." >&2
              exit 2 ;;
          esac ;;
      esac
    fi ;;
esac

if [ -n "$agent_id" ] && [ "$agent_type" = spec_tester ]; then
  set -- src/ app/ backend/ frontend/
else
  set -- tests/acceptance
fi
# Relative paths resolve against the cwd as a repo path, so a repo that sits under a folder named src
# or app is not walled whole. Outside a git repo: the cwd itself. Never empty: deny-path.sh splits
# the command into tokens only with a cwd. An absolute path inside the repo is matched as its
# repo-relative path, for the same reason.
base= top=
[ -z "$cwd" ] || base=$(git -C "$cwd" rev-parse --show-prefix 2>/dev/null) || base=$cwd
[ -z "$cwd" ] || top=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || top=
base=${base:-.}
# jq prelude of both filters below: $tops (the repo top, also without or with /private, longest first)
# and rel, which turns "<top>/" into "./" and a bare <top> into ".". Never into "": a path glued to a
# flag (-I<top>/src) must keep the slash before its first segment.
rel='($t | if . == "" then [] else [., (if startswith("/private/") then .[8:] else "/private" + . end)] end
    | sort_by(-length)) as $tops
  | def rel: reduce $tops[] as $x (.; split($x + "/") | join("./") | split($x) | join("."));'

case "$tool" in
  Bash) route=shell ;;
  view_image|skillsread|mcp__*|read_mcp_resource|list_mcp_resources|list_mcp_resource_templates) route=fields ;;
  apply_patch|Edit|Write) route=patch ;;
  *) exit 0 ;;
esac
[ -z "$agent_id" ] && [ "$tool" = Bash ] && walled && search_check
if [ "$route" = fields ] && [ -n "$agent_id" ] && [ "$tool" != view_image ] && [ "$tool" != skillsread ]; then
  case "$agent_type" in implementer|spec_tester) echo "Blocked: MCP tools are closed to this agent. Read and search named folders with the file tools or the shell." >&2; exit 2 ;; esac
fi
if [ "$route" != patch ]; then
  [ -n "$agent_id" ] || exit 0
  call=$(printf '%s' "$input" | jq --arg b "$base" --arg t "$top" --arg n "$tool" "$rel"'
  .cwd = $b | .tool_input |= walk(if type == "string" then rel else . end)
  | if $n == "skillsread" then .tool_input = {paths: [.tool_input | .. | strings]} else . end' 2>/dev/null) || fail "cannot rewrite cwd"
else
  call=$(printf '%s' "$input" | jq --arg b "$base" --arg t "$top" "$rel"'
    {tool_input: {paths: [ (.tool_input.command // .tool_input.patch // "") | strings | splits("\n")
      | capture("^\\*\\*\\* (Add File|Update File|Delete File|Move to): (?<p>.+)$").p | sub("[ \t\r]+$"; "")
      | if startswith("/") then rel else $b + "/" + . end ]}}' 2>/dev/null) || fail "cannot read the patch headers"
fi
# Every caller: an installed kit file changes only by upgrade (the same list as the Claude wall),
# matched on repo-relative paths only: a user-level ~/.codex/agents/implementer.toml is not a kit file.
# The header paths come out as ./x (absolute in the repo) or <base>/x (relative); outside a git repo
# base is the cwd, so the repo top is the cwd. Any other absolute path is dropped (not a kit path).
# A shell write is left to seal-check (kit-changed).
if [ "$route" = patch ]; then
  kit='^(\.agents/skills/(dev-loop|pause|continue|release-audit|garden|release|release-notes)|\.claude/skills/(dev-loop|pause|continue|release-audit|garden|release|release-notes)|\.dev-loop)(/|$)|^\.codex/rules/dev-loop\.rules$|^\.claude/agents/(implementer|spec-tester)\.md$|^\.codex/agents/(final-reviewer|implementer|planner|security-reviewer|spec-tester|task-reviewer)\.toml$'
  normalize() { tr 'A-Z' 'a-z' | sed -e 's|//*|/|g' -e 's|/\./|/|g' -e ':a' -e 's|[^/][^/]*/\.\./||g' -e 'ta'; }
  repo_rel() { awk -v t="$1" 'BEGIN { p = index(t, "/private/") == 1 ? substr(t, 9) : "/private" t }
    /^\// { if (t != "" && index($0, t "/") == 1) $0 = substr($0, length(t) + 2)
            else if (t != "" && index($0, p "/") == 1) $0 = substr($0, length(p) + 2)
            else next }
    { sub(/^(\.\/)+/, ""); print }'; }
  kit_top=$(printf '%s' "${top:-$cwd}" | sed 's|/*$||' | normalize)
  if printf '%s' "$call" | jq -r '.tool_input.paths[]' | normalize | repo_rel "$kit_top" | grep -Eq "$kit"; then
    echo "Blocked: installed dev-loop kit file. Kit files change only by upgrade: change dev-loop, then run upgrade." >&2
    exit 2
  fi
fi
source_key() {
  src_top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || return 1
  src_ref=
  for r in refs/remotes/origin/main refs/heads/main; do
    git -C "$src_top" rev-parse --verify -q "$r^{commit}" >/dev/null 2>&1 && { src_ref=$r; break; }
  done
  [ -n "$src_ref" ] || return 1
  if src_listed=$(git -C "$src_top" ls-tree --full-tree --name-only "$src_ref" -- dev-loop.json 2>/dev/null); then
    [ -n "$src_listed" ] || return 1
    git -C "$src_top" cat-file blob "$src_ref:dev-loop.json" 2>/dev/null \
      | jq -e 'type == "object" and (has("source_dirs") | not)' >/dev/null 2>&1 && return 1
  fi
  return 0
}
source_wall() {
  case "$tool" in Bash|apply_patch|Edit|Write|view_image|skillsread) ;; *) return 0 ;; esac
  src_repo=
  [ -z "$cwd" ] || src_repo=$(git -C "$cwd" worktree list --porcelain 2>/dev/null | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}')
  [ -n "$src_repo" ] && source_key "$src_repo" || return 0
  src_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
  src_cli=
  case "$src_dir" in
    */.dev-loop/hooks/codex) src_cli=${src_dir%/.dev-loop/hooks/*}/.agents/skills/dev-loop/scripts/devloop.py ;;
    */codex/hooks) src_cli=${src_dir%/*/hooks}/skill/scripts/devloop.py ;;
  esac
  [ -n "$src_cli" ] && [ -f "$src_cli" ] || src_cli=
  if [ -z "$src_cli" ]; then
    src_detail="no kit CLI"
  elif src_out=$(printf '%s' "$input" | python3 -I "$src_cli" source-wall --repo "$src_top" 2>/dev/null) \
    && printf '%s' "$src_out" | jq -se 'length == 1 and (.[0] | type == "object" and (.deny | type) == "boolean")' >/dev/null 2>&1; then
    printf '%s' "$src_out" | jq -e '.mode == "default"' >/dev/null && return 0
    printf '%s' "$src_out" | jq -e '.deny' >/dev/null || exit 0
    printf '%s\n' "$(printf '%s' "$src_out" | jq -r '.reason | tostring | gsub("[\r\n]+"; " ")')" >&2
    exit 2
  else
    src_detail=$(printf '%s' "$src_out" | jq -sr 'if length == 1 and (.[0] | type == "object" and (.error | type) == "string") then .[0].error | gsub("[\r\n]+"; " ") else "" end' 2>/dev/null)
    src_detail=${src_detail:-the kit CLI failed}
  fi
  echo "Blocked: source_dirs wall: $src_detail. Every spec-tester call that names a path is denied until it is fixed." >&2
  exit 2
}
if [ -n "$agent_id" ] && [ "$agent_type" = spec_tester ]; then
  source_wall
fi
verdict=$(printf '%s' "$call" | sh "$(dirname "$0")/deny-path.sh" "$@") || exit 2
if [ -n "$verdict" ]; then
  reason=$(printf '%s' "$verdict" | jq -r '.hookSpecificOutput.permissionDecisionReason' 2>/dev/null) \
    || fail "unreadable deny-path verdict"
  echo "$reason" >&2
  exit 2
fi
if [ "$tool" = Bash ] && [ -n "$agent_id" ] && [ "$agent_type" != spec_tester ]; then
  search_check
fi
exit 0
