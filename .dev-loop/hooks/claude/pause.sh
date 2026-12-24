#!/bin/bash
# StopFailure(rate_limit): write the pause note of the feature worktree, so another session can take the work over.
# Hook input JSON on stdin goes to `devloop.py pause --event`, the CLI of the top level of the folder project_dir of
# git-pin.sh picks for the hook cwd (it skips a folder that is not a feature worktree): the cwd in a worktree of the
# project, else (a nested clone) the project, then on the project. Output and exit code are ignored by Claude Code:
# always silent, exit 0.
. "${0%/*}/git-pin.sh"
input=$(cat)
cwd=$(printf '%s' "$input" | jq -r '.cwd // empty' 2>/dev/null)
[ -d "$cwd" ] || exit 0
picked=$(project_dir "$cwd")
if [ "$picked" != "$cwd" ]; then
  cwd=$picked
  input=$(printf '%s' "$input" | jq --arg dir "$cwd" '.cwd = $dir')
fi
top=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || exit 0
cli="$top/.agents/skills/dev-loop/scripts/devloop.py"
[ -f "$cli" ] || exit 0
git_pin_repo "$cwd"
printf '%s' "$input" | (cd "$cwd" && python3 -I "$cli" pause --event) >/dev/null 2>&1
exit 0
