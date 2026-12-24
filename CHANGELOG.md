# Changelog

What changed in each release, newest first. Versions follow [Semantic Versioning](https://semver.org).

## [v0.3.0](https://github.com/mateopinto56-go/agent-quality-harness/releases/tag/v0.3.0) - 2026-12-23

Fixes a gate that could pass with a forbidden file, with a lost rejection, with an approval given to another contract or with fewer reviewers than you asked for. All of them are present in v0.2.1 and earlier. **`scope` and `gate` now need `--base`, and earlier approvals have to be given again.**

### What was wrong

- Without `--base`, the gate compared with `HEAD~1`, so it only checked the last commit and the uncommitted changes. A forbidden file from an earlier commit passed.
- For work done on `main` itself, `--base main` compared the branch with itself, and a forbidden file in a commit passed too.
- Two reviews recorded at the same time could each write back only their own verdict. If the lost one was a rejection, the gate could pass.
- After an approval, the contract could be changed to allow more files or to use an easier lane, and the approval still counted. This needed a contract that the scope audit does not see, such as one in `.harness/` or outside the repository.
- `--lanes ""`, which is what `--lanes "$LANES"` becomes when the variable is empty, used the default lanes. The gate could pass with fewer reviewers than your file asked for.
- If the disk was full or the process was killed while a review was being recorded, every earlier verdict was lost. The gate did not pass with the broken file, but the rejections in it were gone.

### What changes

- `scope` and `gate` exit with 2 if `--base` is missing or if nothing changed since it. If there are only uncommitted changes to check, they say so.
- Files that only the base branch changed after yours left it are no longer reported, except in a shallow clone or without a common ancestor.
- An approval counts only for the contract that was reviewed. Changing the contract does not withdraw a rejection, unless the task is renamed.
- Reviews of the same repository wait for each other. On Windows, or on a disk without file locks, `review` says that it cannot wait and records the verdict as before.
- `gate` exits with 2 if `--lanes` is empty.
- A review that is cut short keeps the earlier verdicts. If it was killed, the gate may exit with 2 until another review is recorded.
- `app/[id]/*` also matches the folder called `[id]`. Sets of characters work as before, so it still matches `app/i/` too.
- A repository whose folder name ends in a space is no longer taken for the one without it.
- When Git fails, the message includes what Git said.
- In a nested repository, a tracked file replaced by a folder no longer stops `receipt`, `review` and `gate`.

### What you need to do

- Pass `--base` in every script that calls `scope` or `gate`: the branch the work left, such as `main`, or the commit it started from. If the work is on `main`, use the commit. For work that is a single commit, use `--base HEAD~1`.
- Record again the approvals you still need. Those from earlier versions do not store the contract, so they do not count.
- If you ran the gate without `--base` on work with several commits, or with an empty `--lanes`, run it again.

## [v0.2.1](https://github.com/mateopinto56-go/agent-quality-harness/releases/tag/v0.2.1) - 2026-12-22

### Security fix: the gate could approve work edited after review

**Affected:** v0.1.0 (published 2026-12-11) and every commit on `main` before this fix, including those that record version 0.2.0 in `CITATION.cff`. The flaw has been there since the initial release.

**Fixed in:** v0.2.1.

### What went wrong

`agent-harness gate` should reject work that changed after its receipts and approvals were recorded. It could still print `gate passed` and exit 0 when the later, uncommitted edit was:

- only in the index: staged, with the file in the working tree then put back;
- inside an untracked folder that already could not be read when it was approved;
- to a file whose `textconv` or external diff setting in Git (`diff.external`, `GIT_EXTERNAL_DIFF`) hides the difference;
- inside an untracked folder that is its own Git repository;
- inside a submodule that already had uncommitted changes when it was approved, or to an untracked file in a submodule;
- a change of target in an untracked symbolic link that points to a folder or to nothing;
- to an untracked file whose name Git quotes (for example, one with a quotation mark, a backslash or a control character);
- a rename of an untracked file that moved text between its name and its content.

Separately, the scope audit (`scope`, also part of `gate`) missed changes to a submodule outside the allowed paths, even committed ones, when Git was set to ignore it (`ignore = all` in `.gitmodules`, or `diff.ignoreSubmodules`).

New commits always made receipts and approvals stale. So did edits left in the working tree to other tracked files, as long as Git reported them as a change (see "Still not checked"), and content edits to untracked files with ordinary names.

### What to do

1. Update to the fixed version.
2. Run `receipt`, `review` and `gate` again for any open work. Old receipts and approvals may go stale if the repository has uncommitted changes or submodules.
3. If you relied on an earlier approval in a repository with staged changes, unreadable folders, submodules, nested repositories, untracked links, `textconv` or external diff settings, or unusual file names, compare what was merged with what was reviewed. An old `gate passed` does not prove they match.

If you cannot update yet, commit all work, including inside submodules, before recording receipts and approvals, and run the gate on a clean tree and index, with no untracked files, folders or links.

### Behaviour changes

- An untracked file or folder that cannot be read now stops `receipt`, `review` and `gate` with exit code 2, even if it was already unreadable at approval. So does any other warning from `git ls-files`.
- So does a submodule folder that contains files but is not checked out.
- Staging or unstaging work after approval now makes its receipts and approvals stale.
- The scope audit now reports changed submodules even if Git is set to ignore them.

### Still not checked

- By the scope audit: untracked files inside a submodule. The gate fingerprint does include them.
- Ignored files, including those ignored inside a nested repository or submodule.
- Files marked `assume-unchanged` or `skip-worktree` in Git: it does not report edits to them.
- Edits that Git itself does not report as a change, such as those hidden by a clean filter, line-ending conversion or `core.fileMode=false`.
- An edit that is only staged inside a nested repository or a submodule that was already modified. Its files are checked, its index is not.

## [v0.1.0](https://github.com/mateopinto56-go/agent-quality-harness/releases/tag/v0.1.0) - 2026-12-11

### What's Changed
- Enable Dependabot for GitHub Actions ([#1](https://github.com/mateopinto56-go/agent-quality-harness/pull/1))
- Add CONTRIBUTING guide ([#4](https://github.com/mateopinto56-go/agent-quality-harness/pull/4))
- fix(harness): report the old path of renamed files in scope audit ([#17](https://github.com/mateopinto56-go/agent-quality-harness/pull/17))
- fix(validate): reject contracts that are not JSON objects ([#11](https://github.com/mateopinto56-go/agent-quality-harness/pull/11))
- chore(deps): bump actions/checkout from 4 to 7 by dependabot[bot] ([#3](https://github.com/mateopinto56-go/agent-quality-harness/pull/3))
- chore(deps): bump actions/setup-python from 5 to 7 by dependabot[bot] ([#2](https://github.com/mateopinto56-go/agent-quality-harness/pull/2))
- docs: add FUNDING.yml and an install-for-you link ([#22](https://github.com/mateopinto56-go/agent-quality-harness/pull/22))
