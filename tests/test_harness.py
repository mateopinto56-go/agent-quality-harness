import hashlib, json, os, subprocess, sys, tempfile, unittest, unittest.mock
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

    def cli(self, cmd, *extra):
        return sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, "--base", "HEAD~1", *extra)

    def test_validate_rejects_incomplete(self):
        bad = self.repo / "bad.json"; bad.write_text("{}")
        r = sh(sys.executable, BIN, "validate", bad)
        self.assertEqual(r.returncode, 1); self.assertIn("missing field: task", r.stdout)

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
        self.assertIn("needs 1 independent approval(s) at this version, has 0", r.stdout)  # the review too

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
        r = self.cli("gate"); self.assertEqual(r.returncode, 1); self.assertIn("no receipt: true", r.stdout)
        r = self.cli("receipt"); self.assertEqual((r.returncode, r.stdout), (0, "PASS true\n"))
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
        self.assertIn("needs 1 independent approval(s) at this version, has 0", r.stdout)  # the review too

    def test_reject_blocks(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "reject")
        self.assertIn("rejected", self.cli("gate").stdout)

    def test_a_misspelled_verdict_is_an_error(self):
        r = self.cli("review", "--reviewer", "rev-b", "--verdict", "rejected")
        self.assertEqual(r.returncode, 2, r.stdout); self.assertIn("verdict must be approve or reject", r.stdout)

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
        for text in ("5", "null"):
            bad = self.repo / "other.json"; bad.write_text(text)
            r = sh(sys.executable, BIN, "validate", bad)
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
               {"code": {"reviewers": 0, "receipts": False}}, {}, [], None, {"code": 5}, {"code": {"reviewers": 1}}, {"code": {"reviewers": 1, "receipts": None}}]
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
        lanes.write_text(json.dumps({"code": {"reviewers": 2, "receipts": True}}))  # stricter than the default lanes
        r = self.cli("gate", "--lanes", lanes); self.assertEqual(r.returncode, 1); self.assertIn("needs 2", r.stdout)

    def test_each_lane_asks_for_its_own_receipts_and_reviewers(self):
        for lane, missing in (("docs", "needs 1"), ("code", "no receipt: true\nneeds 1"), ("infra", "no receipt: true\nneeds 2")):
            with self.subTest(lane=lane):
                c = json.loads(self.contract.read_text()); c["lane"] = lane; self.contract.write_text(json.dumps(c))
                self.assertEqual(self.cli("gate").stdout, missing + " independent approval(s) at this version, has 0\n")

    def test_an_unknown_lane_does_not_pass(self):
        c = json.loads(self.contract.read_text()); c["lane"] = "cdoe"; self.contract.write_text(json.dumps(c))
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("unknown lane: cdoe", r.stdout)

    def test_gate_rejects_empty_lanes_value(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(self.cli("gate").returncode, 0)  # the default lanes would let it pass
        r = self.cli("gate", "--lanes", "")  # what --lanes "$LANES" becomes when LANES is empty
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertNotIn("gate passed", r.stdout)
        self.assertIn("--lanes", r.stderr.splitlines()[-1])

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
        sh("git", "init", "-q", cwd=plain)  # a repository without commits
        r = sh(sys.executable, BIN, "review", self.contract, "--repo", plain, "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertFalse((plain / ".harness").exists())

    def test_without_repo_the_current_folder_is_used(self):
        r = sh(sys.executable, BIN, "scope", self.contract, "--base", "HEAD~1", cwd=self.repo)
        self.assertEqual((r.returncode, r.stdout), (0, "in scope\n"), r.stderr)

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

    def add(self, name, text="x\n"):
        (self.repo / name).write_text(text); self.git("add", name)
        r = self.git("commit", "-qm", name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def assert_scope(self, base, *outside, repo=None):
        r = sh(sys.executable, BIN, "scope", self.contract, "--repo", repo or self.repo, "--base", base)
        self.assertEqual(r.stdout.splitlines(), list(outside) or ["in scope"], r.stderr)
        self.assertEqual(r.returncode, 1 if outside else 0)

    def shallow_clone(self, depth):
        clone = Path(tempfile.mkdtemp()) / "clone"
        r = sh("git", "clone", "-q", "--depth", depth, "--no-single-branch", "--branch", "work", self.repo.as_uri(), clone)
        self.assertEqual(r.returncode, 0, r.stderr)
        return clone

    def test_scope_ignores_what_the_base_gained_after_the_branch_point(self):
        self.git("branch", "work"); self.add("theirs.txt")
        self.git("checkout", "-q", "work"); self.add("src/mine.py")
        self.assert_scope("main")
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        r = sh(sys.executable, BIN, "gate", self.contract, "--repo", self.repo, "--base", "main")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.add("mine.txt")
        self.assert_scope("main", "mine.txt")

    def test_scope_after_merging_the_base_into_the_branch(self):
        self.git("branch", "work"); self.add("theirs.txt")
        self.git("checkout", "-q", "work"); self.add("src/mine.py")
        self.git("merge", "-q", "--no-edit", "main")
        self.git("checkout", "-q", "main"); self.add("theirs.txt", "newer\n"); self.git("checkout", "-q", "work")
        self.assert_scope("main")
        self.git("merge", "-q", "--no-commit", "main"); (self.repo / "theirs.txt").write_text("lost in the merge\n")
        self.git("commit", "-qam", "merge main")
        self.assert_scope("main", "theirs.txt")

    def test_scope_sees_a_change_dropped_by_a_merge_with_several_branch_points(self):
        for newest in ("other", "work"):  # git merge-base alone names the newest one
            with self.subTest(newest):
                self.git("checkout", "-q", "-B", "work", "main"); self.git("checkout", "-q", "-B", "other", "main")
                for branch, name in (("other", newest + ".txt"), ("work", f"src/{newest}.py")):
                    self.git("checkout", "-q", branch)
                    with unittest.mock.patch.dict(os.environ, GIT_COMMITTER_DATE=f"{2030 if branch == newest else 2029}-01-01T00:00:00Z"):
                        self.add(name)
                    self.git("tag", "-f", branch + "-point")
                self.git("merge", "-q", "--no-commit", "other-point"); self.git("rm", "-qf", newest + ".txt")
                self.git("commit", "-qm", "merge, dropping their file")
                self.git("checkout", "-q", "other"); self.git("merge", "-q", "--no-edit", "work-point")
                self.git("checkout", "-q", "work")
                self.assertEqual(len(self.git("merge-base", "--all", "other", "work").stdout.split()), 2)
                self.assert_scope("other", newest + ".txt")

    def test_scope_without_a_common_ancestor_compares_with_the_base(self):
        self.git("checkout", "-qb", "work"); self.add("src/mine.py")
        with self.subTest("shallow clone"):
            clone = self.shallow_clone(1)
            self.assertNotEqual(sh("git", "merge-base", "origin/main", "HEAD", cwd=clone).returncode, 0)
            self.assert_scope("origin/main", repo=clone)
        empty_tree = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        with self.subTest("empty tree"):
            self.assert_scope(empty_tree)
        self.add("mine.txt")
        with self.subTest("empty tree, file outside"):
            self.assert_scope(empty_tree, "mine.txt")
        with self.subTest("shallow clone, file outside"):
            self.assert_scope("origin/main", "mine.txt", repo=self.shallow_clone(1))

    def test_scope_in_a_shallow_clone_that_misses_the_real_branch_point(self):
        self.add("x.txt", "1\n"); self.git("branch", "side")
        self.add("x.txt", "2\n"); self.git("checkout", "-qb", "work")
        self.add("x.txt", "1\n")  # undoes a change of main
        for i in range(3): self.add(f"src/{i}.py")
        self.git("checkout", "-q", "side"); self.add("src/side.py")
        self.git("checkout", "-q", "work"); self.git("merge", "-q", "--no-edit", "side")
        self.assert_scope("main", "x.txt")
        clone = self.shallow_clone(4)
        old = sh("git", "rev-parse", "side~1", cwd=self.repo).stdout
        self.assertEqual(sh("git", "merge-base", "--all", "origin/main", "HEAD", cwd=clone).stdout, old)
        self.assert_scope("origin/main", "x.txt", repo=clone)

    def test_scope_and_gate_do_not_pass_without_a_base(self):
        self.git("checkout", "-qb", "work")
        (self.repo / "secret.txt").write_text("x"); self.git("add", "secret.txt"); self.git("commit", "-qm", "out of scope")
        (self.repo / "src" / "a.py").write_text("x = 3\n"); self.git("commit", "-qam", "in scope")
        self.assertEqual(self.cli("receipt").returncode, 0)
        self.assertEqual(self.cli("review", "--reviewer", "rev-b", "--verdict", "approve").returncode, 0)
        for cmd in ("scope", "gate"):
            for base in ((), ("--base", "")):  # an unset variable in a script gives an empty one
                r = sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, *base)
                self.assertEqual(r.returncode, 2, r.stdout); self.assertIn(f"{cmd} needs --base", r.stderr)
            r = sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, "--base", "main")
            self.assertEqual(r.returncode, 1); self.assertIn("secret.txt", r.stdout)
        for cmd in (("receipt",), ("review", "--reviewer", "rev-b", "--verdict", "approve"), ("validate",)):
            r = sh(sys.executable, BIN, cmd[0], self.contract, "--repo", self.repo, *cmd[1:])
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_base_that_leaves_nothing_to_check_does_not_pass(self):
        (self.repo / "secret.txt").write_text("x"); self.git("add", "-A"); self.git("commit", "-qm", "out of scope, on main itself")
        self.assertEqual(self.cli("receipt").returncode, 0)
        self.assertEqual(self.cli("review", "--reviewer", "rev-b", "--verdict", "approve").returncode, 0)
        self.git("branch", "merged-into"); start = self.git("rev-parse", "HEAD~1").stdout.strip()
        for cmd in ("scope", "gate"):
            for base in ("main", "HEAD", "merged-into"):
                r = sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, "--base", base)
                self.assertEqual(r.returncode, 2, f"{cmd} {base}: {r.stdout}"); self.assertIn("nothing to check", r.stdout + r.stderr)
            r = sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, "--base", start)
            self.assertEqual(r.returncode, 1); self.assertIn("secret.txt", r.stdout)

    def test_base_is_never_read_as_a_git_option(self):
        (self.repo / "secret.txt").write_text("x"); self.git("add", "-A"); self.git("commit", "-qm", "out of scope")
        for base in ("--stat", "--cached", "--quiet"):
            r = sh(sys.executable, BIN, "scope", self.contract, "--repo", self.repo, "--base=" + base)
            self.assertEqual(r.returncode, 2, f"{base}: {r.stdout}"); self.assertIn("unknown --base", r.stdout + r.stderr)

    def test_says_when_only_uncommitted_changes_were_checked(self):
        (self.repo / "secret.txt").write_text("x"); self.git("add", "-A"); self.git("commit", "-qm", "out of scope")
        (self.repo / "src" / "a.py").write_text("x = 4\n")
        r = sh(sys.executable, BIN, "scope", self.contract, "--repo", self.repo, "--base", "main")
        self.assertIn("only uncommitted changes were checked", r.stderr)
        self.assertNotIn("only uncommitted", self.cli("scope").stderr)

    def test_unknown_base_is_an_error(self):
        for cmd in ("scope", "gate"):
            r = sh(sys.executable, BIN, cmd, self.contract, "--repo", self.repo, "--base", "no-such-ref")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertIn("unknown --base", r.stdout); self.assertIn("fatal:", r.stdout)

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
        self.git("-c", "diff.ignoreSubmodules=none", "commit", "-qm", "move submodule")  # with "all", git 2.39 finds nothing to commit
        self.assertEqual(self.git("rev-parse", "HEAD:sub").stdout, sh("git", "rev-parse", "HEAD", cwd=module).stdout)
        with self.subTest("commit"): assert_reported()

    @unittest.skipIf(os.name == "nt", "no file lock on Windows")
    def test_two_reviews_at_once_are_both_kept(self):
        self.cli("receipt")
        # the first review stops between reading and writing the verdicts, and the second one starts there
        slow = ("import json, runpy, sys, time\nreal = json.dumps\n"
                "def dumps(*a, **k):\n    if 'indent' in k: print('read', flush=True); time.sleep(2)\n    return real(*a, **k)\n"
                "json.dumps = dumps; sys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
        first = subprocess.Popen([sys.executable, "-c", slow, str(BIN), "review", str(self.contract), "--repo", str(self.repo),
                                  "--reviewer", "rev-a", "--verdict", "approve"], stdout=subprocess.PIPE, text=True)
        self.assertEqual(first.stdout.readline(), "read\n")
        second = self.cli("review", "--reviewer", "rev-b", "--verdict", "reject")
        first.communicate(timeout=30)
        self.assertEqual((first.returncode, second.returncode), (0, 0))
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("a reviewer rejected this version", r.stdout)

    def test_emptied_verdicts_file_stops_the_review(self):
        self.cli("review", "--reviewer", "rev-a", "--verdict", "reject")
        (self.repo / ".harness" / "t1.verdicts.json").write_text("")  # a write cut short: the rejection is gone
        self.assertEqual(self.cli("review", "--reviewer", "rev-b", "--verdict", "approve").returncode, 2)

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs folder permissions")
    def test_review_is_recorded_where_no_new_file_fits_or_there_is_no_lock(self):
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-a", "--verdict", "approve")
        (self.repo / ".harness").chmod(0o555)
        r = self.cli("review", "--reviewer", "rev-b", "--verdict", "reject")
        (self.repo / ".harness").chmod(0o755)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("rejected", self.cli("gate").stdout)
        nolock = Path(tempfile.mkdtemp())  # stands for a disk whose flock fails
        (nolock / "sitecustomize.py").write_text("import fcntl\ndef f(*a): raise OSError(95, 'not supported')\nfcntl.flock = f\n")
        with unittest.mock.patch.dict(os.environ, PYTHONPATH=str(nolock)):
            r = self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("no file lock", r.stderr)
        self.assertEqual(self.cli("gate").stdout, "gate passed\n")

    def test_contract_change_invalidates_approval_but_not_rejection(self):
        base = json.loads(self.contract.read_text())
        self.contract = Path(tempfile.mkdtemp()) / "c.json"  # outside the repository, where the fingerprint cannot see it
        def write(**k): self.contract.write_text(json.dumps({**base, **k}))
        write(); (self.repo / "other.txt").write_text("x"); (self.repo / "contract.json").unlink()
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(self.cli("gate").stdout, "out of scope: other.txt\n")
        write(allowed=["*"])
        r = self.cli("gate")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("has 0 (1 more for another version of the contract)", r.stdout)
        self.cli("review", "--reviewer", "rev-c", "--verdict", "reject"); write(allowed=["*", "x"])
        self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(self.cli("gate").stdout, "a reviewer rejected this version\n")
        write(allowed=["*"], executor="rev-c")
        self.assertIn("a reviewer rejected this version", self.cli("gate").stdout)
        write(allowed=["*"]); self.cli("review", "--reviewer", "rev-c", "--verdict", "approve")  # withdraws the rejection
        write(allowed=["*"], executor="rev-c"); self.cli("review", "--reviewer", "rev-b", "--verdict", "approve")
        self.assertEqual(self.cli("gate").stdout, "gate passed\n")

    @unittest.skipIf(os.name == "nt", "Windows drops a final space in folder names")
    def test_repository_folder_ending_in_a_space_is_not_taken_for_its_neighbour(self):
        spaced = Path(str(self.repo) + " "); sh("cp", "-R", self.repo, spaced)
        (spaced / "other.txt").write_text("x")
        self.assert_scope("HEAD~1", "other.txt", repo=spaced)

    def test_brackets_in_a_glob_also_match_a_folder_with_that_name(self):
        c = json.loads(self.contract.read_text()); c["allowed"] += ["app/[id]/*"]; self.contract.write_text(json.dumps(c))
        for d in ("[id]", "i", "x"):
            (self.repo / "app" / d).mkdir(parents=True); (self.repo / "app" / d / "page.tsx").write_text("x")
        self.assert_scope("HEAD~1", "app/x/page.tsx")

    def rejected(self):
        """A recorded rejection with a long note: the file, and its content."""
        self.cli("receipt"); self.cli("review", "--reviewer", "rev-b", "--verdict", "reject", "--note", "n" * 3000)
        vp = self.repo / ".harness" / "t1.verdicts.json"
        self.assertEqual(json.loads(vp.read_text())[0]["note"], "n" * 3000)
        return vp, vp.read_bytes()

    def reviewers(self, vp):
        return [v["reviewer"] for v in json.loads(vp.read_text())]

    @unittest.skipIf(os.name == "nt", "no file size limit on Windows")
    def test_review_that_does_not_fit_keeps_earlier_verdicts(self):
        import resource
        vp, before = self.rejected()
        for room in (0, 1, 100):  # the write stops there, like on a full disk; -B keeps the limit away from bytecode files
            r = subprocess.run([sys.executable, "-B", str(BIN), "review", str(self.contract), "--repo", str(self.repo),
                                "--reviewer", "rev-c", "--verdict", "approve"], capture_output=True, text=True,
                               preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (len(before) + room,) * 2))
            self.assertEqual(vp.read_bytes(), before, room)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertTrue(r.stdout.startswith("error: cannot record"), r.stdout)
        self.assertIn("rejected", self.cli("gate").stdout)

    @unittest.skipIf(os.name == "nt", "no SIGKILL on Windows")
    def test_review_killed_at_any_step_keeps_earlier_verdicts(self):
        vp, before = self.rejected()
        # kills the review just before or after its n-th file operation since it took the lock
        killer = ("import os, runpy, signal, sys\nleft, inside = int(sys.argv[1]), 0\nsys.argv = sys.argv[2:]\n"
                  "def hook(frame, event, arg):\n    global left, inside\n"
                  "    if event == 'c_return' and arg.__name__ == 'flock': inside = 1\n"
                  "    if inside and event in ('c_call', 'c_return') and arg.__name__ in ('open', 'write', 'truncate', 'replace', 'rename'):\n"
                  "        left -= 1\n        if left == 0: os.kill(os.getpid(), signal.SIGKILL)\n"
                  "sys.setprofile(hook); runpy.run_path(sys.argv[0], run_name='__main__')\n")
        for n in range(1, 200):
            vp.write_bytes(before)
            r = sh(sys.executable, "-c", killer, n, BIN, "review", self.contract, "--repo", self.repo, "--reviewer", "rev-c", "--verdict", "approve")
            if r.returncode == 0: break
            self.assertEqual(r.returncode, -9, r.stderr)
            self.assertNotEqual(self.cli("gate").returncode, 0)
            r = self.cli("review", "--reviewer", "rev-d", "--verdict", "approve")
            self.assertEqual(r.returncode, 0, f"step {n}: {r.stdout}"); self.assertIn(self.reviewers(vp), (["rev-b", "rev-d"], ["rev-b", "rev-c", "rev-d"]))
            self.assertIn("rejected", self.cli("gate").stdout, f"step {n}")
        self.assertGreater(n, 6); self.assertEqual(self.reviewers(vp), ["rev-b", "rev-c"])

    def test_half_written_verdict_stops_the_gate_until_the_next_review(self):
        vp, before = self.rejected()
        self.cli("review", "--reviewer", "rev-c", "--verdict", "approve")
        tail = vp.read_bytes()[len(before):]
        for cut in (1, 5, len(tail) // 2, len(tail)):
            vp.write_bytes(before + tail[:cut])
            blank = not tail[:cut].strip()
            r = self.cli("gate")
            self.assertEqual(r.returncode, 1 if blank else 2, r.stdout)
            r = self.cli("review", "--reviewer", "rev-d", "--verdict", "approve")
            self.assertEqual(r.returncode, 0, r.stdout); self.assertEqual("cut short" in r.stderr, not blank)
            self.assertEqual(self.reviewers(vp), ["rev-b", "rev-d"])
        for other in (b"[]", b"x", b"]"):  # not left by a review: nothing is dropped
            vp.write_bytes(before + other)
            self.assertEqual(self.cli("review", "--reviewer", "rev-d", "--verdict", "approve").returncode, 2)
            self.assertEqual(vp.read_bytes(), before + other)

    @unittest.skipIf(os.name == "nt", "no owner or group on Windows")
    def test_review_keeps_the_file_its_owner_group_and_permissions(self):
        vp, _ = self.rejected()
        for gid in os.getgroups():  # a group of ours that is not the one new files get
            try: os.chown(vp, -1, gid)
            except OSError: continue
            if gid != (self.repo / "src" / "a.py").stat().st_gid: break
        vp.chmod(0o660)
        what = lambda s: (s.st_ino, s.st_uid, s.st_gid, s.st_mode)
        before = what(vp.stat())
        # chown is simulated: the review must neither need it nor call it, whoever runs it
        fake = Path(tempfile.mkdtemp())
        (fake / "sitecustomize.py").write_text("import os\ndef no(*a, **k): raise SystemExit('changed the file or its owner')\n"
                                               "os.chown = os.chmod = os.replace = os.rename = no\n")
        with unittest.mock.patch.dict(os.environ, PYTHONPATH=str(fake)):
            r = self.cli("review", "--reviewer", "rev-c", "--verdict", "approve")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(what(vp.stat()), before)
        self.assertEqual(self.reviewers(vp), ["rev-b", "rev-c"])
        vp.chmod(0o444)
        if not os.access(vp, os.W_OK):  # not running as root
            self.assertEqual(self.cli("review", "--reviewer", "rev-b", "--verdict", "approve").returncode, 2)
            self.assertIn("rejected", self.cli("gate").stdout)


if __name__ == "__main__":
    unittest.main()
