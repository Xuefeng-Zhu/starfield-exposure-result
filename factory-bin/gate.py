"""Verify a sealed executable suite and run the organizer on one committed candidate."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


def gate(args):
    n, repo, rev, seal = args.stage, args.repo.resolve(), args.revision, args.seal
    suite = args.suite.resolve()
    evidence = args.out.resolve()
    stage = f"stage-{n}"
    for commit in (rev, seal):
        require(re.fullmatch("[0-9a-f]{40}", commit) and
                git(repo, "rev-parse", commit + "^{commit}") == commit, "need full commit")
    git(repo, "merge-base", "--is-ancestor", seal, rev)
    digest = hashlib.sha256(suite.read_bytes()).hexdigest()
    require(git(repo, "show", f"{seal}:seals/{stage}.sha256") == digest, "wrong suite")
    require(not git(repo, "rev-list", seal, "--", stage), "product predates seal")
    # Reject a parallel product branch created before the seal and merged later.
    for change in git(repo, "rev-list", "--full-history", f"{seal}..{rev}", "--", stage).splitlines():
        git(repo, "merge-base", "--is-ancestor", seal, change)
    require(git(repo, "show", f"{rev}:seals/{stage}.sha256") == digest, "seal changed")
    for i in range(1, int(n)):
        tag = f"accepted-{i}"
        git(repo, "merge-base", "--is-ancestor", tag, rev)
        git(repo, "diff", "--exit-code", "--quiet", tag, rev, "--", f"stage-{i}")
    require(git(repo, "cat-file", "-t", f"{rev}:{stage}") == "tree", "missing folder")
    with zipfile.ZipFile(suite) as bundle:
        ledger = json.loads(bundle.read("ledger.json"))
    require(isinstance(ledger, dict) and ledger and
            all(isinstance(v, str) and v.strip() for v in ledger.values()), "empty ledger")
    evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=evidence) as tmp:
        clone = Path(tmp) / "result"
        subprocess.run(["git", "clone", "--quiet", "--no-checkout", "--no-local", repo, clone], check=True)
        git(clone, "checkout", "--quiet", "--detach", rev)
        # The private runner manages its own clean service lifecycle and writes observations.
        subprocess.run([sys.executable, suite, clone, n, evidence], check=True)
        rows = json.loads((evidence / "rows.json").read_text())
        require(rows.keys() == ledger.keys(), "ledger coverage differs")
        for key, row in rows.items():
            require(row["pass"] is True and isinstance(row["observed"], str)
                    and row["observed"].strip(), f"missing passing observation for {key}")
        require(not git(clone, "status", "--porcelain", "--ignored"), "suite changed checkout")
        subprocess.run([sys.executable, "-m", "harness", "run", "--track", args.track,
                        "--repo", clone, "--stage", n, "--mode", "isolated",
                        "--out", evidence / "official"], cwd=args.kit, check=True)
    report = json.loads((evidence / "official/report.json").read_text())
    expected = dict(revision=rev, track=args.track, mode="isolated", state="completed",
                    implementation_stage=n, claimed_stage=n, share=1.0)
    for key, value in expected.items():
        require(report.get(key) == value, f"official report differs on {key}")
    result = dict(stage=n, revision=rev, seal=seal, sha256=digest, rows=len(rows))
    (evidence / "passed.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("repo", "kit", "suite", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    for flag in ("revision", "seal", "track"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--stage", required=True, choices=list("1234"))
    try:
        gate(parser.parse_args())
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        sys.exit(f"BLOCK: {exc}")
