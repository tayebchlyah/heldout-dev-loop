"""The state of the held-out suite for the git content rule: does a plain `git diff` of a repo show nothing of it?"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from seal import ACCEPTANCE_DIR, run_git

SETTINGS = r"^core\.(autocrlf|eol|filemode|ignorecase|precomposeunicode|symlinks|attributesfile|excludesfile)$"
SUITE = f":(top,icase){ACCEPTANCE_DIR}"


def own_git_dir(repo: Path, own: Path) -> dict[str, str] | None:
    # #472: git starts the programs that the config of a repo names. This folder has the index and HEAD of the repo, not its config.
    asked = run_git(repo, "rev-parse", "--path-format=absolute", "--git-path", "index", "--git-path", "objects",
                    "--git-path", "info/attributes", "--git-path", "info/exclude", "HEAD")
    answers = asked.stdout.splitlines()
    if asked.returncode or len(answers) != 5:
        return None
    index, objects, attributes, exclude, head = answers
    (own / "refs").mkdir()
    (own / "info").mkdir()
    (own / "HEAD").write_text(f"{head}\n")
    object_format = "sha1" if len(head) == 40 else "sha256"
    (own / "config").write_text(f"[core]\nrepositoryformatversion = 1\n[extensions]\nobjectformat = {object_format}\n")
    for source, name in ((index, "index"), (attributes, "info/attributes"), (exclude, "info/exclude")):
        if os.path.isfile(source):
            shutil.copyfile(source, own / name)
    return {**os.environ, "GIT_DIR": str(own), "GIT_WORK_TREE": str(repo), "GIT_OBJECT_DIRECTORY": objects}


def suite_unchanged(top: str) -> bool:
    repo = Path(top)
    if os.path.realpath(repo / ACCEPTANCE_DIR) != os.path.join(os.path.realpath(repo), ACCEPTANCE_DIR):
        return False
    if run_git(repo, "for-each-ref", "--count=1", "refs/replace").stdout:
        return False
    with tempfile.TemporaryDirectory() as folder:
        env = own_git_dir(repo, Path(folder))
        if env is None:
            return False
        settings = run_git(repo, "config", "-z", "--get-regexp", SETTINGS).stdout.split("\0")
        options = [word for setting in settings if setting for word in ("-c", setting.replace("\n", "=", 1))]
        status = run_git(repo, *options, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=all", "--", SUITE, env=env)
        listed = run_git(repo, "ls-files", "-s", "-z", "--", SUITE, env=env)
        if status.returncode or listed.returncode or status.stdout:
            return False
        entries = [entry.split("\t", 1) for entry in listed.stdout.split("\0") if entry]
        if any(meta.startswith("160000 ") for meta, _ in entries):
            return False
        named = run_git(repo, *options, "check-attr", "-z", "--stdin", "filter", env=env, stdin="".join(f"{path}\0" for _, path in entries))
        if not named.returncode and set(named.stdout.split("\0")[2::3]) <= {"unspecified", "unset"}:
            return True
        drivers = ("config", "-z", "--get-regexp", r"^filter\.")
        return run_git(repo, *drivers).stdout == run_git(repo, *drivers, env=env).stdout
