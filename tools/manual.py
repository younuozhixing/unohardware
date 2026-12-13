#!/usr/bin/env python3
"""Build jialichuang/用户手册.pdf from 用户手册.md with pandoc and xelatex.

The tables get explicit column widths (tools/manual_filter.lua) so their cells wrap, and long inline
code breaks with seqsplit; without both, the BOM tables run past the right margin. The fonts are the
ones the manual was drawn with: Songti SC for Chinese, Menlo for code.
"""
import os
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "jialichuang", "用户手册.md")
OUT = os.path.join(ROOT, "jialichuang", "用户手册.pdf")


def main():
    for tool in ("pandoc", "xelatex"):
        if not shutil.which(tool):
            raise SystemExit(f"manual: {tool} is not installed")
    # Built aside and renamed into place: a failed LaTeX run must leave the previous PDF, not a
    # half-written one the pack would then checksum.
    tmp = OUT + ".tmp"
    try:
        subprocess.run([
            "pandoc", SRC, "-t", "pdf", "-o", tmp,      # -t pdf: the .tmp suffix must not choose the writer
            "--pdf-engine=xelatex",
            "--resource-path", os.path.dirname(SRC),
            "--lua-filter", os.path.join(ROOT, "tools", "manual_filter.lua"),
            "--include-in-header", os.path.join(ROOT, "tools", "manual_header.tex"),
            "-V", "geometry:margin=20mm",
            "-V", "fontsize=10pt",
            "-V", "CJKmainfont=Songti SC",
            "-V", "CJKmonofont=Songti SC",
            "-V", "monofont=Menlo",
            "-V", "colorlinks=true",
        ], check=True)
        os.replace(tmp, OUT)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    print(f"manual: wrote {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    main()
