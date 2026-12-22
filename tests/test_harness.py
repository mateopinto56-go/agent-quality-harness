import hashlib, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin" / "agent-harness"

def sh(*a, cwd=None):
    return subprocess.run(list(map(str, a)), cwd=cwd, capture_output=True, text=True)

class Harness(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.git("init", "-q", "-b", "main")
        (self.repo / "src").mkdir(); (self.repo / "src" / "a.py").write_text("x = 1\n")
        self.git("add", "-A"); self.git("commit", "-qm", "base")
        self.contract = self.repo / "contract.json"
        self.contract.write_text(json.dumps({"task": "t1", "lane": "code", "executor": "worker-a",
                                             "allowed": ["src/*", "contract.json"], "criteria": ["true"]}))
        (self.repo / "src" / "a.py").write_text("x = 2\n")
        self.git("commit", "-qam", "change")

    def git(self, *a):
        return sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a, cwd=self.repo)

    def h(self, *a):
        return sh(sys.executable, BIN, *a, self.contract, "--repo", self.repo, "--base", "HEAD~1")

    def cli(self, cmd, *extra):
        return sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, "--base", "HEAD~1", *extra)

    def test_validate_rejects_incomplete(self):
        bad = self.repo / "bad.json"; bad.write_text("{}")
        self.assertEqual(sh(sys.executable, BIN, "validate", bad).returncode, 1)

    def test_scope_detects_outside_file(self):
        (self.repo / "other.txt").write_text("x")
        r = self.cli("scope")
        self.assertEqual(r.returncode, 1); self.assertIn("other.txt", r.stdout)

    def test_scope_accepts_non_ascii_filename_inside_allowed_glob(self):
        (self.repo / "src" / "caf\u00e9.py").write_text("x")
        r = self.cli("scope")
        self.assertEqual(r.returncode, 0, r.stdout); self.assertEqual(r.stdout.strip(), "in scope")

    def test_receipt_survives_non_utf8_criterion_output_and_diff(self):
        c = json.loads(self.contract.read_text()); c["criteria"] = ["printf '\\351'"]; self.contract.write_text(json.dumps(c))
        (self.repo / "src" / "a.py").write_bytes(b"x = 'caf\xe9'\n")
        r = self.cli("receipt")
        self.assertEqual(r.returncode, 0, r.stdout); self.assertNotIn("codec", r.stdout)
        rec = json.loads((self.repo / ".harness" / "t1.receipts.json").read_text())
        self.assertEqual(rec[0]["output_sha256"], hashlib.sha256(b"\xe9").hexdigest())

    def test_scope_flags_file_renamed_out_of_scope_into_allowed_dir(self):
        (self.repo / "other.txt").write_text("keep me\n"); self.git("add", "other.txt"); self.git("commit", "-qm", "add other")
        self.git("mv", "other.txt", "src/other.txt"); self.git("commit", "-qm", "move other into src")
        r = self.cli("scope")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("other.txt", r.stdout.splitlines())

    def test_scope_detects_staged_file(self):
        (self.repo / "staged.txt").write_text("x"); self.git("add", "staged.txt")
        r = self.cli("scope")
        self.assertEqual(r.returncode, 1); self.assertIn("staged.txt", r.stdout)

    def test_scope_detects_untracked_file_in_gate(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        (self.repo / "sneaky.txt").write_text("x")
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1); self.assertIn("out of scope: sneaky.txt", r.stdout)

    def test_uncommitted_change_invalidates_receipt_and_review(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(self.cli("gate").returncode, 0)
        (self.repo / "src" / "a.py").write_text("x = 99\n")  # edited, not committed
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1); self.assertIn("stale receipt", r.stdout)

    def test_edit_to_untracked_file_with_unusual_name_invalidates_approval(self):
        # git quotes the first four in its line output; the rest break on strip(), splitlines() or newline translation
        for name in ('a"b.py', "a\\b.py", "a\tb.py", "a\nb.py", "a\rb.py", " lead.py", "trail.py ", "a\u2028b.py"):
            with self.subTest(name=name):
                self.setUp()
                c = json.loads(self.contract.read_text()); c["allowed"] = ["*"]; self.contract.write_text(json.dumps(c))
                f = self.repo / name; f.write_text("x = 1\n")
                self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
                self.assertEqual(self.cli("gate").returncode, 0)
                f.write_text("x = 99\n")
                r = self.cli("gate")
                self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("stale receipt", r.stdout)

    def test_scope_matches_unusual_names_and_reports_each_on_one_line(self):
        (self.repo / "src" / 'a"b.py').write_text("x")
        r = self.cli("scope")
        self.assertEqual(r.returncode, 0, r.stdout)
        (self.repo / "a\nb.py").write_text("x")
        r = self.cli("scope")
        self.assertEqual(r.returncode, 1); self.assertEqual(r.stdout.splitlines(), ['"a\\nb.py"'])

    def test_gate_needs_receipt_and_review(self):
        self.assertEqual(self.cli("gate").returncode, 1)
        self.assertEqual(self.cli("receipt").returncode, 0)
        self.assertEqual(self.cli("gate").returncode, 1)  # still no reviewer
        self.assertEqual(self.cli("review", "--reviewer", "rev-b", "--verdict", "approve").returncode, 0)
        self.assertEqual(self.cli("gate").returncode, 0)

    def test_executor_cannot_review_itself(self):
        self.assertEqual(self.cli("review", "--reviewer", "worker-a", "--verdict", "approve").returncode, 2)

    def test_new_commit_invalidates_receipts_and_reviews(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        (self.repo / "src" / "a.py").write_text("x = 3\n"); self.git("commit", "-qam", "more")
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1); self.assertIn("stale receipt", r.stdout)

    def test_reject_blocks(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "reject")
        self.assertIn("rejected", self.cli("gate").stdout)

    def test_failed_criterion_blocks(self):
        c = json.loads(self.contract.read_text()); c["criteria"] = ["false"]; self.contract.write_text(json.dumps(c))
        self.assertEqual(self.cli("receipt").returncode, 1)
        self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertIn("criterion failed", self.cli("gate").stdout)

    def test_receipt_state_reflects_post_criteria_worktree(self):
        # A criterion that modifies an allowed file must not make the receipt stale.
        c = json.loads(self.contract.read_text()); c["criteria"] = ['echo "x" >> src/a.py']
        self.contract.write_text(json.dumps(c))
        self.assertEqual(self.cli("receipt").returncode, 0)
        self.assertEqual(self.cli("review", "--reviewer", "rev-b", "--verdict", "approve").returncode, 0)
        self.assertEqual(self.cli("gate").returncode, 0)

    def test_later_criterion_that_edits_code_invalidates_earlier_receipt(self):
        c = json.loads(self.contract.read_text()); c["criteria"] = ["true", 'echo "x" >> src/a.py']
        self.contract.write_text(json.dumps(c))
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertIn("stale receipt", self.cli("gate").stdout)

    def test_plain_file_named_harness_is_a_clean_error_not_traceback(self):
        # A regular file named `.harness` collides with the state directory; the
        # harness must fail cleanly (exit 2) instead of crashing with a traceback.
        (self.repo / ".harness").write_text("not a directory")
        for cmd in ("receipt", "gate"):
            r = self.cli(cmd)
            self.assertEqual(r.returncode, 2, f"{cmd} should exit 2, got {r.returncode}")
            self.assertNotIn("Traceback", r.stderr, f"{cmd} printed a traceback")

    def test_validate_rejects_non_object_contract(self):
        bad = self.repo / "null.json"; bad.write_text("null")
        r = sh(sys.executable, BIN, "validate", bad)
        self.assertEqual(r.returncode, 1, f"expected exit 1, got {r.returncode}; stderr:\n{r.stderr}")
        self.assertNotIn("Traceback", r.stderr, "validate must reject, not traceback, on a non-object contract")

    def test_gate_rejects_non_object_contract(self):
        bad = self.repo / "list.json"; bad.write_text("[1, 2, 3]")
        r = sh(sys.executable, BIN, "gate", bad, "--repo", self.repo, "--base", "HEAD~1")
        self.assertEqual(r.returncode, 1, f"expected exit 1, got {r.returncode}; stderr:\n{r.stderr}")
        self.assertNotIn("Traceback", r.stderr, "gate must reject, not traceback, on a non-object contract")

    def test_validate_rejects_wrong_types_and_empty_values(self):
        cases = {
            "types.json": {"task": 5, "lane": None, "executor": ["x"], "allowed": [5, None], "criteria": [1, {"a": 1}]},
            "empty.json": {"task": "", "lane": "", "executor": "", "allowed": [""], "criteria": [""]},
        }
        for name, contract in cases.items():
            bad = self.repo / name; bad.write_text(json.dumps(contract))
            r = sh(sys.executable, BIN, "validate", bad)
            self.assertEqual(r.returncode, 1, f"{name}: {r.stdout}{r.stderr}")
            self.assertNotIn("Traceback", r.stderr)
            for field in ("task", "lane", "executor", "allowed", "criteria"):
                self.assertIn(field, r.stdout, f"{name} should name {field}")
        five = self.repo / "five.json"; five.write_text("5")
        r = sh(sys.executable, BIN, "validate", five)
        self.assertEqual(r.returncode, 1); self.assertNotIn("Traceback", r.stderr)
        self.assertIn("must be a JSON object", r.stdout)
        example = Path(__file__).resolve().parent.parent / "examples" / "contract.example.json"
        self.assertEqual(sh(sys.executable, BIN, "validate", example).returncode, 0)

    def test_validate_rejects_task_names_unsafe_as_file_names(self):
        c = json.loads(self.contract.read_text())
        for task, code in (("../escaped", 1), ("feature/login", 1), (".hidden", 1), ("task-001", 0), ("t1", 0)):
            c["task"] = task; self.contract.write_text(json.dumps(c))
            r = sh(sys.executable, BIN, "validate", self.contract)
            self.assertEqual(r.returncode, code, f"{task}: {r.stdout}{r.stderr}")
            self.assertNotIn("Traceback", r.stderr)

    def test_review_requires_a_named_reviewer(self):
        for extra in ((), ("--reviewer", ""), ("--reviewer", "  ")):
            r = self.cli("review", "--verdict", "approve", *extra)
            self.assertEqual(r.returncode, 2, f"{extra}: {r.stdout}{r.stderr}")
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse((self.repo / ".harness" / "t1.verdicts.json").exists())
        self.assertEqual(self.cli("review", "--reviewer", "rev-b").returncode, 2)  # no --verdict

    def test_gate_ignores_stored_verdict_without_reviewer(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        vp = self.repo / ".harness" / "t1.verdicts.json"
        items = json.loads(vp.read_text()); items[0]["reviewer"] = None; vp.write_text(json.dumps(items))
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("has 0", r.stdout)

    def test_gate_rejects_malformed_lanes_file(self):
        bad = [{"code": {}}, {"code": {"receipts": False}}, {"code": {"reviewers": "1", "receipts": False}},
               {"code": {"reviewers": 0, "receipts": False}}, {}, [], {"code": 5}]
        lanes = Path(tempfile.mkdtemp()) / "lanes.json"  # outside the repo, so it is not an out-of-scope file
        for content in bad:
            lanes.write_text(json.dumps(content))
            r = self.cli("gate", "--lanes", lanes)
            self.assertEqual(r.returncode, 2, f"{content}: {r.stdout}{r.stderr}")
            self.assertNotIn("Traceback", r.stderr)
            self.assertTrue(r.stdout.startswith("error:"), r.stdout)
        example = Path(__file__).resolve().parent.parent / "examples" / "lanes.example.json"
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(self.cli("gate", "--lanes", example).returncode, 0)

    def test_missing_files_and_non_git_repo_are_clean_errors(self):
        plain = Path(tempfile.mkdtemp())  # a temporary directory, not inside any git repository
        runs = {
            "missing contract": sh(sys.executable, BIN, "validate", plain / "nope.json"),
            "missing lanes": self.cli("gate", "--lanes", plain / "nolanes.json"),
        }
        for cmd, extra in (("scope", ()), ("receipt", ()), ("gate", ()), ("review", ("--reviewer", "rev-b", "--verdict", "approve"))):
            runs[cmd] = sh(sys.executable, BIN, cmd, self.contract, "--repo", plain, "--base", "HEAD~1", *extra)
        for name, r in runs.items():
            self.assertEqual(r.returncode, 2, f"{name}: {r.stdout}{r.stderr}")
            self.assertNotIn("Traceback", r.stderr, name)
            self.assertTrue(r.stdout.startswith("error:"), f"{name}: {r.stdout}")
        self.assertFalse((plain / ".harness").exists())
    def test_subdirectory_repo_still_sees_the_whole_repository(self):
        (self.repo / "stray.txt").write_text("x")
        r = sh(sys.executable, BIN, "scope", self.contract, "--repo", self.repo / "src", "--base", "HEAD~1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr); self.assertIn("stray.txt", r.stdout)

    def test_executor_cannot_review_itself_under_another_spelling(self):
        r = self.cli("review", "--reviewer", "Worker-A ", "--verdict", "approve")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_one_reviewer_spelled_twice_counts_once(self):
        c = json.loads(self.contract.read_text()); c["lane"] = "infra"; self.contract.write_text(json.dumps(c))
        self.git("commit", "-qam", "infra lane")
        self.cli("receipt")
        for name in ("rev-b", "REV-B "):
            self.cli("review", "--reviewer", name, "--verdict", "approve")
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("has 1", r.stdout)

    def approve(self):
        c = json.loads(self.contract.read_text()); c["allowed"] = ["*"]; self.contract.write_text(json.dumps(c))
        self.git("add", "contract.json"); self.git("commit", "-qm", "contract")
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        r = self.cli("gate")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def assert_stale(self):
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr); self.assertIn("stale receipt", r.stdout)

    def new_repo(self, path):
        path.mkdir(); sh("git", "init", "-q", "-b", "main", cwd=path)
        (path / "a.py").write_text("1\n"); (path / ".gitignore").write_text("*.log\n")
        return path

    def add_submodule(self):
        origin = self.new_repo(Path(tempfile.mkdtemp()) / "origin")
        who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        sh("git", "add", "-A", cwd=origin); sh("git", *who, "commit", "-qm", "base", cwd=origin)
        r = self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", origin, "sub")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.git("commit", "-qm", "submodule")
        return self.repo / "sub"

    def test_gate_notices_edit_inside_untracked_nested_repo(self):
        nested = self.new_repo(self.repo / "nested")
        self.approve()
        (nested / "run.log").write_text("ignored there")
        self.assertEqual(self.cli("gate").returncode, 0)
        (nested / "a.py").write_text("2\n")
        self.assert_stale()

    def test_tracked_file_replaced_by_a_folder_in_a_nested_repo(self):
        nested = self.new_repo(self.repo / "nested"); sh("git", "add", "-A", cwd=nested)
        (nested / "a.py").unlink(); (nested / "a.py").mkdir(); (nested / "a.py" / "b.py").write_text("1\n")
        self.approve()
        (nested / "a.py" / "b.py").write_text("2\n")
        self.assert_stale()

    def test_files_in_a_nested_submodule_that_is_not_checked_out_stop_the_gate(self):
        nested = self.new_repo(self.repo / "nested")
        self.approve()
        sh("git", "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub", cwd=nested)
        (nested / "sub").mkdir(); (nested / "sub" / "left.py").write_text("1\n")
        r = self.cli("gate")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertIn("not checked out", r.stdout)

    def test_gate_notices_retargeted_untracked_symlink(self):
        one, two = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        for first, second in ((one, two), (one / "gone", two / "gone")):  # to a folder, then dangling
            link = self.repo / "link"; link.symlink_to(first)
            self.approve()
            link.unlink(); link.symlink_to(second)
            self.assert_stale()
            link.unlink()

    def test_gate_notices_further_edit_inside_dirty_submodule(self):
        module = self.add_submodule()
        (module / "a.py").write_text("2\n")
        self.approve()
        (module / "a.py").write_text("3\n")
        self.assert_stale()

    def test_gate_notices_edit_to_untracked_file_inside_submodule(self):
        module = self.add_submodule()
        self.git("config", "submodule.sub.ignore", "all")
        (module / "new.py").write_text("1\n")
        self.approve()
        (module / "new.py").write_text("2\n")
        self.assert_stale()

    def test_gate_notices_content_moved_between_name_and_file(self):
        (self.repo / "n").write_text("ab")
        self.approve()
        (self.repo / "n").unlink(); (self.repo / "na").write_text("b")
        self.assert_stale()

    def test_unreadable_untracked_file_fails_closed(self):
        f = self.repo / "locked"; f.write_text("x"); self.approve()
        f.chmod(0)
        if os.access(f, os.R_OK): self.skipTest("running as root")
        r = self.cli("gate")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertIn("cannot read", r.stdout)

    def test_untracked_folder_already_unreadable_fails_closed(self):
        d = self.repo / "locked"; d.mkdir(); (d / "q").write_text("1\n")
        d.chmod(0); self.addCleanup(d.chmod, 0o755)
        if os.access(d, os.R_OK): self.skipTest("running as root")
        for r in (self.cli("receipt"), self.cli("gate")):
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertIn("cannot list every file", r.stdout)

    def test_gate_notices_edit_left_only_in_the_index(self):
        a = self.repo / "src" / "a.py"
        self.approve()
        a.write_text("bad\n"); self.git("add", "src/a.py"); a.write_text("x = 2\n")
        self.assert_stale()

    def test_gate_notices_approved_edit_moved_to_the_index(self):
        a = self.repo / "src" / "a.py"; a.write_text("x = 3\n")
        self.approve()
        self.git("add", "src/a.py"); a.write_text("x = 2\n")
        self.assert_stale()

    def test_gate_notices_staged_commit_of_ignored_submodule(self):
        self.add_submodule(); self.git("config", "submodule.sub.ignore", "all")
        self.approve()
        r = self.git("update-index", "--cacheinfo", "160000," + "1" * 40 + ",sub")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_stale()

    def test_gate_notices_edit_hidden_by_textconv(self):
        a = self.repo / "src" / "a.py"
        self.git("config", "diff.hide.textconv", "true")  # prints nothing for any file
        (self.repo / ".git" / "info" / "attributes").write_text("*.py diff=hide\n")
        self.approve()
        a.write_text("bad\n")
        with self.subTest("working tree"): self.assert_stale()
        self.git("add", "src/a.py"); a.write_text("x = 2\n")
        with self.subTest("index"): self.assert_stale()

    def test_scope_sees_submodule_that_git_is_told_to_ignore(self):
        module = self.add_submodule(); self.git("config", "diff.ignoreSubmodules", "all")
        self.git("commit", "-q", "--allow-empty", "-m", "next")
        self.assertEqual(self.cli("scope").returncode, 0)
        def assert_reported():
            r = self.cli("scope")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr); self.assertIn("sub", r.stdout)
        (module / "a.py").write_text("2\n")
        with self.subTest("working tree"): assert_reported()
        sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "edit", cwd=module)
        self.git("update-index", "--cacheinfo", "160000," + sh("git", "rev-parse", "HEAD", cwd=module).stdout.strip() + ",sub")
        with self.subTest("index"): assert_reported()
        self.git("commit", "-qm", "move submodule")
        self.assertEqual(self.git("rev-parse", "HEAD:sub").stdout, sh("git", "rev-parse", "HEAD", cwd=module).stdout)
        with self.subTest("commit"): assert_reported()


if __name__ == "__main__":
    unittest.main()
