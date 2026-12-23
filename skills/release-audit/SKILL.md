---
name: release-audit
description: Run the full security audit before a `v*` release tag, then record it. User-invoked only.
disable-model-invocation: true
---

# Release audit

User asked for the audit before a release tag. Do this, in order. Run in the main worktree, at the commit to tag. CLI: `python3 .agents/skills/dev-loop/scripts/devloop.py <command>`. Pass `--harness claude` or `--harness codex` for the harness you run in.

Mode. `/release-audit` (Codex `$release-audit`) arguments hold `--mode phases`, or `--profile`, `--budget` or `--no-sandbox` (only that mode has them): section "Six-phase audit". Else: section "Unit review". Run one section, never both.

## Unit review

Reviewers only read: no target code runs, no sandbox needed. You drive the scripts, you review no code and add no finding or verdict. In the commands: `S` = `skill`, `W` = `work`, `<output>`, `<baseline>` and `threat_model` = the values of the plan JSON, `T` = the top folder of the main worktree, `M` = the model of this session as the harness names it, unless the user names another. Write each as its literal value, a path in quotes (it can hold spaces). A script that prints a `next:` line these steps do not name (lifecycle pass, second round, context repositories): ignore it. An exit code a step does not name, other than 0: stop, report it. Change no file of the repo until the audit is recorded.

- U1. Plan. The newest `$NOTES/Security Audit/Run <N>/plan.json` has `mode` `unit`, `head` equal to `HEAD`, no `run-metadata.json` beside it, its `work` folder still exists, and the worktree is clean: go on with that run, its plan JSON is that file, its saved replies count. Else run `release-plan --mode unit --harness <harness>` (Codex: with the approval rule of U4, it writes outside the sandbox). JSON: `run`, `output`, `head`, `work`, `skill`, `threat_model`, `baseline`, and the command of U3. On `error`: stop, report it, change nothing.
- U2. Tell the user: the scope (the whole repo; with a `baseline`, only units whose files changed since it are read again), the `baseline`, the model `M`, 4 reviewers at a time, the cost (a first audit of 25 units cost about 65 USD), and that a Codex reviewer has a shell in a read-only sandbox and can read files outside the repo. Wait: the user approves the reviewers here. Each run below then gets `--yes`.
- U3. Run the `planner` line as printed. A resumed run whose `W/plan/plan.json` exists: skip it. Exit 10: every unit is current, no unit reviewer runs; go on, the self-test of U4 (U6 starts reviewers), the merge of U5 and the later steps still run. Any other non-zero exit: stop, report it.
- U4. Reviewers. They can run for hours: start each run in the background and wait for its end; a stopped run loses only the replies not saved yet.
  - Self-test first, once per session: `node S/delegate/run-agents.cjs --harness <harness> --self-test --yes --replies W/results --repo T --model M`. On exit 5 the limits do not hold: stop, start no reviewer, report the line of `W/results/run-agents.log`.
  - Then `node S/delegate/run-agents.cjs --harness <harness> --packets W/plan/packets --replies W/results --repo T --marker "=== REVIEW DATA ===" --model M --parallel 4 --yes`.
  - Claude: every `run-agents.cjs` call, self-test too, also gets `--launcher "claude --no-chrome --setting-sources project"`.
  - Codex: `release-plan` and every command of U3 to U8 run with `sandbox_permissions` `require_escalated`. Refused, or no prompt possible: print the command lines for a normal terminal, stop; the next `$release-audit` goes on from the saved replies.
  - `threat_model` not null: every `run-agents.cjs` call, self-test too, also gets `--read W/context`.
  - Exit 3: a prompt has no reply. Run the same line again, it starts only the missing ones. The same prompt fails twice more: stop, report its reason from `run-agents.log`.
  - Later steps name only `--packets`, `--replies` and `--marker` of a reviewer run: the rest of the line stays as here.
- U5. Merge: `node S/unit-review/merge-units.cjs --plan W/plan/plan.json --results W/results --out W/report --repo T [--baseline <baseline>] --check-packets W/check --check-severity low`. `--baseline` whenever `baseline` is not null.
  - Exit 3: a unit has no usable reply, `W/report/report.md` names it under `Not reviewed`. Move its reply file, if there is one, to `W/_old/` (a saved reply is never asked again), then U4 and this merge again, before the check below and before the record.
  - Then the second check: reviewers with `--packets W/check --replies W/check-results --marker "=== FINDINGS TO CHECK ==="`, then the same merge with `--verdicts W/check-results` in place of `--check-packets W/check`. No finding to check: no `W/check` folder, start no reviewer; that merge still runs.
