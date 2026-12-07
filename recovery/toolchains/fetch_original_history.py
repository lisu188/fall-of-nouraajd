import argparse
import json
from pathlib import Path
import re
import subprocess

ARCHIVE_REFS = (
    ("refs/pull/1697/head", "refs/recovery/complete-367", "8ef5551f4b17f1ef56b45c28c853a98450ae3d1b"),
    ("refs/pull/1698/head", "refs/recovery/old-main", "03a3d552579f53e07c0d6af1b399945d2ca1c5a5"),
    ("refs/pull/212/head", "refs/recovery/original-map", "8965c542530e1e58bb2917bf8d6b756735f57561"),
    ("refs/pull/213/head", "refs/recovery/original-game", "108bdcbeda04cefeba5e1895f91df023cea8487f"),
)


def fetchOriginalHistory(repo, refs=ARCHIVE_REFS):
    refspecs = [f"{remote}:{local}" for remote, local, _ in refs]
    subprocess.run(["git", "fetch", "--no-tags", "--no-recurse-submodules", "origin", *refspecs], cwd=repo, check=True)
    for _, local, expected in refs:
        actual = subprocess.check_output(["git", "rev-parse", local], cwd=repo, text=True).strip()
        if actual != expected:
            raise ValueError(f"Archived recovery ref {local} changed: expected {expected}, found {actual}")


def verifyOriginalObjects(repo, catalog):
    objects = set()
    for tree in catalog["trees"]:
        if not tree["commits"]:
            raise ValueError("Historical tree has no source commits")
        objects.add((tree["tree"], "tree"))
        objects.update((commit, "commit") for commit in tree["commits"])
    if not objects or any(not re.fullmatch(r"[0-9a-f]{40}", oid) for oid, _ in objects):
        raise ValueError("Recovery catalog contains no objects or invalid Git object IDs")
    expected = [f"{oid} {kind}" for oid, kind in sorted(objects)]
    result = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objectname) %(objecttype)"],
        cwd=repo,
        input="".join(f"{oid}\n" for oid, _ in sorted(objects)),
        text=True,
        capture_output=True,
        check=True,
    )
    observed = result.stdout.splitlines()
    if observed != expected:
        missing = sorted(set(expected) - set(observed))
        raise ValueError(
            f"Original recovery objects unavailable or wrong type ({len(missing)}): {', '.join(missing[:8])}"
        )
    return len(objects)


def main():
    parser = argparse.ArgumentParser(description="Fetch and verify the pinned pre-rewrite recovery history")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    repo = args.repo_root.resolve()
    try:
        catalog = json.loads((repo / "recovery/catalog.json").read_text(encoding="utf-8"))
        fetchOriginalHistory(repo)
        print(f"Verified {verifyOriginalObjects(repo, catalog)} original Git objects")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Historical recovery preflight failed: {error}\n")


if __name__ == "__main__":
    main()
