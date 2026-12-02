"""
A small flow-chart drawer for the PDF (no Graphviz, no system binaries).

Pipeline: nodes + edges  ->  compute_layout()  ->  DiagramFlowable (ReportLab)

Layout algorithm (a compact Sugiyama-style layered layout):
  1. Edges that close a cycle are separated out; they are drawn as dashed
     "return" arrows around the side (like the invoke()/return arrows in the
     sample notes).
  2. Remaining edges form a DAG; every node gets a layer (longest path).
  3. Edges that span several layers get invisible dummy nodes, so they route
     around the nodes in between instead of through them.
  4. Nodes inside a layer are ordered by the barycentre heuristic to cut
     edge crossings.
  5. Coordinates are assigned, then the whole drawing is scaled down to fit
     the page if needed. If it would become too small to read, plan_diagram()
     returns None and the renderer falls back to a numbered list.
"""

import math
from dataclasses import dataclass

from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus.flowables import Flowable

PAD = 10                 # padding between the frame and the drawing
MAX_HEIGHT = 330         # never taller than this (points) once scaled
MIN_SCALE = 0.62         # below this the text gets too small to read
FONT_SIZE = 8.5
LABEL_SIZE = 7
MAX_LABEL_WIDTH = 96     # wrap node labels at this width (points)

BG = colors.HexColor("#FFF8F1")
FRAME = colors.HexColor("#E7D9CC")
NODE_FILL = colors.HexColor("#FDE8DF")
NODE_STROKE = colors.HexColor("#A33B2E")
INK = colors.HexColor("#3B302C")
EDGE = colors.HexColor("#6B5B53")
BACK_EDGE = colors.HexColor("#A33B2E")
START_FILL = colors.HexColor("#3B302C")
END_FILL = colors.HexColor("#A33B2E")


@dataclass
class Layout:
    width: float
    height: float
    boxes: list        # dicts: x, y, w, h, lines, style
    edges: list        # dicts: points, label, dashed
    node_font: str
    label_font: str


def wrap_label(text: str, font: str, size: float, max_width: float, max_lines: int = 3) -> list[str]:
    lines: list[str] = []
    current = ""

    for word in text.split():
        trial = f"{current} {word}".strip()
        if not current or stringWidth(trial, font, size) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)

    # Hard-split single words that are still too wide.
    result: list[str] = []
    for line in lines:
        while stringWidth(line, font, size) > max_width and len(line) > 4:
            cut = len(line) - 1
            while cut > 2 and stringWidth(line[:cut], font, size) > max_width:
                cut -= 1
            result.append(line[:cut])
            line = line[cut:]
        result.append(line)

    if len(result) > max_lines:
        result = result[:max_lines]
        result[-1] = result[-1][:-1].rstrip() + "..."
    return result or [text[:12]]


def _clip_to_box(cx, cy, half_w, half_h, tx, ty):
    """Point where the line from the box centre towards (tx, ty) leaves the box."""
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    scale_x = half_w / abs(dx) if dx else float("inf")
    scale_y = half_h / abs(dy) if dy else float("inf")
    t = min(scale_x, scale_y)
    return cx + dx * t, cy + dy * t


