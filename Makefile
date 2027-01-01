# UNO hardware: one entry point for everything that is generated.
KIPY := /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
PORT ?= 8137
BOARDS ?= uno_adp_gmsl uno_adp_gmsl12 uno_adp_hdmi uno_capture uno_compute uno_som

.PHONY: help all boards route tune si release packs manifest lcsc lceda cosim gmsl-test dts rtl-units models case mech drivers drivers-docker drivers-mainline rtl example lint test check check-native site serve pages clean distclean
all: boards case

help:          ## list the targets and what they do
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

boards:        ## KiCad projects, BOMs, netlists, placement files, fabrication files, viewer, case source
	$(KIPY) -B tools/gen.py

route:         ## autoroute the generated boards into routed/ (Freerouting 1.9.0 in the uno-route image; ROUTE_ROUTER=2.6.0 for the native build, see tools/images.sh)
	$(KIPY) -B tools/route.py

tune:          ## match the differential pairs of the routed boards; results in routed/pairs.csv
	$(KIPY) -B tools/tune_pairs.py

release: si    ## gate the routed boards for fabrication (routing, rule check, pairs, DFM, no FAIL in fresh SI audit); writes fab/release/<board>/ or refuses
	$(KIPY) -B tools/fab_release.py

packs: release  ## copy each released board's gerbers, SMT BOM and placement file into jialichuang/<board>/
	set -e; for b in $(BOARDS); do \
	  cp fab/release/$$b/$${b}_gerbers.zip fab/release/$$b/$${b}_JLC_BOM.csv fab/release/$$b/$${b}_JLC_CPL.csv jialichuang/$$b/; \
	  cp fab/release/$$b/README.md jialichuang/$$b/$${b}_工艺说明.md; \
	done
	python3 tools/packs.py

manifest:      ## rebuild the manifest, checksums and jialichuang.zip handoff from the files present
	python3 tools/packs.py

manual:        ## rebuild the 嘉立创 manual PDF from 用户手册.md (needs pandoc and xelatex)
	python3 tools/manual.py

lcsc:          ## re-read stock and library type of every BOM line from 嘉立创's parts library into tools/lcsc.csv (needs the network); then make boards
	python3 -B tools/lcsc.py

lceda:         ## import the routed boards into 嘉立创EDA 专业版 and run its rule check on them (the editor must be running, offline); writes lceda_report.md
	$(KIPY) -B tools/lceda_check.py $(BOARDS)

models:        ## 3D models of the boards and the case for the viewer, into viewer/3d/ (not kept in git)
	$(KIPY) -B tools/models3d.py

layout:        ## copper, silkscreen and outline geometry of the routed boards for the layout viewer, into viewer/layout/ (kept in git)
	$(KIPY) -B tools/layout.py

case: boards   ## STL files, STEP for the shop and renders of the case (needs the uno-scad container image)
	tools/render_case.sh
	$(KIPY) -B tools/case_step.py

mech:          ## board STEP and outline DXF/DWG, case STEP and DXF/DWG outlines into mechanical/ (DXF: uno-scad image; DWG: dxf2dwg)
	$(KIPY) -B tools/mech.py

drivers:       ## compile the Linux modules against the kernel headers in KDIR
	$(MAKE) -C src

drivers-docker: ## compile the modules in the uno-kbuild22 image against its own 5.15 headers, W=1
	docker run --rm -v $(CURDIR):/w -w /w uno-kbuild22 sh -c 'rm -rf /tmp/src && cp -r src /tmp/src && make -C /tmp/src KDIR=$$(ls -d /usr/src/linux-headers-*-generic | head -1) W=1'

drivers-mainline: ## compile the modules in the uno-kbuild70 image against mainline Linux 7.0 headers, W=1 and sparse
	docker run --rm -v $(CURDIR):/w -w /w uno-kbuild70 sh -c 'rm -rf /tmp/src && cp -r src /tmp/src && make -C /tmp/src KDIR=/usr/src/linux-7.0 W=1 C=1 CHECK=sparse'

