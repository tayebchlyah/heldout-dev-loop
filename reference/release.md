# Release

A cycle: release candidates `vX.Y.Z-rc.N` (N from 1), then the final `vX.Y.Z`. A release candidate is optional: a final release may come with no rc. Each runs through `/release` (Codex `$release`; `skills/release/SKILL.md`). The release commit holds this repo's kit upgraded to its own tag, so the next feature runs on it.

## Version choice

At rc.1 of a cycle, the agent proposes major, minor or patch from the changes after the last final release: a change that makes an existing install fail without a user step is major. The user approves it in the rc PR. A later breaking feature can raise it in the cycle (`2.2.0-rc.3` to `3.0.0-rc.1`).

## When to cut a release candidate

After a merge, the Stage 7 report has one line `rc: now|later: <reason>`. The agent compares the kit-source commits after the last tag (rc or final) with the planned work: open GitHub issues, specs in `$NOTES/Features/*/Spec.md` with no `shipped:`, framing notes with no spec, open `## Deferred` items. `now`: a planned item needs the change in the kit before it starts; the reason names it. `later`: no planned item needs it now. Judgment, no script. The user decides to cut. A `devloop build` child loads the kit installed on `main`: a planned `devloop build` that needs kit source after the last tag gives `rc: now`.

## One audit, one fix wave

Each release tag (each rc and the final) gets one audit and at most one fix wave.

- Severity bar: `release-record` writes a confirmed finding of `low` or `informational` severity to `## Gardener`. Any other severity, or none, goes to `## Deferred` and blocks the release.
- Rulings: the user rules each open item with a sub-bullet `- Ruling <date>: fix #<n> <reason>`, `accept <reason>`, `close <reason>` or `waive <tag> <reason>` (closed only for a check of that exact tag). An `accept` or `close` whose reason is rc-scoped (`rc.N only`, `for rc.N`, `before the final`, `not for the final`) is no ruling. It is open until both its last ruling in file order and its newest ruling by date say `accept` or `close`; any later or newer ruling with another word (for example `fix #<n>`) opens it again. A fixed item gets `close fixed by #<n>` after its fix merges.
- Fix wave: after the fix slices merge, `release-record --fix-wave --issue <n> ...` records the wave at `HEAD`. It refuses a code commit that names none of the issues. `release-check` then measures staleness from the wave commit, so the fix code needs no second audit for this release.
- End: the next release tag ends the wave only when code changed after it, or the target does not descend from it. So the final promotion of an rc, with only a release commit on top, keeps the wave the rc shipped; a code commit after a released tag ends the wave and needs a new audit. The next audit covers the fix code: `release-plan --mode phases` keeps the record sha as its base. A unit audit has `base` null and scope `whole`: its `baseline`, the stored `report/baseline.json` of the last recorded unit audit, ties it to that audit. Units whose files changed since then, fix code included, are read again (every unit after a threat model change); the others keep their findings, IDs and verdicts. No recorded unit audit: `baseline` null, a full audit. `release-check` measures staleness from the record or wave commit in both modes.
- Guard threat model, given to the audit: the git and gh guards stop agent mistakes. They are not a wall against an agent that works against its instructions. A command spelling that passes a guard and still needs a user confirmation, or reaches no release asset, is hardening (`low`).

## Changelog

`dev-loop.json` `release_notes` is `written`: `CHANGELOG.md` holds prose, one section per final release, written by `/release-notes` (Codex `$release-notes`) inside `/release`. During a cycle it also has one section `## [X.Y.Z-rc.N]` for the newest rc, with everything after the last final release; it replaces the section of the previous rc. The final release replaces it with `## [X.Y.Z]`. `release.yml` takes the GitHub Release body from that section (`devloop.py release-notes`). `cliff.toml` stays for `scripts/repo_rules.py subjects`.

First written release: in its release PR, run `/release-notes --all` by hand from the kit source (`skills/release-notes/SKILL.md`), then the GitHub Release bodies of the published tags after one confirmation. Run that release from the kit source of `skills/release/SKILL.md` too: the pinned kit gets the two skills only from that release.

## Release commands

`/release` runs the `dev-loop.json` commands of this repo with `RELEASE_VERSION` and `RELEASE_TAG` set:

