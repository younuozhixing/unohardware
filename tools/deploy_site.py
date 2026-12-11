#!/usr/bin/env python3
"""Publish the built site (`make site`, in _site/) to the public repository GitHub Pages serves.

The source repository is private and its plan has no Pages; the public site repository holds only what
`make site` writes (viewer, 3D models, renders, manual, order packs), so the design sources stay
private. Push with git's own authentication; SITE_REPO names another repository.
"""
import os
import shutil
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.environ.get("SITE_REPO", "ssh://git@ssh.github.com:443/unomove/unohardware-site.git")


def git(*args, cwd=None):
    run = subprocess.run(["git"] + list(args), cwd=cwd, text=True, capture_output=True)
    if run.returncode:
        raise SystemExit(f"deploy: git {' '.join(args)}: {run.stderr.strip()}")
    return run.stdout


def main():
    src = os.path.join(ROOT, "_site")
    if not os.path.isdir(src):
        raise SystemExit("deploy: _site is missing; run make site first")
    with tempfile.TemporaryDirectory() as tmp:
        clone = os.path.join(tmp, "site")
        git("clone", "--depth", "1", SITE, clone)
        for name in os.listdir(clone):                   # replace the published tree, keep .git
            if name == ".git":
                continue
            path = os.path.join(clone, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        subprocess.run(["rsync", "-a", src + "/", clone + "/"], check=True)
        open(os.path.join(clone, ".nojekyll"), "w").close()   # the viewer needs no Jekyll pass
        git("add", "-A", cwd=clone)
        changed = git("status", "--porcelain", cwd=clone).strip()
        if not changed:
            print("deploy: the site repository is already current")
            return
        git("commit", "-m", "Publish the built site", cwd=clone)
        git("push", "origin", "HEAD", cwd=clone)
        print(f"deploy: pushed {len(changed.splitlines())} changed files to {SITE}")


if __name__ == "__main__":
    main()
