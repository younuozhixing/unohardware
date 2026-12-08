# Not for order

The gerbers, BOM and placement file in this folder are from the 6 December route of
`uno_adp_gmsl12`. That route does not match the current board (`routed/uno_adp_gmsl12.kicad_pcb`,
re-routed 9 December at 60 x 24 mm): the copper, the placement and the drill data have all changed
since. Do not order from these files.

The current board has 3 unconnected nets and is refused by `make release`, so there is no
order-ready pack for it yet. See `../uno_adp_gmsl12_工艺说明.md` for the remaining connections and
the hand-finish list.