rtl:           ## simulate the FPGA logic against its testbench (needs the uno-rtl container image: uno-scad + iverilog)
	docker run --rm -v $(CURDIR)/rtl:/rtl:ro uno-rtl sh -c 'cd /rtl && iverilog -g2012 -Wall -o /tmp/tb uno_top_tb.v uno_top.v uno_spi.v uno_core.v uno_uart_rx.v uno_uart_tx.v uno_can_rx.v uno_can_tx.v uno_sensor_spi.v && vvp -n /tmp/tb' | tee /dev/stderr | grep -q '^PASS'

rtl-units:     ## simulate the RTL blocks on their own testbenches (CAN receiver, CAN transmitter, sensor SPI master)
	docker run --rm -v $(CURDIR)/rtl:/rtl:ro uno-rtl sh -c 'cd /rtl && \
	  iverilog -g2012 -Wall -o /tmp/can uno_can_rx_tb.v uno_can_rx.v && vvp -n /tmp/can | tee /dev/stderr | grep -q "^PASS" && \
	  iverilog -g2012 -Wall -o /tmp/cantx uno_can_tx_tb.v uno_can_tx.v uno_can_rx.v && vvp -n /tmp/cantx | tee /dev/stderr | grep -q "^PASS" && \
	  iverilog -g2012 -Wall -o /tmp/spi uno_sensor_spi_tb.v uno_sensor_spi.v && vvp -n /tmp/spi | tee /dev/stderr | grep -q "^PASS" && \
	  iverilog -g2012 -Wall -o /tmp/txguard uno_uart_tx_guard_tb.v uno_uart_tx.v && vvp -n /tmp/txguard | tee /dev/stderr | grep -q "^PASS"'

cosim:         ## run the unmodified Linux driver against the FPGA logic in the simulator (uno-kbuild22 + uno-rtl images)
	cosim/run.sh records.bin | tee /dev/stderr | grep -q '^PASS'

dts:           ## compile the device-tree overlay of the box (src/dts/unobox.dtso) with the image's headers' dtc; syntax only
	docker run --rm -v $(CURDIR)/src/dts:/d:ro uno-kbuild22 sh -c 'H=$$(ls -d /usr/src/linux-headers-* | grep -v generic | head -1); \
	  cpp -nostdinc -undef -x assembler-with-cpp -I $$H/include /d/unobox.dtso | $$H-generic/scripts/dtc/dtc -@ -I dts -O dtb -o /tmp/unobox.dtbo - && echo "PASS: overlay compiles"' | tee /dev/stderr | grep -q '^PASS'

gmsl-test:     ## run the unmodified camera-card drivers (deserializer, power protector) against models of their chips
	cosim/gmsl/run.sh

si:            ## audit impedance, coupling, return path, vias and supply copper of the routed boards; writes si_report.md and routed/si.csv (read-only; make release refuses a board with a FAIL)
	$(KIPY) -B tools/si_audit.py

lint:          ## Python style and unused code
	flake8 tools/ tests/ examples/

AI_PY ?= python3
example:       ## run a GPU network (tinygrad) and an NPU network together; needs examples/requirements.txt
	$(AI_PY) examples/dual_infer.py

test:          ## unit tests of the generator and its checks (pytest, with KiCad's Python)
	$(KIPY) -B -m pytest -c pytest.ini --rootdir=$(CURDIR) --confcutdir=$(CURDIR)

check-native:  ## everything that needs no container: style, design checks, tests, camera-driver tests
	$(MAKE) lint boards test gmsl-test

check: lint boards test rtl rtl-units cosim gmsl-test dts drivers-docker drivers-mainline case   ## everything: style, design checks, tests, kernel modules, case clash checks

