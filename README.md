English | [Español](README.es.md)

# agent-quality-harness

A small, dependency-free quality gate for work done by automated coding workers. Work does not count as done until it has:

1. a **contract** (task, lane, executor, allowed file globs, criteria as shell commands);
2. a clean **scope audit** (no changed file outside the allowed globs);
3. **receipts** (each criterion was run at the current commit: exit code and output hash recorded);
4. **independent review** (a reviewer different from the executor approved *this* commit);
5. a **lane gate** (stricter lanes, such as `infra`, need more approvals).

Any new commit invalidates earlier receipts and approvals.

## Install

```sh
git clone <this repo> && cd agent-quality-harness && chmod +x bin/agent-harness
```

Python 3.8+ and git. Standard library only.

## Example

```sh
bin/agent-harness validate examples/contract.example.json
# the contract goes in .harness/ so that the scope audit does not count it as a change
mkdir -p .harness && cp examples/contract.example.json .harness/contract.json
bin/agent-harness scope   .harness/contract.json --base main
bin/agent-harness receipt .harness/contract.json
bin/agent-harness review  .harness/contract.json --reviewer reviewer-b --verdict approve
bin/agent-harness gate    .harness/contract.json --base main --lanes examples/lanes.example.json
```

State is stored in `.harness/` (git-ignored) inside the repository.

## Limits and trust model

- This is a **process check, not a security boundary.** Reviewer identity is **declared** (the `--reviewer` name is whatever the caller passes); nothing authenticates it.
- `.harness/` holds receipts and verdicts as plain JSON. **Anyone with write access can edit it.** For stronger guarantees keep it outside the worker's reach (separate user, read-only mount) or sign the files.
- Criteria are **executed with `shell=True`** from the contract. Only run contracts you trust, and never build a contract from untrusted input.
- Scope audit covers committed changes since `--base`, unstaged and staged changes, and untracked files (not ignored ones).
- A receipt or approval is **invalidated by any change**, including **uncommitted** edits: the harness stores the commit plus a fingerprint of the working tree and compares both at the gate.

## Tests

```sh
bash tests/run.sh
```

## License

MIT, see [LICENSE](LICENSE).

---

Want it set up for you? → [We install it for you](https://github.com/mateopinto56-go/agent-ops-toolkit/blob/main/docs/lo-instalamos.md?utm_source=github&utm_medium=readme&utm_campaign=agent-quality-harness)
