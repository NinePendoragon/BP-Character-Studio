"""The release check must distinguish two push runs on the same commit."""
import unittest
from unittest.mock import patch

from tools import check_release_ci as ci


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        self.tag = "v1.2.3-beta.1"
        self.main = dict(id=1, head_sha="abc", head_branch="main", event="push", run_number=1,
                         status="completed", conclusion="success", html_url="main-url")
        self.release = dict(self.main, id=2, head_branch=self.tag, run_number=2, html_url="tag-url")
        self.jobs = [dict(name=name, conclusion="success")
                     for name in ("check-update", "python (tests)", "python (vrc/tests)")]

    def verify(self, *runs, tag_jobs=None):
        def response(path):
            if path == "commits/refs/tags/" + self.tag:
                return {"sha": "abc"}
            if path.startswith("actions/workflows/windows-update.yml/runs?"):
                return {"workflow_runs": runs}
            job_sets = {"1": self.jobs, "2": self.jobs if tag_jobs is None else tag_jobs}
            return {"jobs": job_sets[path.split("/")[2]]}

        with patch.object(ci, "api", response), patch("builtins.print"):
            ci.check("abc", self.tag)

    def test_both_pushes_succeed(self):
        self.verify(self.release, self.main)

    def test_no_fallback_to_another_run(self):
        for change in (dict(conclusion="failure"), dict(status="in_progress", conclusion=None),
                       dict(head_sha="other"), dict(event="pull_request"), dict(head_branch="main")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, self.tag):
                self.verify(self.main, dict(self.release, **change))
        with self.assertRaisesRegex(ValueError, self.tag):
            self.verify(self.main, dict(self.release, run_number=3, conclusion="failure"), self.release)
        with self.assertRaisesRegex(ValueError, "main"):
            self.verify(self.release)

    def test_missing_or_skipped_job_blocks_even_a_green_run(self):
        for jobs in (self.jobs[1:], [dict(self.jobs[0], conclusion="skipped"), *self.jobs[1:]]):
            with self.assertRaisesRegex(ValueError, "check-update"):
                self.verify(self.main, self.release, tag_jobs=jobs)

    def test_remote_tag_must_resolve_to_checkout(self):
        with patch.object(ci, "api", return_value={"sha": "other"}), self.assertRaises(ValueError):
            ci.check("abc", self.tag)
