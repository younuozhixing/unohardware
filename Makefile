# UNO hardware: one entry point for everything that is generated.
KIPY := /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
PORT ?= 8137

.PHONY: all boards case drivers lint serve clean
all: boards case

boards:        ## KiCad projects, BOMs, netlists, placement files, viewer, case source
	$(KIPY) -B tools/gen.py

case: boards   ## STL files and renders of the case (needs the uno-scad container image)
	tools/render_case.sh

drivers:       ## compile the Linux modules against the kernel headers in KDIR
	$(MAKE) -C src

lint:          ## Python style and unused code
	flake8 tools/

serve:         ## local viewer at http://127.0.0.1:$(PORT)/viewer/
	python3 -m http.server $(PORT) --bind 127.0.0.1

clean:
	$(MAKE) -C src clean
