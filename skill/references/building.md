# Building rules

Read before writing code. Four parts: principles, code volume, scope for your harness, test rules in [tests.md](tests.md). Two sections are for the controller only: Plan close (end of Stage 5), Merge danger (Stage 7 merge rule).

## Principles

Source: pstack 0.15.51 principle skills (https://github.com/cursor/plugins/tree/main/pstack, commit `aa9d1df`), `pstack/skills/principle-<name>/SKILL.md`, one line each, the "apply when" from its `description`. Each rule applies when its trigger holds.

1. **Prove it works.** Apply before you call a task done. Check the real thing (run it, read the actual value, read the diff), not a proxy, a self-report or "it compiles". Script the check when you can.
2. **Fix root causes.** Apply when debugging. Trace the symptom to the first place the system went wrong and fix it there. A guard is a fix only when the state it handles is legitimate.
3. **Attack the premise.** Apply when two or more fixes that share one premise failed the same gate. Write the premise down and test it before a third fix.
4. **Make operations idempotent.** Apply to a command, lifecycle step or loop that can crash, restart or retry. A rerun after a partial run reaches the same end state.
5. **Migrate callers, then delete the legacy API.** Apply when a new internal API replaces an old one. Move every caller and delete the old API in the same change, no compatibility shim.
6. **Boundary discipline.** Apply when you wire validation, error handling or a framework adapter. Validate at the boundary (CLI, config, network, external API), trust internal types, keep business logic in pure functions.
7. **Separate before serializing shared state.** Apply when concurrent actors can write the same file, branch, key or state object. Give each actor its own target first. Use a lock only when one shared writer is a real invariant.
8. **Explain the number.** Apply before you measure, and before you trust, report or act on a number you measured. Before the run, write down the result that would change a decision and the noise floor. Name what limits it and rule out that it measured something else. For a performance number, run [benchmark.md](benchmark.md).

## Read a diff

From the repo top: `git diff <range> -- . ':!tests/acceptance'`, the same pathspec for `git show` and `git log -p`; or names only: `--stat`, `--name-only`. A wall blocks a git command that prints `tests/acceptance`.

## Temp files

A temp file goes under `$TMPDIR` with a unique name (`mktemp`), never at a fixed path.

## Plan close

SKILL.md Stage 5, Tracks M and L, controller: after the last task, before Stage 6.

1. Closing sections. The brief of the last task can stop at the first plan-level heading after that task, so no task ran what follows. Read `Plan.md` from that heading to its end, run each check it names, compare the output with its `Expected:` line. Notes on writing or handing off the plan (self-review, execution handoff) are not checks. A failure is a fix round, as a failing step: Track M inline, Track L a fresh `implementer`. Then run the check again.
2. Deferred minors. Git does not keep the ledger. Add each line of `progress.md` that holds `minor (deferred` to `## Gardener` of the project note, one item per line: `- <YYYY-MM-DD>, <slug> build (Task <N>): <text>`. A security item goes to `## Deferred`, in the needs-validation form of SKILL.md Stage 6, Security verifier. Skip a line the note already holds.
3. Mark. After steps 1 and 2, and after each `Ruling:` line is logged with `decide`, append the line `Plan close: done` to `progress.md`.

## Merge danger

SKILL.md Stage 7. Merge danger: a one-way door, or a `human-path` reason. Before the PR waits for the user, find the one fact the change is safe because of. Prove it as far down this ladder as is cheap: 1 You said so (worthless alone). 2 You pointed at the line (`file:line`). 3 You showed the bad case cannot happen. 4 You ran it: a script or test that calls the real code and fails loud if the fact is false. 5 You reproduced it in the running app. Once the danger is known (a one-way door at PR time, `human-path` after `merge-check`), add the fact, the step reached, the proof, or `unproven` to the PR body with `gh pr edit`.

Source: pstack 0.15.36 `pstack/skills/blast-radius/SKILL.md`, commit `c742dd6`, MIT: [pstack license](#pstack-license).

## pstack license

MIT License

Copyright (c) 2026 Lauren Tan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Code volume

Source: Ponytail v5.4.0 `AGENTS.md` (https://github.com/DietrichGebert/ponytail, commit `4b36f09`), copied verbatim, first-person ponytail-repo line dropped, bug-fix line scoped to named folders.

### Before you write

Read the task and the code it touches. List every place your change must reach: callers, tests, fixtures, config, exports. Check what your change could break for users: data it would destroy or expose, callers that stop working. That is scope. Extra features are not.

### The smallest complete change

Take the first option that fully works:

1. Does it need to exist? Skip features, options and flexibility nobody asked for, and name them in one line. A vague request ("build me X") gets the smallest version that does the core job.
2. Already in this codebase (a helper, component, service, pattern)? Use it the way the surrounding code does.
3. Standard library or a platform feature? Use it, unless the project has its own. A house component beats a native widget.
4. An installed dependency? Use it. Never add a dependency for a few lines.
5. Can it be one line a reader gets at a glance? One line.
6. Otherwise: the minimum code that works.

- File size: a file above 40,000 bytes never grows, and a new file stays at or under 40,000 bytes. `gate --summary` reports a break in its `size` key: split the file at its `seam`, or by responsibility.
- Be lazy about the solution, never about the change itself: finish every part the task needs, including the callers, tests and fixtures your change breaks.
- No abstraction, wrapper, type conversion, option, config, boilerplate or "for later" code nobody asked for. Keep values in the form the platform already gives you. Deletion beats addition. Keep the structure the codebase already has: its layers, interfaces and conventions.
- The shortest working diff wins, once you know everything it must touch. A one-liner that needs decoding is not short.
- Comments: only the kinds that the project `CODING_STANDARDS.md` allows, else the kinds in [coding-standards.md](coding-standards.md). A `CODING_STANDARDS.md` with no `## Comments` section counts as absent.
- Bug fix: before you edit, grep every caller of the function you touch in the source folders you name (and your unit test folders), never the repo root or `tests/` without excluding `tests/acceptance`; then fix the root cause once in the shared code.
- Code you move or merge keeps its error handling and validation.
- Between options of equal size, take the one that is correct on edge cases.
- Lazy code without its check is unfinished: new non-trivial logic (a branch, a loop, a parser, money or security, or a whole new script or app) leaves one small test or an assert-based self-check. Trivial changes need none.
- A shortcut with a known limit gets a code comment in this form: `shortcut: <the limit>, <when to upgrade>`.

Never cut: validation at trust boundaries, error handling that prevents data loss, security, accessibility, the calibration real hardware needs, anything the user asked for.

## Ponytail license

MIT License

Copyright (c) 2026 DietrichGebert

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Scope, Claude Code

Vendor text, verbatim. Read the block for your model.

Source: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-fable-5-1, section "Keep changes and tests to what the task asks for" (punctuation adapted: two em-dashes replaced by commas).

```text
If, while working or testing, you find a pre-existing bug, a performance concern, or behavior the task doesn't mention, don't fix, optimize or extend it in this change unless the requested behavior cannot work without it; report it as a follow-up in your summary. Where the task is ambiguous, implement the reading its wording and the surrounding code most directly support, state that assumption in your summary, and don't build for the other readings as well. Verify your work however you like; scratch scripts and quick checks need not be kept. Commit tests only where the task asks for them or this repository already keeps tests for this kind of change, sized like the neighboring test files, roughly one focused test per stated behavior, and don't turn scratch checks into additional permanent test files. This is about extras only: implement every behavior the task asks for, completely.
```

Source: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-5, section "Steer initiative and scope", second paragraph of the prompt.

```text
When the work the user asked for is done and checked, stop and report. Don't add features, tests, files, docs or refactors that weren't asked for. If you think one would help, mention it at the end instead of doing it.
```

## Scope, Codex

Source: https://developers.openai.com/api/docs/guides/latest-model

- Do not write tests for reversible, low-impact changes that mirror the implementation.
- The user's instructions take precedence over guidelines provided in a skill.
- ask for approval only after preparing a concrete, reviewable result.