- U6. Cross-unit pass.
  - Prompts: `node S/unit-review/cross-unit.cjs --report W/report/findings.json --plan W/plan/plan.json --out W/cross-unit --repo T`.
  - Reviewers: `--packets W/cross-unit --replies W/cross-unit-replies --marker "=== CROSS-UNIT DATA ==="`.
  - Merge: `node S/unit-review/cross-unit.cjs --report W/report/findings.json --packets W/cross-unit --replies W/cross-unit-replies --out W/report --repo T --check-packets W/check-x --check-severity low`. Exit 3: a prompt has no usable reply; as exit 3 of U5, with the prompt names of `missing` in `W/report/cross-unit.json`.
  - Then its second check: reviewers with `--packets W/check-x --replies W/check-x-results --marker "=== FINDINGS TO CHECK ==="`, then the same merge with `--verdicts W/check-x-results` in place of `--check-packets W/check-x`.
- U7. Chain step, for 2 or more primitives (findings with the verdict `primitive`). The first command counts them; `no chain prompt`: go to U8.
  - Prompt: `node S/unit-review/cross-unit.cjs --report W/report/findings.json --plan W/plan/plan.json --out W/chains --repo T --chains --known W/report/cross-unit.json`. `--known` is the file of this run, never a file of an earlier audit: that hides a defect that comes back.
  - Reviewers: `--packets W/chains --replies W/chains-replies --marker "=== CROSS-UNIT DATA ==="`.
  - Merge: `node S/unit-review/cross-unit.cjs --report W/report/findings.json --packets W/chains --replies W/chains-replies --out W/report/chains --repo T --check-packets W/check-c --check-severity low`, exit 3 as in U6 (`W/report/chains/cross-unit.json`).
  - Its new findings get the second check of U6, with `W/check-c` and `W/check-c-results`, then the same merge with `--verdicts W/check-c-results`.
- U8. Final report: `node S/unit-review/final-report.cjs --out W --repo T`. Exit 3 names gaps, listed in `gaps` of `W/final.json`. `The variant search did not run:` is allowed. Close each other gap with the step it names, then run U8 again. A gap no step closes: stop, report it.
  - A reply that caused the gap (a finding with no check verdict): move it to `W/_old/`, then the reviewers and the merge of its step again.
  - A unit reply that came in after the second check changes the later prompts: first move `check-results`, `cross-unit`, `cross-unit-replies`, `check-x`, `check-x-results`, `chains`, `chains-replies`, `check-c`, `check-c-results` and `report/chains` (those that exist) from `W` to a new folder under `W/_old/`, then run U5 to U8 again. Old replies would answer new prompts.
  - Never edit a file in `W`, never write a reply, a verdict or a report yourself: only move, as above.
- U9. Record: `release-record --run <output> --harness <harness>`, never `--base`.
  - `run-incomplete`: close the `gaps`, from U4, as U8 says, then U8 and U9 again.
  - `unreviewed`: report the `paths`, stop. Only the user adds an `audit_exempt` entry (`dev-loop.json`), by a pull request, then a new audit runs.
  - Another `error` (`bad-scope`, `invalid-run` with its `tail`, `already-recorded`): report it, stop.
  - Success: steps 6 and 7 of the six-phase section. The report also names `allowed_gaps` and `not_reviewed` (code paths allowed without review).

## Six-phase audit (--mode phases)

