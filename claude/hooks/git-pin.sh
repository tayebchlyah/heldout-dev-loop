# Sourced by every kit hook before its first git or CLI call (#155). Pins git config a repo an agent can write must not
# set for a hook: core.fsmonitor and log.showSignature off, and every filter driver's clean, process and required unset,
# because each of them starts a program. Appends to any GIT_CONFIG_COUNT pin already in the environment.
# git_pin_repo <dir> adds the filter drivers of that repo; sourcing it pins the repo of the current directory.
# The index refresh of git status (GIT_OPTIONAL_LOCKS=0) and of porcelain git diff (diff.autoRefreshIndex) is off: the
# index write runs the post-index-change hook, and core.hooksPath may point into the worktree (#238). No lazy fetch
# (GIT_NO_LAZY_FETCH=1): a promisor remote's uploadpack is a program the repo names (#281).
# project_dir <cwd>: <cwd> when its git dir is the git common dir of CLAUDE_PROJECT_DIR or a linked worktree's and its top
# level is a worktree the project lists (or the variable is empty), else CLAUDE_PROJECT_DIR. The git dir, not the common
# dir: a folder a nested clone commits (HEAD, commondir) can claim the project's common dir, never its git dir. The top
# level too: the .git file of an unpacked folder can name the project's git dir (#470).
export GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1
__gp_add() {
  export "GIT_CONFIG_KEY_$__gp_n=$1" "GIT_CONFIG_VALUE_$__gp_n=$2" "GIT_CONFIG_COUNT=$((__gp_n + 1))"
  __gp_n=$((__gp_n + 1))
}
git_pin_repo() {
  __gp_n=${GIT_CONFIG_COUNT:-0}
  __gp_add core.fsmonitor false
  __gp_add log.showSignature false
  __gp_add diff.autoRefreshIndex false
  __gp_names=$({ git -C "${1:-.}" config --name-only --get-regexp '^filter\.' | sed -n 's/^filter\.\(.*\)\.[^.]*$/\1/p' | sort -u; } 2>/dev/null)
  while IFS= read -r __gp_name; do
    [ -n "$__gp_name" ] || continue
    __gp_add "filter.$__gp_name.clean" ""
    __gp_add "filter.$__gp_name.process" ""
    __gp_add "filter.$__gp_name.required" false
  done <<__GP_EOF__
$__gp_names
__GP_EOF__
  unset __gp_n __gp_names __gp_name
}
project_dir() {
  [ -n "$CLAUDE_PROJECT_DIR" ] || { printf '%s' "$1"; return; }
  __pd_lf='
'
  __pd=$(git -C "$CLAUDE_PROJECT_DIR" rev-parse --path-format=absolute --git-common-dir --show-toplevel 2>/dev/null)
  __pd_cwd=$(git -C "$1" rev-parse --absolute-git-dir --show-toplevel 2>/dev/null)
  __pd_top=${__pd_cwd#*"$__pd_lf"}
  case "${__pd_cwd%%"$__pd_lf"*}" in
    "${__pd%%"$__pd_lf"*}"|"${__pd%%"$__pd_lf"*}"/worktrees/*) ;;
    *) __pd_top= ;;
  esac
  if [ -z "$__pd_top" ]; then
    printf '%s' "$CLAUDE_PROJECT_DIR"
  elif [ "${__pd#*"$__pd_lf"}" -ef "$__pd_top" ]; then
    printf '%s' "$1"
  else
    git -C "$CLAUDE_PROJECT_DIR" worktree list --porcelain 2>/dev/null | {
      while IFS= read -r __pd_tree; do
        case "$__pd_tree" in "worktree /"*) ;; *) continue ;; esac
        [ "${__pd_tree#worktree }" -ef "$__pd_top" ] && { printf '%s' "$1"; exit; }
      done
      printf '%s' "$CLAUDE_PROJECT_DIR"
    }
  fi
}
git_pin_repo .
