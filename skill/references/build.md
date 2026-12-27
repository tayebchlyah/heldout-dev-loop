# Parallel build

A unit is a Track S garden slice, or a feature with an approved spec. One run per unit, started with `devloop build`. Delivery only. Command contract: `reference/cli/build.md` of the dev-loop repo; `devloop build --help` lists the options.

## Propose

Two or more units can start now when no `depends_on` links them and no file is shared in their slice `files` or plan task file lists. Propose the start in its own code block:

```
devloop build start <a> <b> ...
```

A spec unit with no `issue:` needs `--issue <target>=<n>` or `--no-issue`; a `<target>:<harness>` suffix picks the harness per unit.

Propose it at: Stage 1 end, Stage 2 end, the `/garden` recommendation (`recommend.build`), the Delivery report end.

A request for a parallel build uses `devloop build`, never a hand-run `claude -p` or `codex exec`.

## Caller

The caller does no Delivery work and never edits a child worktree. It runs `build`, runs `build status`, reads `build log`, repairs the environment (stack, disk, a lock left behind), nudges, reports. It has the Delivery autonomy grant. Its stop items: the Delivery stop items plus a run it cannot repair.

## Watch

Claude: a Monitor on `python3 .agents/skills/dev-loop/scripts/devloop.py build watch`. Codex: a background shell. Start it again when the Monitor ends while a run is live.

## Repair

`stalled`: run `build log <run>`, repair the cause, then `build nudge <run> "<message>"`. A code fix goes through a nudge, never an edit by the caller.

## Resume and stop

- `build resume <run> [--harness <h>] [<message>]`: a run that ended other than `merged`.
- `build stop <run>` or `build stop --all`.
- No discard. An abandoned unit keeps its worktree, branch, issue and claim until a human runs `cleanup` and `garden-plan slice <id> --status todo`.

## Report

One final report in the Delivery format. First what waits on the user. Then each stop item, each risk row and each `pr-waiting` PR with its `reasons`. Then each merged PR.

## Codex caller

Run `build start`, `nudge`, `resume` and `stop` with `sandbox_permissions: "require_escalated"`: an `allow` rule does not leave the sandbox under the kit profile, and `stop` signals a process group started outside it. `build watch`, `build status` and `build log` stay in the sandbox. A launch that fails: print the `build start` line for the user to run in a terminal.

## Child

A prompt with a `Build run:` line, or a pause note whose `open` has one, is a build child. It opens no issue, makes no worktree and claims nothing: the issue, branch, upstream, worktree and claim exist. The session cwd is the worktree (Claude: no `EnterWorktree`). A slice: Track S is accepted, go to Stage 5. Stage 7 push as `SKILL.md` Stage 7 says (Codex: `devloop push`). Temp files under `$TMPDIR`. The child has `DEVLOOP_BUILD_CHILD=1`: a git guard rule that asks in a main session denies in a build child; stop and report it.

A build child must never end a turn while a subagent or background run is live (one it started): a headless child ends with its turn. Claude: every `Agent` call with `run_in_background: false`; a command that can pass the 10 min foreground limit runs with `run_in_background`, then a `Monitor` until-loop waits for it in the same turn. Codex: wait for each agent and each background shell before the turn ends. The `references/claude.md` Waits rule (end the turn, the notification counts as watched) does not apply in a build child.

After its merge, a build child never runs `cleanup` and never tells the user to run it (Stage 7 post-merge step 5): the supervisor runs it when the child ends. Report line: `cleanup: by the build supervisor`.

Codex child on macOS: `gate --summary` (its re-time runs too) and `acceptance` run the project command through the build supervisor, in the confined launcher of the Stop hook: JSON `route` `supervisor`. `exit` 125 with `gate route failed` or `Sandbox startup failed` in the log is an environment failure: a stop item, never a test failure. No other command has the route: a browser, `ps` or a nested sandbox fails under a direct `scripts/gate.sh`, `logged`, `mutation` and `drive`. The launcher closes every unix socket (no Docker) and keeps the git folder read-only: a unit whose gate, acceptance or drive needs a container stack goes to a Claude child.

The kit comes from `main`: a child loads the kit installed on `main`, never a user-level or caller copy.
