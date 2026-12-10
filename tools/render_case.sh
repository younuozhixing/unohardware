#!/bin/sh
# Render both cases (uno_case: the small one; uno_case_ai: with the accelerator plinth) to STL and PNG
# with OpenSCAD in a local container:
#   docker build -t uno-scad - <<< 'FROM ubuntu:24.04
#   RUN apt-get update && apt-get install -y --no-install-recommends openscad xvfb xauth libgl1-mesa-dri'
set -e
cd "$(dirname "$0")/../case"
docker run --rm -v "$PWD":/case uno-scad sh -c '
  cd /case
  for c in uno_case uno_case_ai; do
    for p in half_a half_b lid fan fan_guard; do
      openscad -q -D "part=\"$p\"" -o ${c}_$p.stl $c.scad
    done
    # a case must not intersect any board or part, with either adapter card: empty results are a pass
    for k in clash clash_uno_adp_gmsl clash_uno_adp_gmsl12; do
      if openscad -D "part=\"$k\"" -o /tmp/$k.stl $c.scad >/tmp/clash.log 2>&1; then
        echo "FAIL: $c $k: the case intersects the boards (see ${c}_$k.stl)"; cp /tmp/$k.stl ${c}_$k.stl; exit 1
      elif grep -q "top level object is empty" /tmp/clash.log; then echo "$c $k: case and boards do not intersect"
      else cat /tmp/clash.log; exit 1; fi
    done
    views="assembly dimensions exploded detail"
    [ $c = uno_case_ai ] && openscad -q -D "part=\"door\"" -o ${c}_door.stl $c.scad
    [ $c = uno_case_ai ] && xvfb-run -a openscad -q -D "part=\"assembly\"" --imgsize=1600,1200 --camera=0,0,0,118,0,34,0 \
        --viewall --autocenter --colorscheme=Tomorrow -o ${c}_underside.png $c.scad      # the door, from below
    [ $c = uno_case ] && views="assembly dimensions open exploded detail"
    for p in $views; do
      xvfb-run -a openscad -q -D "part=\"$p\"" --imgsize=1600,1200 --camera=0,0,0,58,0,34,0 \
        --viewall --autocenter --colorscheme=Tomorrow -o ${c}_$p.png $c.scad
    done
  done'
ls -la uno_case*
