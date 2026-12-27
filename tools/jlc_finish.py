"""Final copper pass on a staged KiCad project, before tuning and release."""
import pcbnew

import kicad


def lasers(board, slug):
    """Expand the router's logical blind span into one filled laser shot per dielectric. A span that
    reaches F.Cu from an inner layer is a blind via; one the router's Specctra import marks buried
    over that same span (capture CFG_WP, 28 Dec) is expanded alike: neither is a valid laser shot."""
    vias = list(board.GetTracks())
    for via in vias:
        if via.Type() != pcbnew.PCB_VIA_T or via.GetViaType() not in (pcbnew.VIATYPE_BLIND, pcbnew.VIATYPE_BURIED):
            continue
        span = list(via.GetLayerSet().CuStack())
        for a, b in zip(span, span[1:]):
            shot = via if b == span[-1] else via.Duplicate().Cast()
            shot.SetViaType(pcbnew.VIATYPE_MICROVIA)
            shot.SetLayerPair(a, b)
            shot.SetDrill(pcbnew.FromMM(kicad.LASER_DRILL[slug]))
            shot.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
            shot.SetCappingMode(pcbnew.CAPPING_MODE_CAPPED)
            if shot is not via:
                board.Add(shot)


def prune(board, held):
    """Peel unused tails and unused laser stages. Never disconnect a branch midway along a track."""
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    if conn.GetUnconnectedCount(False):
        raise ValueError("route must be complete before finishing")
    while True:
        removed = 0
        for item in list(board.GetTracks()):
            if not conn.TestTrackEndpointDangling(item, True):
                continue
            board.Remove(item)
            conn.RecalculateRatsnest()
            if conn.GetUnconnectedCount(False):
                board.Add(item)
                conn.RecalculateRatsnest()
            else:
                held.append(item)  # SWIG: retain detached items as in route._drop
                removed += 1
        if not removed:
            break


def joins(board):
    """Trim a projecting end to its last junction; bridge offset centre lines at full width."""
    conn = board.GetConnectivity()
    for track in list(board.GetTracks()):
        tip = pcbnew.VECTOR2I(0, 0)
        if track.Type() != pcbnew.PCB_TRACE_T or not conn.TestTrackEndpointDangling(track, True, tip):
            continue
        start = tip == track.GetStart()
        base = track.GetEnd() if start else track.GetStart()
        d = tip - base
        choices = []
        for other in conn.GetConnectedTracks(track):
            for end in (other.GetStart(), other.GetEnd()):
                v = end - base
                u = (v.x * d.x + v.y * d.y) / (d.x * d.x + d.y * d.y)
                if not 0 < u < 1:
                    continue
                foot = pcbnew.VECTOR2I(round(base.x + u * d.x), round(base.y + u * d.y))
                gap = (end - foot).EuclideanNorm()
                width = other.Cast().GetWidth(track.GetLayer()) if other.Type() == pcbnew.PCB_VIA_T else other.GetWidth()
                if gap <= (track.GetWidth() + width) / 2:
                    choices.append((gap, -u, foot, end))
        if not choices:
            continue
        gap, _, foot, end = min(choices, key=lambda x: x[:2])
        board.Remove(track)
        (track.SetStart if start else track.SetEnd)(foot)
        board.Add(track)
        if gap > 1:
            link = track.Duplicate().Cast()
            link.SetStart(foot)
            link.SetEnd(end)
            board.Add(link)
        conn.RecalculateRatsnest()


def exposed_drills(board):
    """Through drills crossing a pad mask opening, even when the centre lies between pads."""
    pads = []
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            for layer in (pcbnew.F_Mask, pcbnew.B_Mask):
                if pad.IsOnLayer(layer):
                    shape = pad.GetEffectiveShape(layer)
                    box = shape.BBox()
                    margin = pad.GetSolderMaskExpansion(layer)
                    pads.append((box.GetLeft() - margin, box.GetRight() + margin, shape, margin))
    pads.sort(key=lambda p: p[0])
    for v in board.GetTracks():
        if v.Type() != pcbnew.PCB_VIA_T or v.GetViaType() != pcbnew.VIATYPE_THROUGH:
            continue
        if v.GetFillingMode() == pcbnew.FILLING_MODE_FILLED and v.GetCappingMode() == pcbnew.CAPPING_MODE_CAPPED:
            continue
        pos, radius = v.GetPosition(), v.GetDrillValue() // 2
        for left, right, shape, margin in pads:
            if left > pos.x + radius:
                break
            if right >= pos.x - radius and shape.Collide(pos, radius + margin):
                yield v
                break


def finish(board, slug, held):
    if slug in kicad.LASER_DRILL:
        lasers(board, slug)
    prune(board, held)
    joins(board)
    prune(board, held)
    for via in exposed_drills(board):
        via.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
        via.SetCappingMode(pcbnew.CAPPING_MODE_CAPPED)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    if board.GetConnectivity().GetUnconnectedCount(False):
        raise ValueError("refill disconnected copper")
