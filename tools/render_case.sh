#!/bin/sh
# Render the case to STL and PNG with OpenSCAD in a local container:
#   docker build -t uno-scad - <<< 'FROM ubuntu:24.04
#   RUN apt-get update && apt-get install -y --no-install-recommends openscad xvfb xauth libgl1-mesa-dri'
set -e
cd "$(dirname "$0")/../case"
docker run --rm -v "$PWD":/case uno-scad sh -c '
  cd /case
  for p in half_a half_b lid; do
    openscad -q -D "part=\"$p\"" -o uno_case_$p.stl uno_case.scad
  done
  # the case must not intersect any board or part: an empty result is a pass
  if openscad -D "part=\"clash\"" -o /tmp/clash.stl uno_case.scad >/tmp/clash.log 2>&1; then
    echo "FAIL: the case intersects the boards (see clash.stl)"; cp /tmp/clash.stl clash.stl; exit 1
  elif grep -q "top level object is empty" /tmp/clash.log; then echo "clash check: case and boards do not intersect"
  else cat /tmp/clash.log; exit 1; fi
  for p in assembly dimensions open exploded; do
    xvfb-run -a openscad -q -D "part=\"$p\"" --imgsize=1600,1200 --camera=0,0,0,58,0,34,0 \
      --viewall --autocenter --colorscheme=Tomorrow -o uno_case_$p.png uno_case.scad
  done'
ls -la uno_case_*