1. `commands.release_prepare` (`node bin/install.mjs upgrade`): in the release branch, before the release commit. The dogfood upgrade goes into the release PR, so the tagged commit holds its own installed kit. No upgrade PR.
2. `commands.release_check` (`scripts/release-check.sh`): after the release commit. Runs `scripts/canary.sh`; for a final version also `scripts/repo_rules.py promoted --tag "$RELEASE_TAG" --sha HEAD` (`promoted --sha`): the commit ships the kit source of its last rc (`package.json` counts beyond its `version` key). With no `vX.Y.Z-rc.N` tag of the version, `promoted` skips: exit 0, `skipped` `no-release-candidate`. Its lines go into the release PR body.
3. `commands.release_verify` (`scripts/release-verify.sh`): after the GitHub Release. A temporary clone of `main` runs `npx github:tayebchlyah/heldout-dev-loop#$RELEASE_TAG upgrade` and must show no diff. The repository is public: the upgrade needs no SSH key.

## Audit sandbox

The unit audit, the default of `/release-audit`, needs no image and runs no target code, but one case: in the kit source repo `release-plan --mode unit` and `release-record` run the release tag's installer (`lib/kit.mjs`) in `node` on the host. Only `/release-audit --mode phases` uses it: that audit runs target code only in the image `dev-loop-audit:1` (`dev-loop.json` `security_audit.images.audit`). It holds `python3` 3.14, `git`, `bash`, `jq` and the `node` 24 binary: enough for the Python suites, the hooks and the `node --test` files that need no browser. It has no `npm`, no `npx` and no Chromium. Run the audit from the main checkout: in a linked worktree, `.git` points to a host path the sandbox does not mount. Build it once per machine, before an audit: `docker build -t dev-loop-audit:1 scripts/audit-image`. A Dockerfile change takes a new tag, `dev-loop-audit:<n+1>`, in the build line above, in `dev-loop.json` and in `RepoAuditImageTests`.

## First unit audit

The installed kit of the previous tag has no unit mode. So the first unit audit, and the `/release --rc` after it, run from the kit source, as the first written release did. First install the pinned `security-audit` skill with the line that `python3 skill/scripts/check_setup.py --harness <claude|codex> --repo .` prints (no such line: it is installed); with an older one, `release-plan` gives `old-skill`. Then follow the steps of `skills/release-audit/SKILL.md` and `skills/release/SKILL.md` by hand, with `python3 skill/scripts/devloop.py <command>` for each CLI call. After that release the installed kit has them, and `/release-audit` and `/release` run as below.

## Release candidate

1. `/release --rc` (Codex `$release --rc`) in the main session, on `main` of the main checkout.
2. It runs `release-check`, and the `/release-audit` steps when no current audit record covers `HEAD`. A confirmed finding gets a fix slice, then `/release --rc` again.
3. It opens the release PR: `package.json` and `package-lock.json` at `X.Y.Z-rc.N`, the rc section, the dogfood upgrade. CI may skip it (job `changes`).
4. The user approves the version and the notes; `/release` rebase merges the PR.
5. The user confirms the tag; `/release` runs `git tag -a vX.Y.Z-rc.N` and `git push origin vX.Y.Z-rc.N`. The git guard runs `release-check --no-build` on the tag push. With `--no-build`, the kit copies, MANIFEST and merged config files of a dogfood release commit fail closed, so every dogfood tag push gets `stale-audit`. Under Claude Code the guard asks; under Codex it denies (`ask()` in `codex/hooks/git-guard.sh`) and the user runs the push by hand. The prompt shows reason names only, no commit. Rule: expect `stale-audit` alone, and confirm only if the tag commit (`git rev-parse vX.Y.Z-rc.N^{commit}`) equals the `target` that step 7 of `skills/release/SKILL.md` reported with `ok` true. Refuse on any other reason (`open-security`, `unparsed-security`, `no-audit`, `record-mismatch`) or on `release-check failed`. The workflow makes a GitHub pre-release.
6. `/release` checks the release body and runs `commands.release_verify`. The next feature starts in a new session.

## Final release

1. `/release` (Codex `$release`) in the main session, on `main` of the main checkout.
2. Steps as for a release candidate, version `X.Y.Z`. `commands.release_check` also runs `promoted --sha`, which skips when the version has no rc: a failure means a kit source change after the last rc (`package.json` counts beyond its `version` key); cut a new rc.
3. The tag push: `stale-audit` comes as for a release candidate, with the same rule (step 5 above). One tag per push, GitHub sends no push event for more than three tags. The workflow checks the version, runs `promoted` again, writes the notes from the `## [X.Y.Z]` section and makes the GitHub Release.