site: models layout   ## static copy of the viewer and the pictures it shows, in _site/, for any web host
	rm -rf _site && mkdir -p _site
	rsync -a --prune-empty-dirs --exclude='.*/' --include='*/' --include='viewer/index.html' --include='viewer/index.zh.html' --include='viewer/unoai-store.js' --include='viewer/3d/*.js' --include='viewer/layout/*.js' --include='case/*.png' --include='routed/*.png' \
	  --include='routed/status.csv' --include='routed/pairs.csv' --include='*/kicad/*.png' --include='flyer/*.pdf' \
	  --include='*/kicad/*_schematic.pdf' --include='*/kicad/sch/*.svg' --include='*/kicad/*.kicad_sch' \
	  --include='量产差距清单.md' --include='首件打样方案.md' --include='EMC预测试计划.md' --include='docs/en/*.md' \
	  --include='jialichuang/*.pdf' --include='jialichuang/*.md' --include='jialichuang/*/*.md' --include='jialichuang/*/*.csv' \
	  --include='jialichuang/*.csv' --include='jialichuang/SHA256SUMS' --include='jialichuang/*/*.zip' \
	  --include='fab/release/*/*.md' --include='fab/release/*/*.json' \
	  --include='mechanical/*' --include='router/*.dsn' --include='case/*.stl' --include='case/*.scad' --include='case/*.step' --include='case/README.md' \
	  --include='*/kicad/*.kicad_pcb' --include='*/kicad/*.kicad_pro' --include='*/kicad/*.kicad_dru' \
	  --include='*/*_bom.csv' --include='*/*_nets.csv' --include='*/*_pos.csv' --include='*/*_JLC_BOM.csv' --include='*/*_JLC_CPL.csv' \
	  --include='routed/*.kicad_pcb' --include='routed/*.kicad_pro' --include='routed/*.kicad_dru' --include='routed/*.drc.json' --include='routed/si.csv' \
	  --include='/README.md' --include='/status.csv' --include='/open_pins.csv' --include='/vendors.csv' --include='/cost.csv' \
	  --include='/lcsc_parts.csv' --include='/lcsc_parts.md' --include='/si_report.md' --include='/bom_analysis.md' \
	  --include='/open_pin_policy.csv' \
	  --include='/audit.md' --include='/sim_report.md' --include='/lceda_report.md' \
	  --include='flyer/*.pdf' --exclude='*' --exclude='_site' ./ _site/
	printf '<meta http-equiv="refresh" content="0; url=viewer/">' > _site/index.html
	touch _site/.nojekyll
	printf 'User-agent: *\nAllow: /\n' > _site/robots.txt

serve:         ## local viewer at http://127.0.0.1:$(PORT)/viewer/
	python3 -m http.server $(PORT) --bind 127.0.0.1

pages: site    ## publish _site to the gh-pages branch (https://younuozhixing.github.io/unohardware/)
	@set -eu; \
	w=$$(mktemp -d)/wt; \
	git worktree add -q --detach "$$w"; \
	trap 'git worktree remove --force "$$w" >/dev/null 2>&1 || true; rm -rf "$$(dirname "$$w")"' EXIT; \
	git -C "$$w" checkout -q --orphan publish-$$$$; \
	git -C "$$w" rm -rfq .; \
	rsync -a _site/ "$$w"/; \
	git -C "$$w" add -A; \
	git -C "$$w" commit -qm "Publish _site at $$(date -u +%Y-%m-%dT%H:%M:%SZ)"; \
	git -C "$$w" push -fq origin HEAD:refs/heads/gh-pages; \
	echo "published: https://younuozhixing.github.io/unohardware/"


clean:          ## remove output that regenerates: modules, the site copy, 3D models, caches
	$(MAKE) -C src clean
	rm -rf _site viewer/3d .pytest_cache
	find . -type d -name __pycache__ -prune -exec rm -rf -- {} +

distclean: clean  ## also drop the fabrication releases (make release writes them again)
	rm -rf fab/release
