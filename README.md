English | [Español](README.es.md)

# agent-quality-harness

Fails when a coding agent changes files outside its task, skips the tests or has no approval from somebody else.

![Terminal: agent-harness gate fails with three reasons: a file out of scope, a test that was not run and no approval. The three are fixed, and the gate passes.](docs/demo.gif)

In the recording, a change by `ana` touches `deploy.yml`, which its contract does not allow. The gate passes once that file is as it was, the tests have passed on that version and somebody else has approved it.

You write a JSON file, the **contract**, with the files a task may touch and the commands that must succeed. `agent-harness gate` exits 0 only if:

1. every file changed since `--base` matches the allowed patterns (**scope audit**; without `--base`, or with no changes since it, the gate exits with 2);
2. every command succeeded and the files have not changed since it finished (**receipts**; the `docs` lane does not ask for them, and an edit made while a command runs goes unnoticed);
3. a reviewer whose name is not the worker's approved this exact version, and no reviewer's latest verdict is a rejection (**review**; the `infra` lane needs two approvals).

A **lane** is the kind of task: `docs`, `code` or `infra` by default. Reviewer names are declared, not verified. Python standard library only.

Any new commit invalidates earlier receipts and approvals: see [what cancels an approval](#what-cancels-an-approval).

## Install

```sh
git clone https://github.com/mateopinto56-go/agent-quality-harness.git && cd agent-quality-harness && chmod +x bin/agent-harness
```

Python 3.8+ and git. Standard library only.

## Example

```sh
bin/agent-harness validate examples/contract.example.json
mkdir -p .harness && cp examples/contract.example.json .harness/contract.json
bin/agent-harness scope   .harness/contract.json --base main
bin/agent-harness receipt .harness/contract.json
bin/agent-harness review  .harness/contract.json --reviewer reviewer-b --verdict approve
bin/agent-harness gate    .harness/contract.json --base main --lanes examples/lanes.example.json
```

Run it on a branch with your changes: on a fresh clone there is nothing to check, so `scope` and `gate` exit with 2. The contract goes in `.harness/` so that the scope audit does not count it as a change. State is stored in `.harness/` inside the repository being checked. The harness leaves that folder out of its own checks, but only this repository's `.gitignore` lists it: add it to yours.

## What cancels an approval

- Any new commit invalidates earlier receipts and approvals.
- Any change to the contract invalidates earlier approvals, also those recorded by versions that did not store the contract, but does not withdraw a rejection unless it renames the task.
- A new commit or an uncommitted edit does withdraw a rejection, and then new approvals are needed.

## Limits and trust model

- This is a **process check, not a security boundary.** Reviewer identity is **declared** (the `--reviewer` name is whatever the caller passes); nothing authenticates it.
- `.harness/` holds receipts and verdicts as plain JSON. **Anyone with write access can edit it.** For stronger guarantees keep it outside the worker's reach (separate user, read-only mount).
- The folder is always `.harness/` at the repository root, and the harness does not check signatures: if you sign the files, verify them yourself before the gate.
- Reviews recorded at the same time wait for each other; on Windows, or on a disk without file locks, `review` says that it cannot wait: record them there one at a time.
- If a review is cut short while it is being recorded, the earlier verdicts stay in the file; when it could not clean up after itself, because it was killed, the gate may exit with 2 until another review is recorded, and the verdict that was cut short does not count. If that was the first review of the task, the file may be left empty: delete it and record the review again.
- Criteria are **executed with `shell=True`** from the contract. Only run contracts you trust, and never build a contract from untrusted input.
- `scope` and `gate` need `--base`, the commit the work started from or the branch it left; without it they exit with 2.
- If you work on the main branch itself, pass the commit you started from, not the name of the branch: a branch compared with itself has no committed changes, so they exit with 2 or, if there are uncommitted edits, check only those edits and say so.
- Earlier versions used `HEAD~1`, which only looks at the last commit and uncommitted changes, so a gate could pass with a forbidden file from an earlier commit.
- For work that is a single commit, pass `--base HEAD~1`.
- The audit compares the result, not each commit: a file added and removed again within the work is not reported, although it stays in the history.
- Scope audit covers committed changes since the branch point with `--base` (files that only `--base` changed after it are left out), unstaged and staged changes, and untracked files (not ignored ones).
- In the allowed globs `*` also matches `/`, so `src/*` covers every subfolder of `src`; `**/` needs at least one folder, so `src/**/*.py` leaves out `src/b.py` and `src/*.py` covers both.
- `app/[id]/*` covers the folder `[id]`, but also `i` and `d`, because brackets are a set of characters; `app/[[]id]/*` covers only `[id]`. New untracked files inside a submodule are not reported.
- In a **shallow clone**, or without a common ancestor, the audit compares with `--base` itself, so files that only `--base` changed are reported too; in a shallow clone, `git fetch --unshallow` avoids it. Commits that are already in the history of `--base` are not audited again, even if `--base` reverted them later. Merging the branch again does not bring them back; to audit them, pass the original branch point as `--base`.
- A receipt or approval is **invalidated by a new commit or by an uncommitted edit**, staged or not, to tracked or untracked files, including those inside submodules and nested repositories (not checked: ignored files, files marked `assume-unchanged` or `skip-worktree`, what is only staged inside a submodule or nested repository, and edits that Git itself does not report as a change, such as those hidden by a clean filter, line-ending conversion or `core.fileMode=false`): the harness stores the commit plus a fingerprint of the working tree and index and compares both at the gate.

## Tests

```sh
bash tests/run.sh
```

## License

MIT, see [LICENSE](LICENSE).

---

Want it set up for you? → [We install it for you](https://github.com/mateopinto56-go/agent-ops-toolkit/blob/main/docs/lo-instalamos.md?utm_source=github&utm_medium=readme&utm_campaign=agent-quality-harness)
