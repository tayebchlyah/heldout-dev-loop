---
name: garden
description: Weekly plan of the `## Gardener` and open `## Deferred` items of the project note into ranked slices, then one slice session per slice. No argument plans, with an id starts that slice. User-invoked only.
disable-model-invocation: true
---

# Garden

Two modes. No argument: the plan run, in the main checkout, on `main`. `/garden <id>` (Codex `$garden <id>`): the slice session for slice `<id>`. CLI: `python3 .agents/skills/dev-loop/scripts/devloop.py <command>`. Contract of `garden-plan`: `reference/cli/garden-plan.md`.

## Inputs

- `$NOTES`: output of `python3 .agents/skills/dev-loop/scripts/notes_path.py`.
- Project note: `$NOTES/Project Note.md`, else `$NOTES/<notes folder name>.md`. Its `## Gardener` and `## Deferred` sections.
- Log: `$NOTES/Gardener Log.md`.
- Plan: `$NOTES/Gardener Plan.md` and `.json`. Written only by `garden-plan`, never by hand.
- The `stacks:` line of the repo `AGENTS.md`, and the lint configuration files the repo has.

No notes path, or no project note: stop, report, change nothing.

## Plan run

1. `garden-plan sync`: merge bookkeeping of the slice PRs and old PR prefixes.
2. `garden-plan items`: the open items, `new`, `fix_rulings`, the current `plan`.
3. Write the judgment JSON (shape of `write`) in a file under `$TMPDIR`, never in the repo. Name only new items, items whose verdict or tier changes, and items of a removed slice. Slices: the full list of `todo` slices after the run.
4. `garden-plan write --in <file>`. Error: fix the file, run it again.

A plan run builds nothing: no slice, no build subagent, no issue.

Report: verdict counts, slices, waves, each `fix_rulings` item whose issue `gh issue view <n> --json state` gives closed (for a user ruling, `references/deferred.md`), then the recommendation.

## Verdicts

One verdict per item:

- `encode`: seen two times. It gets a check.
- `fix`: a single defect or cleanup worth a slice.
- `keep`: seen one time. Stays in the inbox.
- `drop`: one-line reason: nitpick, hypothetical, taste, or the code is gone.

Seen two times: the item names the same finding in two or more places (the `lint candidate` mark), or the same finding is in another item or in a `drop` row of the log. You decide what "the same finding" is.

A Deferred item is never `drop`. `/garden` never accepts, closes or drops a Deferred item on a reading. A `waive` item stays open.

## Tiers

- `P0`: security.
- `P1`: correctness bug or blocker.
- `P2`: large workflow gain.
- `P3`: `encode`.
- `P4`: cleanup or standards.

A `keep` item enters a slice only at `P0` to `P2`. A `drop` item is in no slice.

## Slices

One module or seam: a fresh agent finishes it from its brief alone. Items that touch the same files go in one slice.

- `files`: each file whose content the slice changes, never a one-line index entry (an `AGENTS.md` map line, a test `README.md` line).
- `depends_on`: the slices that must merge first.
- `track`: `S` by default. `M` when it changes a declared interface or a CLI contract, or holds a `P2` workflow change that needs a spec.
- Keep a slice by its `G<n>` id, a new one by a `new-` key. A slice in progress never changes.

## Recommendation

`write` gives `recommend`:

- `same-session`: build the one startable slice now, as a slice session.
- `new-sessions`: one new session per startable slice. Print each start line `/garden <id>` (Codex `$garden <id>`) from `recommend.lines` in its own code block.
- `none`: no startable slice.
- `build` (not null): two or more startable Track S slices: also print `recommend.build` in its own code block (parallel build, `references/build.md` of dev-loop).

Per slice: tier, items, track, why first.

## Slice session

A prompt with a `Build run:` line: the issue, worktree and claim exist; skip the claim (step 2) and the issue of step 3 (dev-loop `references/build.md`, section Child).

1. `garden-plan slice <id>`: the brief (items with full text, files, track).
2. Claim: `garden-plan slice <id> --status "in progress"`.
3. dev-loop Stage 1 with the slice as brief; the branch comes from `origin/main` with `--no-track`. Track S: no grilling. Track M: grilling from the slice, then Stage 2. Open the GitHub issue when the project uses issues.
4. `encode` items: Check ladder, Proof.
5. PR body: one `Garden-Item: <id>` line per delivered item. `encode`: `Garden-Item: <id> Check: <check> Proof: red at <sha>` (rung 4: `Proof: seen at <sha>`).
6. After the PR opens: `garden-plan slice <id> --status "in progress <PR URL>"`.
7. Abandoned slice: `garden-plan slice <id> --status todo`.

The session writes only its own status. Merge bookkeeping is the next `garden-plan sync`.

## Check ladder

For `encode`, take the strongest rung the project can run:

1. structure or type (make the mistake impossible to write);
2. lint rule;
3. guard test over the repo;
4. `CODING_STANDARDS.md` line, only when the rule needs judgment.

The rungs come from `stacks:` and the lint configuration. No `stacks:` line: the rungs come from the lint configuration files only. Rungs 3 and 4 are always available.

## Proof

An `encode` check of rungs 1 to 3 must fail on a real past mistake before its commit:

1. `git worktree add --detach <scratch> <sha>`, at a commit that has the mistake (`HEAD` when it is still there).
2. Put the new check in the scratch worktree, run it: it must fail. Keep the first failing line.
3. `git worktree remove <scratch>`.

One commit holds the check and the removal of each current instance of the mistake, so the commit is green: `main` gets no red commit. Its body has the line `Proof: red at <sha>: <first failing line>`, `<sha>` the commit of the scratch run.

No red run: no `Garden-Item` line for that item, `sync` returns it as `keep`.

Rung 4 runs nothing. Its proof is each quoted past instance, body line `Proof: seen at <sha>: <file>:<line>`.

## Log

`$NOTES/Gardener Log.md`. Header unchanged:

| Date | Item | Verdict | Check | Proof |
| --- | --- | --- | --- | --- |

`Date` is `YYYY-MM-DD`. Rows, all written by `garden-plan`:

- `run`: at `write`, row format of the contract.
- `drop`: at `write`, the item leaves `## Gardener`.
- `encode`, `fix`: at `sync`, when the slice PR merges. `Check`: the test name, the lint rule or the standards line (`fix`: empty). `Proof`: `red at <sha>` (rung 4: `seen at <sha>`; `fix`: the PR URL).
- `keep`: no row at `write`. A `keep` item (P0 to P2) delivered by a slice gets a row at `sync`: `Check` empty, `Proof` the PR URL.
- A cell: whitespace run is one space, `|` is `\|`.
- A delivered Deferred item: no row, `sync` adds `  - Ruling <date>: close fixed by <PR URL>`.
