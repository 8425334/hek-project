from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from tests.support import commit_all, git_repo, isolated_env

from hek_core.engine import gitops


class GitOpsTests(unittest.TestCase):
    def test_status_diff_commit_one_repo(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            api = git_repo(base / "backend-api")
            web = git_repo(base / "web")
            (api / "README.md").write_text("api v1\n", encoding="utf-8")
            (web / "README.md").write_text("web v1\n", encoding="utf-8")
            commit_all(api, "init api")
            commit_all(web, "init web")
            (api / "README.md").write_text("api v2\n", encoding="utf-8")
            (api / "extra.txt").write_text("extra\n", encoding="utf-8")
            (web / "README.md").write_text("web v2\n", encoding="utf-8")
            status = gitops.git_status(api)
            self.assertEqual(status["status"], "ok")
            self.assertEqual(status["pending_count"], 2)
            self.assertEqual(sorted(status["files"][i]["path"] for i in range(2)), ["README.md", "extra.txt"])
            self.assertTrue(status["author_configured"])
            diff = gitops.git_diff(api, files=["README.md"])
            self.assertEqual(diff["status"], "ok")
            self.assertIn("-api v1", diff["diff"])
            self.assertIn("+api v2", diff["diff"])
            commit = gitops.git_commit(api, files=["README.md"], message="docs: update readme")
            self.assertEqual(commit["status"], "ok", commit)
            self.assertEqual(len(commit["commit"]), 40)
            self.assertFalse(commit["pushed"])
            self.assertTrue(commit["hooks_ran"])
            self.assertEqual(gitops.git_status(api)["pending_count"], 1)
            # Other repository untouched.
            self.assertEqual(gitops.git_status(web)["pending_count"], 1)
            self.assertEqual(gitops.git_status(web)["branch"], "master" if (web / ".git/refs/heads/master").exists() or os.name != "nt" else gitops.git_status(web)["branch"])

    def test_commit_many_isolates_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            good = git_repo(base / "good")
            bad = git_repo(base / "bad")
            for repo in (good, bad):
                (repo / "file.txt").write_text("v1\n", encoding="utf-8")
                commit_all(repo, "init")
                (repo / "file.txt").write_text("v2\n", encoding="utf-8")
            # Install a failing pre-commit hook in bad repo.
            hooks = bad / ".git" / "hooks"
            hooks.mkdir(parents=True, exist_ok=True)
            hook = hooks / "pre-commit"
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            if os.name == "nt":
                hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            hook.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
            results = gitops.commit_many(
                [
                    {"repo": good, "files": ["file.txt"], "message": "good commit"},
                    {"repo": bad, "files": ["file.txt"], "message": "bad commit"},
                ]
            )
            self.assertEqual(results["status"], "partially-applied")
            self.assertEqual(results["exit_code"], 2)
            by_repo = {item["repo"]: item for item in results["results"]}
            self.assertEqual(by_repo[str(good)]["status"], "ok")
            self.assertEqual(by_repo[str(bad)]["status"], "error")
            self.assertEqual(gitops.git_status(good)["pending_count"], 0)
            self.assertEqual(gitops.git_status(bad)["pending_count"], 1)

    def test_commit_validation_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            repo = git_repo(base / "repo")
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            commit_all(repo, "init")
            (repo / "a.txt").write_text("b\n", encoding="utf-8")
            missing_message = gitops.git_commit(repo, files=["a.txt"], message="   ")
            self.assertEqual(missing_message["status"], "error")
            empty_files = gitops.git_commit(repo, files=[], message="msg")
            self.assertEqual(empty_files["status"], "error")
            traversal = gitops.git_commit(repo, files=["../outside.txt"], message="msg")
            self.assertEqual(traversal["status"], "error")
            git_internal = gitops.git_commit(repo, files=[".git/config"], message="msg")
            self.assertEqual(git_internal["status"], "error")
            flag = gitops.git_commit(repo, files=["--no-verify"], message="msg")
            self.assertEqual(flag["status"], "error")
            absent = gitops.git_commit(repo, files=["missing.txt"], message="msg")
            self.assertEqual(absent["status"], "error")
            not_repo = gitops.git_status(base / "not-a-repo")
            self.assertEqual(not_repo["status"], "error")
            self.assertEqual(not_repo["error_code"], "project.not-git-repo")
            # No push command is ever attempted in the implementation.
            import inspect

            source = inspect.getsource(gitops)
            self.assertNotIn('"push"', source)
            self.assertNotIn('"--no-verify"', source)


if __name__ == "__main__":
    unittest.main()
