# UNO hardware: one entry point for everything that is generated.
KIPY := /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
PORT ?= 8137

.PHONY: all boards route case drivers lint test check site serve clean
all: boards case

boards:        ## KiCad projects, BOMs, netlists, placement files, fabrication files, viewer, case source
	$(KIPY) -B tools/gen.py

route:         ## autoroute the generated boards into routed/ (needs the uno-route image and the Freerouting jar)
	$(KIPY) -B tools/route.py

case: boards   ## STL files and renders of the case (needs the uno-scad container image)
	tools/render_case.sh

drivers:       ## compile the Linux modules against the kernel headers in KDIR
	$(MAKE) -C src

lint:          ## Python style and unused code
	flake8 tools/ tests/

test:          ## unit tests of the generator and its checks (pytest, with KiCad's Python)
	$(KIPY) -B -m pytest -c pytest.ini --rootdir=$(CURDIR) --confcutdir=$(CURDIR)

check: lint boards test case   ## everything: style, design checks, tests, case clash checks

site:          ## static copy of the viewer and the pictures it shows, in _site/, for any web host
	rm -rf _site && mkdir -p _site
	rsync -a --prune-empty-dirs --include='*/' --include='viewer/index.html' --include='case/*.png' --include='routed/*.png' \
	  --include='routed/status.csv' --include='*/kicad/*.png' --exclude='*' --exclude='_site' ./ _site/
	printf '<meta http-equiv="refresh" content="0; url=viewer/">' > _site/index.html

serve:         ## local viewer at http://127.0.0.1:$(PORT)/viewer/
	python3 -m http.server $(PORT) --bind 127.0.0.1

clean:
	$(MAKE) -C src clean
