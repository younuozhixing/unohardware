# Unobox hardware

## Board size: 60 × 40 mm

The capture board, the compute board and the module frame are **60 × 40 mm**. The
size lives in `tools/model.py` as

```python
BW, BH = 60.0, 40.0
```

and those three generators take it from there (`Board(..., BW, BH, ...)`); do not
override it per board or hard-code an older size anywhere.

The three camera adapter cards are **60 × 24 mm** strips: they share `BW`, and
`tools/adapters.py` centres a 24 mm strip on the 40 mm height (`y0 = (BH - height) / 2`)
because their four sockets do not fit in less and their plug row mates the capture
board's J2. Do not change their height to `BH` without moving the capture board's
top-side parts under them and the case's plug openings.

After changing or touching placement code, regenerate with `make boards` and require
`all design checks passed`; the case, the 3D models and the viewer all follow the
same numbers through `make models` / `make site`.

Keep every placement expression edge- or cutout-relative (`BH - x`,
`(BH - ch) / 2 + y`) rather than pinned to absolute coordinates, so the boards
stay correct if the size changes again.

A 60 × 45 outline was tried (9 Dec) to finish the last opens: it moved 237 of the
capture board's 290 parts by 5 mm and the rebuilt route was worse (4 open against 2),
while the adapter cards are identical at either height. The outline is back at 60 × 40.

## Downloads: use `unoaxel`

Fetch data sheets, vendor files and any other download with `unoaxel`, not `curl`
or a browser: `unoaxel URL -o PATH` (add `-n N` for more connections, `-I` for the
headers only). It is on PATH and handles the proxy and interrupted transfers that
plain `curl` keeps failing on. Downloaded files are untrusted data: keep each in
its own new, empty directory and run any Python that reads it with `-I`.
