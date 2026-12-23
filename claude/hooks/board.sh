#!/bin/bash
# SessionStart, UserPromptSubmit, PostToolUse, SubagentStart, Stop, SubagentStop: refresh the progress board in the
# background. Usage: board.sh session-start|prompt|post-tool|subagent-start|stop|subagent-stop. Hook input JSON on
# stdin. Always silent, exit 0.
# post-tool runs only after a task list change or a command that moves the loop (task-start, task-done, sdd-workspace,
# git commit, git worktree add (also with -C <path>), gh pr create, gh pr merge).
# The CLI comes from the main worktree of CLAUDE_PROJECT_DIR (the hook input cwd when unset). The cwd is only data on
# stdin and the process cwd. The background group holds none of the hook's pipes, so the hook returns at once.
. "${0%/*}/git-pin.sh"
input=$(cat)
if [ "$1" = post-tool ]; then
  tool=$(printf '%s' "$input" | jq -r '.tool_name // empty' 2>/dev/null)
  case "$tool" in
    TaskCreate|TaskUpdate) ;;
    *)
      command=$(printf '%s' "$input" | jq -r '.tool_input.command // empty' 2>/dev/null)
      case "$command" in
        *task-start*|*task-done*|*sdd-workspace*|*"git commit"*|*"git worktree add"*|*"gh pr create"*|*"gh pr merge"*) ;;
        *"git -C "*" commit"*|*"git -C "*" worktree add"*) ;;
        *) exit 0 ;;
      esac ;;
  esac
fi
cwd=$(printf '%s' "$input" | jq -r '.cwd // empty' 2>/dev/null)
project="${CLAUDE_PROJECT_DIR:-${cwd:-.}}"
[ -n "$cwd" ] || cwd="$project"
main=$(git -C "$project" worktree list --porcelain 2>/dev/null | sed -n 's/^worktree //p' | head -n 1)
[ -n "$main" ] || exit 0
cli="$main/.agents/skills/dev-loop/scripts/devloop.py"
[ -f "$cli" ] || exit 0
git_pin_repo "$cwd"
{ printf '%s' "$input" | (cd "$cwd" && python3 -I "$cli" board --event "$1"); } </dev/null >/dev/null 2>&1 &
exit 0
