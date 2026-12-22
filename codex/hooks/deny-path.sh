#!/bin/sh
# PreToolUse wall. Deny a tool call whose PATH FIELDS name one of the supplied paths.
#
# WHAT THIS IS. A workflow guard, not a security boundary. A shell command can
# always split or wildcard a path past a substring rule. The walls are hooks;
# the transcript audit backs them up. A block means stop and report, never
# rephrase the input until it passes.
# Tool walls (#97): the path fields include filePath and uri (MCP tools), and a file:// value is also
# matched by its path.
# Through acceptance-wall.sh it also walls view_image (by path) and MCP tools (mcp__*, read_mcp_resource,
# list_mcp_resources, list_mcp_resource_templates): denied outright to implementer and spec_tester, the
# name rule for any other subagent. write_stdin has no hook event; the kit config turns tty sessions
# off, so no shell stays open to type into (#140). Gaps (D14): code mode has no hook on exec, one on
# each inner call; for other subagents an MCP search tool, an MCP tool that runs code or reads a remote
# copy, a resource listing (the audit reads their results).
#
# Path fields only, never the whole tool input: a write whose body mentions a
# path is not access to it, and blocking that teaches evasion. Path is joined
# to both glob and pattern, because a grep or a glob splits a location that
# way. With a cwd, each candidate token is also joined to the folder a cd or
# pushd earlier in the command has moved to (else the cwd), and the cwd and
# those folders are candidates. Candidates are
# normalized so a trailing slash, a doubled slash, a dot segment or a capital
# letter does not walk past the wall.
. "${0%/*}/git-pin.sh"
input=$(cat)
# Fail closed (D8): no jq, or input that is not a JSON object, blocks the call.
fail() { echo "Blocked: guard error: $1" >&2; exit 2; }
command -v jq >/dev/null 2>&1 || fail "jq is missing"
[ -n "$input" ] || fail "empty hook input"
printf '%s' "$input" | jq -e 'type == "object"' >/dev/null 2>&1 || fail "hook input is not a JSON object"
candidates=$(printf '%s' "$input" | jq -r '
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
    | [ .[] | .. | strings | ., (select(startswith("file://")) | sub("^file://(localhost)?"; "")) ];
  def joins:
    [ (.tool_input.path? | .. | strings) as $p
      | (((.tool_input.glob? | unless_excluded), .tool_input.pattern?) | .. | strings) as $g
      | $p + "/" + $g ];
  # A token walk over each field, in order: the folder starts at the cwd; a cd or pushd token makes the next
  # token not starting with - (options, --) its target, absolute or joined to the folder, and a folder
  # reached; any other token is joined to the folder at that point.
  # Subshell scope is not tracked: after (cd x && ...), a later token still joins to x.
  # https://github.com/tayebchlyah/heldout-dev-loop/issues/457 (after a << a cd only adds a folder; over 32: a block)
  # Mirrors the Claude wall, deny-acceptance-to-subagents.sh.
  def relative($all):
    def toks: explode | map(if IN(9, 10, 11, 12, 13, 32, 34, 38, 39, 40, 41, 59, 60, 61, 62, 96, 124) then 32 else . end)
      | implode | split(" ")[] | select(length > 0);
    def folder: "/(?!\\.\\.(?:/|$))[^/]+/\\.\\.(?=/|$)" as $up
      | gsub("/\\.(?=/|$)"; "") | until(test($up) | not; sub($up; "")) | sub("^(/\\.\\.)+(?=/|$)"; "");
    def step($t; $add):
      .out = []
      | if .cd and ($t | startswith("-")) then .
        elif .cd then [.ws[] | (if $t | startswith("/") then $t else . + "/" + $t end) | folder] as $to
          | .ws = (if $add then .ws + $to | unique else $to end) | .cd = false | .out = $to
          | if (.ws | length) > 32 then error("folders") else . end
        elif $t == "cd" or $t == "pushd" then .cd = true
        elif $add then .
        else .out = [.ws[] + "/" + $t] end;
    if (.cwd // "") == "" then [] else
      .cwd as $c
      | {ws: [$c], cd: false} as $start
      | [$c] + [ $all[] | split("<<") | [.[0] // "" | toks] as $head | [.[1:][] | toks] as $tail
          | (foreach $head[] as $t ($start; step($t; false); .out[])),
            (reduce $head[] as $t ($start; step($t; false)) | reduce $tail[] as $t (.; step($t; true))
              | .ws[], (($tail | unique[]) as $t | .ws[] + "/" + $t)) ]
    end;
  (fields + joins) as $all | $all[], relative($all)[]' 2>/dev/null) || fail "path extraction failed"
candidates=$(printf '%s' "$candidates" \
  | tr 'A-Z' 'a-z' \
  | sed -e 's|//*|/|g' -e 's|/\./|/|g' -e ':a' -e 's|[^/][^/]*/\.\./||g' -e 'ta')

for denied in "$@"; do
  needle=$(printf '%s' "$denied" | tr 'A-Z' 'a-z' | sed -e 's|//*|/|g' -e 's|/$||' -e 's/[][\.*^$+?(){}|]/\\&/g')
  # Whole path segment only: app/ blocks "app/x", "/x/app", "app;", "'app'", "app -n" and "app*",
  # never "mapping" or "application".
  if printf '%s' "$candidates" | grep -qE -- "(^|[^a-z0-9_.-])${needle}(/|[\"'\`;|&)<>*[:space:]]|\$)"; then
    jq -n --arg reason "Blocked: this agent cannot access $denied" \
      '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
    exit 0
  fi
done
exit 0
