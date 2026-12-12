#!/bin/sh
# Claude Code statusline for this repository.
# Claude Code passes the session as JSON on stdin; the line printed goes to the UI footer:
#   <project>  <branch>[±]  <routed boards>  <model>
set -u

input=$(cat 2>/dev/null) || input=

json() { printf '%s' "$input" | jq -r "$1 // empty" 2>/dev/null || true; }

dir=$(json '.workspace.current_dir')
[ -n "${dir:-}" ] || dir=$(json '.cwd')
cd "${dir:-.}" 2>/dev/null || true

name=${PWD##*/}
line=$name

branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null) || branch=
if [ -n "${branch:-}" ]; then
    dirty=
    if [ -n "$(git status --porcelain -uno 2>/dev/null | head -1)" ]; then
        dirty='±'
    fi
    line="$line  $branch$dirty"
fi

# Boards whose route is complete, from the router's own table (routed/status.csv).
if [ -f routed/status.csv ]; then
    total=$(($(wc -l < routed/status.csv) - 1))
    routed=$(awk -F, 'NR > 1 && $2 == "yes"' routed/status.csv | wc -l | tr -d ' ')
    line="$line  $routed/$total routed"
fi

model=$(json '.model.display_name')
[ -n "${model:-}" ] || model=$(json '.model.id')
[ -n "${model:-}" ] && line="$line  $model"

printf '%s\n' "$line"
