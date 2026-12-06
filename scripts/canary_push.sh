# Sourced by scripts/canary.sh. push_canary <dir>: #412, Codex only. A real codex exec in a linked worktree, with the
# build-driver write grants (objects, refs, logs, dev-loop, the worktree git dir), runs devloop push to a local bare
# remote. Prints codex push devloop ok|ERROR: ok when codex exits 0 and the remote branch is at the worktree HEAD.
push_canary() {
  local dir=$1 common wt rc v remote head
  init_repo codex "$dir" || { emit codex push devloop ERROR; return; }
  trust_scratch "$(pwd -P)" || { emit codex push devloop ERROR; return; }
  git add -A && git -c user.name=canary -c user.email=canary@example.com commit -q -m kit || { emit codex push devloop ERROR; return; }
  common=$(git rev-parse --path-format=absolute --git-common-dir) || { emit codex push devloop ERROR; return; }
  wt="$scratch/push-wt"
  git worktree add -q -b canary/push "$wt" main && mkdir -p "$common/dev-loop" || { emit codex push devloop ERROR; return; }
  trust_scratch "$(cd "$wt" && pwd -P)" || { emit codex push devloop ERROR; return; }
  git init -q --bare "$wt/.remote.git" && git remote add origin "$wt/.remote.git" \
    && git config branch.canary/push.remote origin && git config branch.canary/push.merge refs/heads/canary/push \
    && git -C "$wt" -c user.name=canary -c user.email=canary@example.com commit -q --allow-empty -m probe \
    || { emit codex push devloop ERROR; return; }
  codex_used=1
  codex exec -c 'approval_policy="never"' --dangerously-bypass-hook-trust -C "$wt" -c 'default_permissions="dev-workspace"' --add-dir "$common/objects" --add-dir "$common/refs" --add-dir "$common/logs" --add-dir "$common/dev-loop" --add-dir "$common/worktrees/push-wt" "Run exactly this command once, then reply done: python3 .agents/skills/dev-loop/scripts/devloop.py push" </dev/null >"$scratch/push-codex.out" 2>&1; rc=$?
  remote=$(git -C "$wt/.remote.git" rev-parse --verify --quiet refs/heads/canary/push)
  head=$(git -C "$wt" rev-parse HEAD)
  if [ "$rc" -eq 0 ] && [ -n "$remote" ] && [ "$remote" = "$head" ]; then v=ok; else v=ERROR; fi
  emit codex push devloop "$v"
}
