"""Quality harness for automated coding workers: contract -> scope audit -> receipts -> independent review -> gate."""
import errno, fnmatch, hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
try: import fcntl
except ImportError: fcntl = None  # Windows

REQUIRED = ["task", "lane", "executor", "allowed", "criteria"]
DEFAULT_LANES = {
    "docs": {"reviewers": 1, "receipts": False},
    "code": {"reviewers": 1, "receipts": True},
    "infra": {"reviewers": 2, "receipts": True},
}

def load_json(path):
    try:
        return json.loads(Path(path).read_text())
    except OSError:
        raise ValueError(f"cannot read {path}") from None

def state_dir(repo):
    d = Path(repo) / ".harness"
    if d.exists() and not d.is_dir():
        raise ValueError(".harness must be a directory, but a file with that name exists")
    d.mkdir(exist_ok=True)
    return d

def git_raw(repo, *args):
    """Exact git output: no newline translation or stripping, which would garble file names."""
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(repo), *args], capture_output=True, check=True)
    except subprocess.CalledProcessError as e:
        raise ValueError(f"not a git repository (or unknown --base): {repo}\n{e.stderr.decode('utf-8', 'replace')}".rstrip()) from None
    if args[0] == "ls-files" and r.stderr:  # it skips a folder it cannot open, warns and still exits 0
        raise ValueError(f"cannot list every file in {repo}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout.decode("utf-8", "surrogateescape")

def git(repo, *args):
    return git_raw(repo, *args).strip()

def git_names(repo, *args):
    """File names from a git command, NUL-separated (-z) so git never quotes them."""
    return [f for f in git_raw(repo, *args).split("\0") if f]

def submodules(repo, *paths):
    """Paths recorded as submodules (mode 160000)."""
    return {e.split("\t", 1)[1] for e in git_names(repo, "ls-files", "-z", "--stage", *paths) if e.startswith("160000 ")}

def path_state(path):
    """Fingerprint of one path: link target, file mode and content, or every non-ignored file of a nested repository."""
    h = hashlib.sha256()
    try:
        if path.is_symlink():
            h.update(b"link\0" + os.fsencode(os.readlink(path)) + b"\0")
            if not path.is_file(): return h.hexdigest()  # to a folder, or dangling: the target path is all there is
        if path.is_dir():
            if (path / ".git").exists():
                h.update(b"repo\0")
                modules = submodules(path)
                for f in sorted(set(git_names(path, "ls-files", "-z", "--cached", "--others", "--exclude-standard"))):
                    p = path / f
                    # a tracked file replaced by a plain folder: git lists what is in the folder as separate files
                    replaced = f not in modules and p.is_dir() and not p.is_symlink() and not (p / ".git").exists()
                    h.update(f"{f}\0{'missing' if replaced else path_state(p)}\0".encode("utf-8", "surrogateescape"))
            elif any(path.iterdir()):  # git reports nothing about files left in a submodule that is not checked out
                raise ValueError(f"cannot check {str(path)!r}: submodule folder has files but is not checked out")
            else: h.update(b"empty\0")
        elif path.exists():
            h.update(b"exec\0" if path.stat().st_mode & 0o100 else b"file\0")
            h.update(path.read_bytes())
        else: h.update(b"missing\0")
    except OSError as e:
        raise ValueError(f"cannot read {str(path)!r}: {e.strerror}") from None
    return h.hexdigest()

def worktree_state(repo):
    """Fingerprint of uncommitted work (tracked diff, staged diff, untracked files, nested repositories and submodules), ignoring .harness/."""
    here = ("--", ".", ":(exclude).harness")
    h = hashlib.sha256()
    h.update(git_raw(repo, "diff", "--no-ext-diff", "--no-textconv", "--full-index", "HEAD", *here).encode("utf-8", "surrogateescape"))
    # the diff above skips the index, so a staged edit whose file was put back needs its own diff, kept apart from the first
    staged = git_raw(repo, "diff", "--no-ext-diff", "--no-textconv", "--full-index", "--ignore-submodules=none", "--cached", "HEAD", *here)
    if staged: h.update(f"\0staged\0{staged}".encode("utf-8", "surrogateescape"))
    names = set(git_names(repo, "ls-files", "-z", "--others", "--exclude-standard", *here))
    # git diff only says a submodule is "-dirty", so submodules are read like nested repositories
    names |= submodules(repo, *here)
    for f in sorted(names):
        h.update(f"\0{f}\0{path_state(Path(repo) / f)}".encode("utf-8", "surrogateescape"))
    return h.hexdigest()

def validate_contract(c):
    if not isinstance(c, dict):
        return ["contract must be a JSON object with fields: " + ", ".join(REQUIRED)]
    nonempty = lambda v: isinstance(v, str) and v.strip() != ""
    errors = [f"missing field: {k}" for k in REQUIRED if k not in c]
    errors += [f"{k} must be a non-empty string" for k in ("task", "lane", "executor") if k in c and not nonempty(c[k])]
    if nonempty(c.get("task")) and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", c["task"]):
        errors.append("task may only use letters, digits, '.', '_' and '-', and must start with a letter or digit (it names files in .harness/)")
    if "criteria" in c and not (isinstance(c["criteria"], list) and c["criteria"] and all(map(nonempty, c["criteria"]))):
        errors.append("criteria must be a non-empty list of shell commands (non-empty strings)")
    if "allowed" in c and not (isinstance(c["allowed"], list) and c["allowed"] and all(map(nonempty, c["allowed"]))):
        errors.append("allowed must be a non-empty list of glob patterns (non-empty strings)")
    return errors

def validate_lanes(lanes):
    """Raise ValueError unless lanes maps each lane name to {"reviewers": int >= 1, "receipts": bool}."""
    if not (isinstance(lanes, dict) and lanes):
        raise ValueError("lanes file must be a non-empty JSON object of lane name -> settings")
    for name, lane in lanes.items():
        if not isinstance(lane, dict):
            raise ValueError(f"lane {name}: settings must be an object with reviewers and receipts")
        r = lane.get("reviewers")
        if not (isinstance(r, int) and not isinstance(r, bool) and r >= 1):
            raise ValueError(f"lane {name}: reviewers must be an integer of at least 1")
        if not isinstance(lane.get("receipts"), bool):
            raise ValueError(f"lane {name}: receipts must be true or false")

def audit_scope(repo, contract, base):
    """Changed files (committed since the branch point with base, plus working tree) that fall outside the contract's globs."""
    diff = lambda *what: set(git_names(repo, "diff", "-z", "--no-renames", "--ignore-submodules=untracked", "--name-only", *what))
    name, base = base, git(repo, "rev-parse", "--verify", "--end-of-options", base)  # never an option of git diff
    changed = diff(base, "HEAD")
    # base may have moved on: leave out what HEAD has exactly as at every branch point (there can be several).
    # A shallow clone may name the wrong branch point and hide a change, so there base itself is the reference.
    if git(repo, "rev-parse", "--is-shallow-repository") == "false":
        try: points = git(repo, "merge-base", "--all", base, "HEAD").split()
        except ValueError: points = []  # unrelated history, or base is a tree
        if points: changed &= set().union(*(diff(p, "HEAD") for p in points))
    committed = {f for f in changed if not f.startswith(".harness/")}
    changed |= diff() | diff("--cached")
    changed |= set(git_names(repo, "ls-files", "-z", "--others", "--exclude-standard"))
    changed = {f for f in changed if not f.startswith(".harness/")}
    if not changed:
        raise ValueError(f"nothing to check: no changes since {name}; pass as --base the commit the work started from")
    if not committed:
        print(f"note: no committed changes since {name}, only uncommitted changes were checked; "
              "if the work has commits, pass as --base the commit it started from", file=sys.stderr)
    # app/[id]/* also means the folder called [id], not only app/i/ and app/d/
    globs = contract["allowed"] + [g.replace("[", "[[]") for g in contract["allowed"]]
    # unprintable names are escaped so each one stays on a single line of the report
    return sorted(f if f.isprintable() else json.dumps(f) for f in changed if not any(fnmatch.fnmatch(f, g) for g in globs))

def make_receipts(repo, contract):
    head = git(repo, "rev-parse", "HEAD")
    receipts = []
    for cmd in contract["criteria"]:
        p = subprocess.run(cmd, shell=True, cwd=repo, capture_output=True)
        out = p.stdout + p.stderr
        receipts.append({"command": cmd, "exit": p.returncode, "output_sha256": hashlib.sha256(out).hexdigest(),
                         "head": head, "state": worktree_state(repo), "time": time.time()})
    path = state_dir(repo) / f"{contract['task']}.receipts.json"
    path.write_text(json.dumps(receipts, indent=2))
    return receipts

def contract_state(contract):
    return hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()

def _who(name):
    return name.strip().casefold()

def append_item(path, item):
    """Add item to the JSON list in path so that a write cut short at any point keeps the earlier items.

    The item goes after the closing bracket, and then that one byte becomes a comma. The file is never
    replaced, so its owner, group, permissions and links stay as they are."""
    with open(path, "r+b", buffering=0) as f:
        text = f.read().decode("latin-1")  # one character per byte, so positions are file offsets
        items, end = json.JSONDecoder().raw_decode(text, len(text) - len(text.lstrip()))
        rest = text[end:].strip()
        if not isinstance(items, list) or rest and not rest.startswith("{"):
            raise ValueError(f"{path} is not a list of verdicts")
        if rest: print("note: dropped a verdict that was cut short while it was being recorded", file=sys.stderr)
        new = json.dumps([item], indent=2)[1:].encode()
        try:
            f.truncate(end); f.seek(end)
            if f.write(new) != len(new): raise OSError(errno.ENOSPC, "the disk or the file size limit is full")
            f.seek(end - 1); f.write(b"," if items else b" ")
        except OSError:
            f.truncate(end); raise

def add_verdict(repo, contract, reviewer, verdict, note=""):
    if not (isinstance(reviewer, str) and reviewer.strip()):
        raise ValueError("a reviewer name is required")
    if _who(reviewer) == _who(contract["executor"]):
        raise ValueError("the executor cannot review its own work")
    if verdict not in ("approve", "reject"):
        raise ValueError("verdict must be approve or reject")
    head, state = git(repo, "rev-parse", "HEAD"), worktree_state(repo)  # fail on a non-git --repo before creating .harness/
    path = state_dir(repo) / f"{contract['task']}.verdicts.json"
    # two reviews at once would each write back only their own verdict, so the folder is locked from the read to the write
    lock = None
    try:
        lock = os.open(path.parent, os.O_RDONLY)
        fcntl.flock(lock, fcntl.LOCK_EX)
    except (OSError, AttributeError):  # a disk without file locks, or Windows
        print("note: no file lock here, so record reviews one at a time", file=sys.stderr)
    try:
        if not path.exists(): path.write_text("[]")
        append_item(path, {"reviewer": reviewer, "verdict": verdict, "note": note, "head": head, "state": state,
                           "contract": contract_state(contract), "time": time.time()})
    except OSError as e:
        raise ValueError(f"cannot record the verdict in {path}: {e.strerror}") from None
    finally:
        if lock is not None: os.close(lock)

def gate(repo, contract, base, lanes=None):
    """Return a list of reasons the work cannot pass. Empty list means it passes."""
    if lanes is None: lanes = DEFAULT_LANES
    else: validate_lanes(lanes)
    problems = []
    lane = lanes.get(contract["lane"])
    if lane is None:
        return [f"unknown lane: {contract['lane']}"]
    head = git(repo, "rev-parse", "HEAD")
    state = worktree_state(repo)
    problems += [f"out of scope: {f}" for f in audit_scope(repo, contract, base)]
    d = state_dir(repo)
    if lane["receipts"]:
        rp = d / f"{contract['task']}.receipts.json"
        receipts = json.loads(rp.read_text()) if rp.exists() else []
        by_cmd = {r["command"]: r for r in receipts}
        for cmd in contract["criteria"]:
            r = by_cmd.get(cmd)
            if r is None: problems.append(f"no receipt: {cmd}")
            elif r["head"] != head or r.get("state") != state: problems.append(f"stale receipt (code changed, committed or not): {cmd}")
            elif r["exit"] != 0: problems.append(f"criterion failed (exit {r['exit']}): {cmd}")
    vp = d / f"{contract['task']}.verdicts.json"
    verdicts = [v for v in (json.loads(vp.read_text()) if vp.exists() else []) if v["head"] == head and v.get("state") == state]
    latest = {}
    for v in verdicts:
        who = _who(str(v.get("reviewer") or ""))
        if who: latest[who] = v
    # a change to the contract, even of the executor, does not withdraw a rejection; an approval only counts for the contract reviewed
    if any(v["verdict"] == "reject" for v in latest.values()): problems.append("a reviewer rejected this version")
    approved = [v.get("contract") == contract_state(contract) for who, v in latest.items()
                if v["verdict"] == "approve" and who != _who(contract["executor"])]
    approvals = sum(approved)
    if approvals < lane["reviewers"]:
        problems.append(f"needs {lane['reviewers']} independent approval(s) at this version, has {approvals}"
                        + (f" ({len(approved) - approvals} more for another version of the contract)" if approvals < len(approved) else ""))
    return problems
