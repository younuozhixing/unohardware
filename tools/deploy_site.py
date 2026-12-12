#!/usr/bin/env python3
"""Publish the built site (`make site`, in _site/) to the public repository GitHub Pages serves.

The source repository is private and its plan has no Pages; the public site repository holds only what
`make site` writes (viewer, 3D models, renders, manual, order packs), so the design sources stay
private. Push with git's own authentication; SITE_REPO names another repository.

`--check` says what a deploy would change and exits 1 if anything would: a gate for a build that is
meant to be live, without pushing.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.environ.get("SITE_REPO", "ssh://git@ssh.github.com:443/unomove/unohardware-site.git")
PAGE = os.environ.get("SITE_URL", "https://unomove.github.io/unohardware-site/")
# What every build has: the redirect at the root, the viewer, its 3D models and the live routing table.
# The push replaces the published tree, so a missing one of these would take the site down, not just
# leave a page out.
REQUIRED = ["index.html", "viewer/index.html", "viewer/3d", "routed/status.csv"]


def git(*args, cwd=None):
    run = subprocess.run(["git"] + list(args), cwd=cwd, text=True, capture_output=True)
    if run.returncode:
        raise SystemExit(f"deploy: git {' '.join(args)}: {run.stderr.strip()}")
    return run.stdout


def main(argv=None):
    check = "--check" in (argv if argv is not None else sys.argv[1:])
    src = os.path.join(ROOT, "_site")
    if not os.path.isdir(src):
        raise SystemExit("deploy: _site is missing; run make site first")
    for name in REQUIRED:
        if not os.path.exists(os.path.join(src, name)):
            raise SystemExit(f"deploy: _site has no {name}; run make site, and check it passed")
    with tempfile.TemporaryDirectory() as tmp:
        clone = os.path.join(tmp, "site")
        git("clone", "--depth", "1", SITE, clone)
        for name in os.listdir(clone):                   # replace the published tree, keep .git
            if name == ".git":
                continue
            path = os.path.join(clone, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        copy = subprocess.run(["rsync", "-a", src + "/", clone + "/"], capture_output=True, text=True)
        if copy.returncode:
            raise SystemExit(f"deploy: rsync failed: {copy.stderr.strip()}")
        open(os.path.join(clone, ".nojekyll"), "w").close()   # the viewer needs no Jekyll pass
        git("add", "-A", cwd=clone)
        changed = git("status", "--porcelain", cwd=clone).strip()
        if not changed:
            print("deploy: the site repository is already current")
            return
        if check:
            print(f"deploy: {len(changed.splitlines())} files would change:")
            print(changed)
            raise SystemExit(1)
        git("commit", "-m", "Publish the built site", cwd=clone)
        git("push", "origin", "HEAD", cwd=clone)
        local = git("rev-parse", "HEAD", cwd=clone).strip()
        seen = git("ls-remote", "origin", "HEAD", cwd=clone).strip()
        remote = seen.split()[0] if seen else ""
        if local != remote:                      # a push that was refused must not read as deployed
            raise SystemExit(f"deploy: the remote is at {remote or 'nothing'}, the build at {local}")
        print(f"deploy: pushed {len(changed.splitlines())} changed files; {PAGE} rebuilds from them")


if __name__ == "__main__":
    main()
