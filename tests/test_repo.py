"""The repository stays clean: no generated or scratch file is tracked, the ignore list covers what
the tools write, the clean target removes output that regenerates, and no blob is accidentally huge."""
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")

# Anything the tools or an editor leave behind: build output, caches, and the router's trial boards.
SCRATCH = [
    r"(^|/)__pycache__/", r"(^|/)\.pytest_cache/", r"^_site/", r"^viewer/3d/", r"^fab/",
    r"^daemon/target/", r"^lceda/", r"(^|/)\.DS_Store$", r"\.py[co]$", r"\.orig$", r"\.rej$",
    r"\.bak$", r"\.swp$", r"\.tmp$", r"^routed/[^/]+\.d3via$", r"^routed/[^/]+\.try$",
    r"^routed/[^/]+\.keep$", r"^routed/[^/]+\.pre-run$", r"^routed/[^/]+\.lay\.",
    r"^routed/[^/]+\.(ses|log)$", r"^router/[^/]+\.router/",
]


def tracked():
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p.decode() for p in out.split(b"\0") if p]


def test_no_generated_or_scratch_file_is_tracked():
    bad = [p for p in tracked() for pat in SCRATCH if re.search(pat, p)]
    assert bad == [], bad


def test_gitignore_covers_what_the_tools_write():
    text = open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read()
    for pat in ("_site/", "viewer/3d/", "fab/", "routed/*.lay.*", "routed/*.d3via", "routed/*.try", "src/**/*.o"):
        assert pat in text, pat


def test_clean_removes_the_generated_output():
    text = open(os.path.join(ROOT, "Makefile"), encoding="utf-8").read()
    body = text.split("\nclean:", 1)[1].split("\n\n", 1)[0]
    for what in ("_site", "viewer/3d", "__pycache__"):
        assert what in body, what


def test_the_order_pack_holds_only_the_current_release():
    """jialichuang/ is what is sent to 嘉立创: one folder per board with its four current files, a
    manifest that matches them, and nothing older beside them."""
    import csv
    import hashlib
    root = os.path.join(ROOT, "jialichuang")
    slugs = ("uno_capture", "uno_compute", "uno_som", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12")
    wanted = set(slugs) | {"用户手册.md", "用户手册.pdf", "发布说明.md", "logo.png", "MANIFEST.csv", "SHA256SUMS"}
    assert set(os.listdir(root)) == wanted, sorted(os.listdir(root))
    order = set()
    for slug in slugs:
        pack = os.path.join(root, slug)
        want = {f"{slug}_gerbers.zip", f"{slug}_JLC_BOM.csv", f"{slug}_JLC_CPL.csv", f"{slug}_工艺说明.md"}
        assert set(os.listdir(pack)) == want, (slug, sorted(os.listdir(pack)))
        order |= {f"{slug}/{f}" for f in want}
    order |= {"用户手册.md", "用户手册.pdf", "发布说明.md"}
    rows = list(csv.DictReader(open(os.path.join(root, "MANIFEST.csv"), encoding="utf-8")))
    assert {r["path"] for r in rows} == order
    sums = {}
    for line in open(os.path.join(root, "SHA256SUMS"), encoding="utf-8"):
        sha, path = line.rstrip("\n").split("  ", 1)
        sums[path] = sha
    assert set(sums) == order
    for r in rows:
        with open(os.path.join(root, r["path"]), "rb") as f:
            blob = f.read()
        assert int(r["bytes"]) == len(blob) and r["sha256"] == hashlib.sha256(blob).hexdigest(), r["path"]
        assert sums[r["path"]] == r["sha256"], r["path"]


def test_the_manual_is_a_pdf():
    """The manual goes to the buyer as a PDF and is rebuilt by pandoc; an output name the writer
    does not recognise once produced an HTML file under the .pdf name."""
    with open(os.path.join(ROOT, "jialichuang", "用户手册.pdf"), "rb") as f:
        assert f.read(5) == b"%PDF-"


def test_make_help_lists_the_targets():
    run = subprocess.run(["make", "-C", ROOT, "help"], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    for target in ("boards", "release", "test", "clean", "distclean"):
        assert target in run.stdout, target


def test_the_manifest_refuses_a_pack_missing_a_file(tmp_path, monkeypatch):
    """`make manifest` must not sign off an incomplete pack: the buyer checks each upload against it,
    and a missing line is exactly the kind of gap it exists to catch."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import packs                                                  # noqa: E402
    monkeypatch.setattr(packs, "PACK", str(tmp_path))
    with pytest.raises(SystemExit):
        packs.pack_files()


def test_packs_refuse_stale_stock_but_allow_customer_supplied_rows(tmp_path, monkeypatch):
    """An SMT handoff cannot silently use an old stock read; consigned parts have no stock date."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import packs                                                  # noqa: E402
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    (tool_dir / "lcsc.csv").write_text(
        "part,mpn,lcsc,library,stock,date,supply,note\n"
        "stocked,Maker,C1,Basic,1,2020-01-01,stock,\n"
        "consigned,Maker,,, , ,consign,buy elsewhere\n")
    monkeypatch.setattr(packs, "__file__", str(tool_dir / "packs.py"))
    with pytest.raises(SystemExit, match="stock snapshot is stale"):
        packs.check_stock_freshness()


def test_the_module_clean_does_not_need_a_kernel_tree():
    """Cleaning a checkout must not need kernel headers: `make` forwards to KDIR, and a laptop with
    none used to stop `make clean` before it removed anything."""
    run = subprocess.run(["make", "-C", os.path.join(ROOT, "src"), "clean", "KDIR=/nonexistent"],
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_no_tracked_file_is_oversized():
    big = []
    for p in tracked():
        full = os.path.join(ROOT, p)
        if os.path.exists(full) and os.path.getsize(full) > 8 * 1024 * 1024:
            big.append((p, os.path.getsize(full)))
    assert big == [], big