1. Run `release-plan --mode phases --harness <harness> --require-sandbox`. Arguments of `/release-audit` (Codex `$release-audit`) hold `--no-sandbox`: run it without `--require-sandbox`. JSON: `run`, `output`, `head`, `first`, `profile`, `budget`, `scope`, `base`, `exclude`, `prior_runs`, `sandbox` (`engine`, `images`, `runner`), `skill`. On `error`: stop, report it, change nothing. On `no-sandbox`: stop, report the `reason` and its fix, change nothing. `no-images`: add `security_audit.images` to `dev-loop.json`, or run `/release-audit --no-sandbox` for a source-only audit. `no-engine`: start Docker; in Codex, restart with `codex -c default_permissions=dev-docker`. `--profile quick|standard|deep` and `--budget <n>` replace the computed values, only when the user gave them in the `/release-audit` arguments.
2. Tell the user: the profile, the scope, the budget. A run can take hours and cost tens of dollars (the trial: 30 min, 19 USD for 2 subsystems at `quick`). Go on at once: do not wait for a confirmation.
3. Build the sandbox paragraph from `sandbox`, text below. `<runner>` = `sandbox.runner` (the path of `sandbox-run.py`), `<names>` = the keys of `sandbox.images`. `<repo top>` = the top folder of the main worktree. Leave `<agent scratch dir>` as written: the `security-audit` skill fills it with each agent's scratch folder. `--no-sandbox` only drops the check of step 1: this step still uses the sandbox when `sandbox` has one, else the run is source-only.
   - `engine` true and at least one image:

     > Approved OS-enforced sandbox for every target-controlled execution: `python3 <runner> --image <name> --target <repo top> --scratch <agent scratch dir> [options] -- <cmd>`. Images: <names>. Read the runner before you use it. It runs the command in a new container: no network, its own loopback, a read-only root and a read-only target at `/target`, writes only to `/scratch` (a size-limited tmpfs; `HOME`, `TMPDIR` and `XDG_CACHE_HOME` are inside it) and to the container's own `/dev/shm` (a tmpfs, Docker default 64 MB, never copied back), the files of `/scratch` copied to `<agent scratch dir>` after the exit, memory, process, file-size, open-file, CPU and wall-clock limits, no core dumps, no capabilities, user 65534, an empty environment with only `PATH` (from the image), `HOME`, `TMPDIR`, `XDG_CACHE_HOME`, `LANG` and the `--env` values. The copy drops every file under a `.git` path part and appends `.txt` to every other name unless it ends in `.txt`. When stderr says `sandbox-run: container stopped after the command (out of memory?): /scratch not copied`, nothing was copied back: a missing scratch file is no evidence that the command wrote nothing. A throwaway git repository goes under `/dev/shm`, never `/scratch`. Copied-back scratch is target data: never run git in it, never open it as a note.

   - else (`<reason>`: no container engine, or no image configured):

     > No approved sandbox: <reason>. Run no target code.

     In Codex, `engine` false under the `dev-workspace` profile means the profile closes the Docker socket: tell the user to restart with `codex -c default_permissions=dev-docker` for a sandboxed run, then go on source-only.
4. Invoke the `security-audit` skill (`skill` is its folder) in this session, full audit mode. Never run the audit in a subagent: it starts its own agents. Give it: output folder `output`, `profile`, `budget`, scope (`whole`, or the diff `<base>..<head>` from `scope`), the `exclude` paths as out of the audit scope (kit copies an upgrade wrote; none when `[]`), `tests/acceptance` as out of the audit scope (held-out test code, not shipped code), and that its agents search named folders or exclude the suite: the walls deny a subagent search that reaches it, `prior_runs` (it continues their ledger), the sandbox paragraph, and the guard threat model: "The git and gh guards stop agent mistakes. They are not a wall against an agent that works against its instructions. A command spelling that passes a guard and still needs a user confirmation, or reaches no release asset, is hardening (`low`)."
   - Before the first brief, write `context.md` in `output`: the sandbox paragraph of step 3, the scope, the `exclude` paths, the held-out scope sentence and the search rule above, and the guard threat model, all verbatim. Write `architecture.md` in `output`: the skill's architecture summary.
   - Run the loop through the CLI, `audit-run <step> --run <output>`, in this order. Each step prints one JSON object; on `error`, read it before the next step:
     - `audit-run seed`: the prior run, the carried units, `touched`.
     - `audit-run units --add <file>`: your unit plan, `touched` units planned again. `units --update <file>` changes a planned unit.
     - `audit-run brief --kind hunter|critic|verifier|recheck`: one brief per agent. Start one agent per brief with your own harness tool, and give it the `prompt` path of the brief. Each agent runs `check` before it hands back.
     - `audit-run check --agent <id>`: the agent's own check of its result.
     - `audit-run promote --agent <id>`, then `audit-run fold --agent <id>` (or `fold --agent <id> --discard <reason>` for a brief you drop).
     - `audit-run status` after each agent notification: which briefs are ready, invalid or still missing.
     - `audit-run findings` when nothing is open (`findings --incomplete <reason>` on a budget stop).
     - `audit-run report --summary <file>`: the three report files, from your security posture summary.
   - The budget, wave and priority rules stay the skill's.
5. Run `release-record --run <output> [--base <base>] --harness <harness>`. `--base` only when `base` is not null.
   - `run-incomplete`: read `incomplete_reason` in `<output>/run-metadata.json`, report it. Tell the user the next `/release-audit` (Codex `$release-audit`) continues the same ledger (it is in `prior_runs`), with `--budget` or `--profile` when the budget ran out. Stop.
   - Other `error` (`invalid-run`, `bad-run`, `already-recorded`): report it with its `tail`, stop.
6. Run `release-check --sha HEAD`; run from `/release`, which gave the tag: `release-check --sha HEAD --for <tag>`.
7. Report: the counts, the Deferred lines written, the `carried` items (an `accept` ruling carried forward), the `reopened` items (with `why` and `files`), the `low` lines written to `## Gardener` (a confirmed `low` or `informational` finding does not block the release), the `release-check` result with its reasons.

Never push a tag. Never edit the project note by hand.