def compute_layout(nodes, edges, direction, node_font, label_font) -> Layout:
    """
    nodes:     list of label strings
    edges:     list of (source_label, target_label, edge_label_or_None)
    direction: "TB" (top to bottom) or "LR" (left to right)
    """
    n = len(nodes)
    index = {name: i for i, name in enumerate(nodes)}

    # --- clean edge list -------------------------------------------------
    seen = set()
    all_edges = []
    for source, target, label in edges:
        if source in index and target in index and source != target:
            key = (index[source], index[target])
            if key not in seen:
                seen.add(key)
                all_edges.append((key[0], key[1], label))

    adjacency = [[] for _ in range(n)]
    in_degree = [0] * n
    for s, t, _ in all_edges:
        adjacency[s].append(t)
        in_degree[t] += 1

    # --- 1. find edges that close a cycle (back edges) -------------------
    state = [0] * n
    back = set()

    def visit(u):
        state[u] = 1
        for v in adjacency[u]:
            if state[v] == 0:
                visit(v)
            elif state[v] == 1:
                back.add((u, v))
        state[u] = 2

    for root in [i for i in range(n) if in_degree[i] == 0] + list(range(n)):
        if state[root] == 0:
            visit(root)

    forward = [e for e in all_edges if (e[0], e[1]) not in back]
    back_edges = [e for e in all_edges if (e[0], e[1]) in back]

    # --- 2. layers by longest path (Kahn) --------------------------------
    f_adj = [[] for _ in range(n)]
    f_in = [0] * n
    for s, t, _ in forward:
        f_adj[s].append(t)
        f_in[t] += 1

    layer = [0] * n
    queue = [i for i in range(n) if f_in[i] == 0]
    while queue:
        u = queue.pop(0)
        for v in f_adj[u]:
            layer[v] = max(layer[v], layer[u] + 1)
            f_in[v] -= 1
            if f_in[v] == 0:
                queue.append(v)

    # --- 3. dummy nodes for edges that span several layers ---------------
    layer_of = list(layer)
    chain = []          # (a, b) between consecutive layers
    paths = []          # (list of node ids from source to target, label)
    for s, t, label in forward:
        ids = [s]
        for ly in range(layer[s] + 1, layer[t]):
            layer_of.append(ly)
            ids.append(len(layer_of) - 1)
        ids.append(t)
        chain.extend(zip(ids, ids[1:]))
        paths.append((ids, label))

    total = len(layer_of)
    layer_count = max(layer_of) + 1

    layers = [[] for _ in range(layer_count)]
    for i in range(total):
        layers[layer_of[i]].append(i)

    preds = [[] for _ in range(total)]
    succs = [[] for _ in range(total)]
    for a, b in chain:
        succs[a].append(b)
        preds[b].append(a)

    # --- 4. order nodes inside layers (barycentre sweeps) ----------------
    position = {}

    def refresh():
        for members in layers:
            for k, i in enumerate(members):
                position[i] = k

    refresh()
    for _ in range(4):
        for li in range(1, layer_count):
            layers[li].sort(key=lambda i: (
                sum(position[p] for p in preds[i]) / len(preds[i]) if preds[i] else position[i]
            ))
            refresh()
        for li in range(layer_count - 2, -1, -1):
            layers[li].sort(key=lambda i: (
                sum(position[s] for s in succs[i]) / len(succs[i]) if succs[i] else position[i]
            ))
            refresh()

    # --- 5. sizes and coordinates ----------------------------------------
    vertical = direction == "TB"
    wrapped = [wrap_label(name, node_font, FONT_SIZE, MAX_LABEL_WIDTH) for name in nodes]
    text_width = max(stringWidth(line, node_font, FONT_SIZE) for lines in wrapped for line in lines)
    line_height = FONT_SIZE + 2.5
    node_w = max(64.0, min(MAX_LABEL_WIDTH + 18, text_width + 20))
    node_h = max(len(lines) for lines in wrapped) * line_height + 12

    across_size = node_w if vertical else node_h     # extent across the flow
    along_size = node_h if vertical else node_w      # extent along the flow
    gap_along = 36.0 if vertical else 50.0
    gap_across = 20.0 if vertical else 14.0
    dummy_across = 12.0

    def extent_of(members):
        sizes = [across_size if i < n else dummy_across for i in members]
        return sum(sizes) + gap_across * (len(members) - 1)

    max_extent = max(extent_of(members) for members in layers)
    total_along = layer_count * along_size + (layer_count - 1) * gap_along

    across_center = {}
    for members in layers:
        cursor = (max_extent - extent_of(members)) / 2
        for i in members:
            size = across_size if i < n else dummy_across
            across_center[i] = cursor + size / 2
            cursor += size + gap_across

    back_margin = (12 + 10 * len(back_edges) + 6) if back_edges else 0

    centers = {}
    for i in range(total):
        along = layer_of[i] * (along_size + gap_along) + along_size / 2
        if vertical:
            centers[i] = (across_center[i], total_along - along)
        else:
            centers[i] = (along, max_extent - across_center[i])

    width = (max_extent + back_margin) if vertical else total_along
    height = total_along if vertical else (max_extent + back_margin)

    # --- boxes -----------------------------------------------------------
    boxes = []
    for i, name in enumerate(nodes):
        cx, cy = centers[i]
        upper = name.strip().upper()
        style = "start" if upper == "START" else "end" if upper == "END" else "task"
        boxes.append({
            "x": cx - node_w / 2, "y": cy - node_h / 2, "w": node_w, "h": node_h,
            "lines": wrapped[i], "style": style,
        })

    # --- edges -----------------------------------------------------------
    half_w, half_h = node_w / 2, node_h / 2
    drawn = []
    for ids, label in paths:
        points = [centers[i] for i in ids]
        sx, sy = points[0]
        tx, ty = points[-1]
        points[0] = _clip_to_box(sx, sy, half_w, half_h, *points[1])
        points[-1] = _clip_to_box(tx, ty, half_w, half_h, *points[-2])
        drawn.append({"points": points, "label": label, "dashed": False})

    for k, (s, t, label) in enumerate(back_edges):
        sx, sy = centers[s]
        tx, ty = centers[t]
        offset = 12 + 10 * k
        if vertical:
            lane = max_extent + offset
            points = [(sx + half_w, sy), (lane, sy), (lane, ty), (tx + half_w, ty)]
        else:
            lane = max_extent + offset
            points = [(sx, sy + half_h), (sx, lane), (tx, lane), (tx, ty + half_h)]
        drawn.append({"points": points, "label": label, "dashed": True})

    return Layout(width, height, boxes, drawn, node_font, label_font)


class DiagramFlowable(Flowable):
    """Draws a computed Layout inside a light rounded frame."""

    def __init__(self, layout: Layout, scale: float):
        super().__init__()
        self.layout = layout
        self.scale = scale
        self.width = layout.width * scale + 2 * PAD
        self.height = layout.height * scale + 2 * PAD
        self.hAlign = "CENTER"

    def wrap(self, avail_width, avail_height):
        return self.width, self.height

    # -- drawing helpers ---------------------------------------------------

    @staticmethod
    def _arrow_head(c, x1, y1, x2, y2, size=5.0):
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        path = c.beginPath()
        path.moveTo(x2, y2)
        path.lineTo(x2 - ux * size + px * size * 0.5, y2 - uy * size + py * size * 0.5)
        path.lineTo(x2 - ux * size - px * size * 0.5, y2 - uy * size - py * size * 0.5)
        path.close()
        c.drawPath(path, fill=1, stroke=0)

    def _draw_edge(self, c, edge):
        points = edge["points"]
        color = BACK_EDGE if edge["dashed"] else EDGE
        c.setStrokeColor(color)
        c.setFillColor(color)
        c.setLineWidth(1.1)
        c.setDash(3, 2) if edge["dashed"] else c.setDash()

        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            c.line(x1, y1, x2, y2)
        c.setDash()

        (x1, y1), (x2, y2) = points[-2], points[-1]
        self._arrow_head(c, x1, y1, x2, y2)

        label = edge["label"]
        if label:
            # put the label on the longest segment
            segment = max(
                zip(points, points[1:]),
                key=lambda s: math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]),
            )
            mx = (segment[0][0] + segment[1][0]) / 2
            my = (segment[0][1] + segment[1][1]) / 2
            text_w = stringWidth(label, self.layout.label_font, LABEL_SIZE)
            c.setFillColor(BG)
            c.rect(mx - text_w / 2 - 2, my - LABEL_SIZE / 2 - 1, text_w + 4, LABEL_SIZE + 3, fill=1, stroke=0)
            c.setFillColor(color)
            c.setFont(self.layout.label_font, LABEL_SIZE)
            c.drawCentredString(mx, my - LABEL_SIZE * 0.3, label)

    def _draw_box(self, c, box):
        style = box["style"]
        fill = {"start": START_FILL, "end": END_FILL}.get(style, NODE_FILL)
        stroke = {"start": START_FILL, "end": END_FILL}.get(style, NODE_STROKE)
        text_color = colors.white if style in ("start", "end") else INK

        c.setFillColor(fill)
        c.setStrokeColor(stroke)
        c.setLineWidth(1)
        radius = box["h"] / 2 if style in ("start", "end") else 6
        c.roundRect(box["x"], box["y"], box["w"], box["h"], radius, fill=1, stroke=1)

        c.setFillColor(text_color)
        c.setFont(self.layout.node_font, FONT_SIZE)
        lines = box["lines"]
        line_height = FONT_SIZE + 2.5
        cx = box["x"] + box["w"] / 2
        top = box["y"] + box["h"] / 2 + len(lines) * line_height / 2
        for k, line in enumerate(lines):
            c.drawCentredString(cx, top - (k + 0.5) * line_height - FONT_SIZE * 0.3, line)

    def draw(self):
        c = self.canv
        c.saveState()

        c.setFillColor(BG)
        c.setStrokeColor(FRAME)
        c.setLineWidth(0.8)
        c.roundRect(0, 0, self.width, self.height, 8, fill=1, stroke=1)

        c.translate(PAD, PAD)
        c.scale(self.scale, self.scale)

        for edge in self.layout.edges:
            self._draw_edge(c, edge)
        for box in self.layout.boxes:
            self._draw_box(c, box)

        c.restoreState()


def plan_diagram(nodes, edges, direction, avail_width, node_font, label_font):
    """
    Build a DiagramFlowable that fits the page, trying both directions and
    keeping the requested one unless the other is clearly more readable.
    Returns None when even the best layout would be too small to read.
    """
    other = "LR" if direction == "TB" else "TB"
    candidates = []

    for d in (direction, other):
        layout = compute_layout(nodes, edges, d, node_font, label_font)
        scale = min(
            1.0,
            (avail_width - 2 * PAD) / layout.width,
            (MAX_HEIGHT - 2 * PAD) / layout.height,
        )
        candidates.append((layout, scale))

    (preferred, pref_scale), (alternative, alt_scale) = candidates
    if pref_scale < 0.78 and alt_scale > pref_scale * 1.15:
        layout, scale = alternative, alt_scale
    else:
        layout, scale = preferred, pref_scale

    if scale < MIN_SCALE:
        return None
    return DiagramFlowable(layout, scale)
