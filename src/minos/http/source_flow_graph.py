"""Geometry and markup of the flow graph on `/zrodla`.

Nodes are fixed-size links placed by site.css in a grid of columns; the edges
are drawn here, one SVG per layout (wide, tablet, phone). Every coordinate
uses the units site.css sizes that grid in: x in thousandths of the graph
width, y in sixteenths of a rem. Each SVG stretches its viewBox over the node
area with `preserveAspectRatio="none"`, so the edges meet the nodes at any
width, and the strokes stay even through `vector-effect: non-scaling-stroke`.
"""

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from minos.domain.source_flow import (
    DATA_UPDATE_NODE,
    PUBLISHERS,
    SERVED_OUTPUTS,
    WATCHERS,
    flow_edges,
    output_node,
    publisher_node,
    watcher_node,
)

type Kind = Literal["publisher", "watcher", "update", "output"]

KIND_NAMES: dict[Kind, str] = {
    "publisher": "Wydawca",
    "watcher": "Obserwator Minos",
    "update": "Minos",
    "output": "Wynik",
}
COLUMN_LABELS = (
    ("publishers", "", "Wydawcy"),
    ("watchers", "Minos: ", "obserwatorzy"),
    ("update", "Minos: ", "aktualizacja"),
)
OUTPUTS_LABEL = "Co z tego korzystasz"
MARKER_TONES = ("base", "bad", "warn")


@dataclass(frozen=True, slots=True)
class GraphNode:
    node_id: str
    kind: Kind
    label: str
    status: str
    state: str
    anchor: str


@dataclass(frozen=True, slots=True)
class GraphEdge:
    source: str
    target: str
    hop: int
    state: str


@dataclass(frozen=True, slots=True)
class Box:
    left: float
    right: float
    top: float
    bottom: float

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def centre(self) -> float:
        return (self.left + self.right) / 2


@dataclass(frozen=True, slots=True)
class Layout:
    name: str
    view_width: int
    height: float
    boxes: dict[str, Box]
    paths: dict[tuple[str, str], str]
    band: Box | None


WIDE_ROW, WIDE_GAP, WIDE_OUTPUT_GAP = 60, 14, 22
WIDE_COLUMNS = {
    "publisher": (0, 245),
    "watcher": (320, 510),
    "update": (555, 775),
    "output": (830, 1000),
}
TABLET_COLUMNS = {"publisher": (0, 320), "watcher": (400, 650), "sink": (710, 1000)}
TABLET_OUTPUT_LEFT, TABLET_TRUNK = 768, 739
TABLET_LABEL = 32
PHONE_ROW, PHONE_GAP = 84, 8
PHONE_COLUMNS = {"publisher": (0, 500), "watcher": (550, 950)}
PHONE_LANE = 975
PHONE_UPDATE = (170, 830)
PHONE_TO_UPDATE, PHONE_TO_OUTPUTS, PHONE_OUTPUT_ROW = 64, 52, 68
PHONE_OUTPUT_GAP = 12.5


def _e(value: object) -> str:
    return html.escape(str(value))


def _n(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def watcher_rows() -> dict[str, tuple[int, int]]:
    """Each watcher's first and last publisher row; its node centres on them."""
    rows: dict[str, tuple[int, int]] = {}
    for index, publisher in enumerate(PUBLISHERS):
        first, last = rows.get(publisher.watcher_id, (index, index - 1))
        if last != index - 1:
            raise ValueError("a watcher's publishers must be adjacent")
        rows[publisher.watcher_id] = (first, index)
    if set(rows) != {watcher.watcher_id for watcher in WATCHERS}:
        raise ValueError("every watcher needs a publisher")
    return rows


def _stack(row: float, gap: float, count: int) -> float:
    return count * row + (count - 1) * gap


def _row_box(
    column: tuple[float, float], row: float, gap: float, first: int, last: int
) -> Box:
    top = first * (row + gap)
    bottom = last * (row + gap) + row
    middle = (top + bottom) / 2
    return Box(column[0], column[1], middle - row / 2, middle + row / 2)


def _columns_boxes(
    columns: Mapping[str, tuple[float, float]], row: float, gap: float
) -> dict[str, Box]:
    boxes = {
        publisher_node(item.publisher_id): _row_box(
            columns["publisher"], row, gap, index, index
        )
        for index, item in enumerate(PUBLISHERS)
    }
    for watcher_id, (first, last) in watcher_rows().items():
        boxes[watcher_node(watcher_id)] = _row_box(
            columns["watcher"], row, gap, first, last
        )
    return boxes


def _curve(start: tuple[float, float], end: tuple[float, float]) -> str:
    (x1, y1), (x2, y2) = start, end
    dx = (x2 - x1) * 0.55
    return (
        f"M{_n(x1)} {_n(y1)} C{_n(x1 + dx)} {_n(y1)} {_n(x2 - dx)} {_n(y2)}"
        + f" {_n(x2)} {_n(y2)}"
    )


def _across(boxes: Mapping[str, Box], source: str, target: str, scale: float) -> str:
    start, end = boxes[source], boxes[target]
    return _curve(
        (start.right * scale, start.middle), ((end.left - 1) * scale, end.middle)
    )


def _wide() -> Layout:
    boxes = _columns_boxes(WIDE_COLUMNS, WIDE_ROW, WIDE_GAP)
    height = _stack(WIDE_ROW, WIDE_GAP, len(PUBLISHERS))
    middle = height / 2
    left, right = WIDE_COLUMNS["update"]
    boxes[DATA_UPDATE_NODE] = Box(
        left, right, middle - WIDE_ROW / 2, middle + WIDE_ROW / 2
    )
    top = middle - _stack(WIDE_ROW, WIDE_OUTPUT_GAP, len(SERVED_OUTPUTS)) / 2
    left, right = WIDE_COLUMNS["output"]
    for index, output in enumerate(SERVED_OUTPUTS):
        y = top + index * (WIDE_ROW + WIDE_OUTPUT_GAP)
        boxes[output_node(output.output_id)] = Box(left, right, y, y + WIDE_ROW)
    paths = {
        (source, target): _across(boxes, source, target, 1)
        for source, target in flow_edges()
    }
    band = Box(
        WIDE_COLUMNS["watcher"][0] - 15,
        WIDE_COLUMNS["update"][1] + 15,
        -8,
        height + 8,
    )
    return Layout("wide", 1000, height, boxes, paths, band)


def _tablet() -> Layout:
    scale = 0.7
    boxes = _columns_boxes(TABLET_COLUMNS, WIDE_ROW, WIDE_GAP)
    sink = WIDE_ROW + TABLET_LABEL + _stack(WIDE_ROW, WIDE_GAP, len(SERVED_OUTPUTS))
    height = max(_stack(WIDE_ROW, WIDE_GAP, len(PUBLISHERS)), sink)
    top = (height - sink) / 2
    left, right = TABLET_COLUMNS["sink"]
    update = Box(left, right, top, top + WIDE_ROW)
    boxes[DATA_UPDATE_NODE] = update
    first = update.bottom + TABLET_LABEL
    for index, output in enumerate(SERVED_OUTPUTS):
        y = first + index * (WIDE_ROW + WIDE_GAP)
        boxes[output_node(output.output_id)] = Box(
            TABLET_OUTPUT_LEFT, right, y, y + WIDE_ROW
        )
    paths: dict[tuple[str, str], str] = {}
    x = TABLET_TRUNK * scale
    end = (TABLET_OUTPUT_LEFT - 1) * scale
    for source, target in flow_edges():
        if source != DATA_UPDATE_NODE:
            paths[source, target] = _across(boxes, source, target, scale)
            continue
        y = boxes[target].middle
        paths[source, target] = (
            f"M{_n(x)} {_n(update.bottom)} V{_n(y - 12)}"
            + f" C{_n(x)} {_n(y - 4)} {_n(x + 4)} {_n(y)} {_n(x + 10)} {_n(y)}"
            + f" L{_n(end)} {_n(y)}"
        )
    return Layout("tablet", 700, height, boxes, paths, None)


def _phone() -> Layout:
    scale = 0.4
    boxes = _columns_boxes(PHONE_COLUMNS, PHONE_ROW, PHONE_GAP)
    nodes = _stack(PHONE_ROW, PHONE_GAP, len(PUBLISHERS))
    update = Box(
        PHONE_UPDATE[0],
        PHONE_UPDATE[1],
        nodes + PHONE_TO_UPDATE,
        nodes + PHONE_TO_UPDATE + WIDE_ROW,
    )
    boxes[DATA_UPDATE_NODE] = update
    count = len(SERVED_OUTPUTS)
    width = (1000 - (count - 1) * PHONE_OUTPUT_GAP) / count
    top = update.bottom + PHONE_TO_OUTPUTS
    for index, output in enumerate(SERVED_OUTPUTS):
        left = index * (width + PHONE_OUTPUT_GAP)
        boxes[output_node(output.output_id)] = Box(
            left, left + width, top, top + PHONE_OUTPUT_ROW
        )
    paths: dict[tuple[str, str], str] = {}
    lane = PHONE_LANE * scale
    for source, target in flow_edges():
        if source.startswith("publisher:"):
            paths[source, target] = _across(boxes, source, target, scale)
        elif target == DATA_UPDATE_NODE:
            start = boxes[source]
            x, y = start.right * scale, start.middle
            bend = nodes + 16
            paths[source, target] = (
                f"M{_n(x)} {_n(y)} L{_n(lane - 4)} {_n(y)}"
                + f" Q{_n(lane)} {_n(y)} {_n(lane)} {_n(y + 6)}"
                + f" L{_n(lane)} {_n(bend)}"
                + f" C{_n(lane)} {_n(bend + 30)} {_n(update.centre * scale)}"
                + f" {_n(update.top - 30)} {_n(update.centre * scale)}"
                + f" {_n(update.top - 1)}"
            )
        else:
            x1, y1 = update.centre * scale, update.bottom
            x2, y2 = boxes[target].centre * scale, boxes[target].top - 1
            dy = (y2 - y1) * 0.55
            paths[source, target] = (
                f"M{_n(x1)} {_n(y1)} C{_n(x1)} {_n(y1 + dy)} {_n(x2)} {_n(y2 - dy)}"
                + f" {_n(x2)} {_n(y2)}"
            )
    height = update.bottom + PHONE_TO_OUTPUTS + PHONE_OUTPUT_ROW
    return Layout("phone", 400, height, boxes, paths, None)


def layouts() -> tuple[Layout, ...]:
    return (_wide(), _tablet(), _phone())


def _node(node: GraphNode) -> str:
    dot = (
        "" if node.state == "static" else '<span class="dot" aria-hidden="true"></span>'
    )
    status_class = "node-status is-path" if node.kind == "output" else "node-status"
    return (
        f'<a class="graph-node" href="#{_e(node.anchor)}" data-node="{_e(node.node_id)}"'
        + f' data-kind="{node.kind}" data-state="{_e(node.state)}">'
        + f'<span class="visually-hidden">{_e(KIND_NAMES[node.kind])}: </span>'
        + f'<span class="node-name">{_e(node.label)}</span>'
        + f'<span class="visually-hidden">, </span><span class="{status_class}">{dot}'
        + f"<span>{_e(node.status)}</span></span>"
        + '<span class="node-ring" aria-hidden="true"></span></a>'
    )


def _marker(layout: str, tone: str) -> str:
    return (
        f'<marker id="flow-arrow-{layout}-{tone}" class="edge-arrow is-{tone}"'
        + ' viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8"'
        + ' markerUnits="userSpaceOnUse" orient="auto">'
        + '<path d="M1.5 1.5L7 4L1.5 6.5"/></marker>'
    )


def _tone(state: str) -> str:
    return {"broken": "bad", "stalled": "warn"}.get(state, "base")


def _edges(layout: Layout, edges: Sequence[GraphEdge]) -> str:
    band = ""
    if layout.band is not None:
        box = layout.band
        band = (
            f'<rect class="band" x="{_n(box.left)}" y="{_n(box.top)}"'
            + f' width="{_n(box.right - box.left)}" height="{_n(box.bottom - box.top)}"'
            + ' rx="14"/>'
        )
    paths = "".join(
        f'<g class="edge" data-from="{_e(edge.source)}" data-to="{_e(edge.target)}"'
        + f' data-hop="{edge.hop}" data-state="{_e(edge.state)}">'
        + f'<path class="edge-base" d="{layout.paths[edge.source, edge.target]}"'
        + f' marker-end="url(#flow-arrow-{layout.name}-{_tone(edge.state)})"/>'
        + f'<path class="edge-flow" d="{layout.paths[edge.source, edge.target]}"/>'
        + f'<path class="edge-comet" d="{layout.paths[edge.source, edge.target]}"/>'
        + "</g>"
        for edge in edges
    )
    return (
        f'<svg class="graph-edges" data-layout="{layout.name}"'
        + f' viewBox="0 0 {layout.view_width} {_n(layout.height)}"'
        + ' preserveAspectRatio="none" aria-hidden="true" focusable="false">'
        + "<defs>"
        + "".join(_marker(layout.name, tone) for tone in MARKER_TONES)
        + "</defs>"
        + band
        + paths
        + "</svg>"
    )


def _list(column: str, nodes: Sequence[GraphNode], rows: Sequence[str]) -> str:
    return (
        f'<ul class="graph-list" data-col="{column}" aria-labelledby="flow-col-{column}">'
        + "".join(
            f"<li{row}>{_node(node)}</li>"
            for node, row in zip(nodes, rows, strict=True)
        )
        + "</ul>"
    )


def _label(column: str, prefix: str, rest: str) -> str:
    lead = f'<span class="col-prefix">{_e(prefix)}</span>' if prefix else ""
    return (
        f'<p class="col-label" id="flow-col-{column}" data-col="{column}">'
        + f'{lead}<span class="col-rest">{_e(rest)}</span></p>'
    )


def render_graph(nodes: Mapping[str, GraphNode], edges: Sequence[GraphEdge]) -> str:
    """The graph: column labels, node lists in reading order, then the edges."""
    publishers = [nodes[publisher_node(item.publisher_id)] for item in PUBLISHERS]
    watchers = [nodes[watcher_node(item.watcher_id)] for item in WATCHERS]
    outputs = [nodes[output_node(item.output_id)] for item in SERVED_OUTPUTS]
    spans = watcher_rows()
    watcher_attributes = [
        f' data-row="{spans[item.watcher_id][0] + 1}"'
        + f' data-span="{spans[item.watcher_id][1] - spans[item.watcher_id][0] + 1}"'
        for item in WATCHERS
    ]
    return (
        '<div class="graph-area"><div class="graph" role="group"'
        + ' aria-label="Przepływ danych od wydawców do Minos">'
        + "".join(_label(*label) for label in COLUMN_LABELS)
        + "".join(_edges(layout, edges) for layout in layouts())
        + _list(
            "publishers",
            publishers,
            [f' data-row="{index + 1}"' for index in range(len(publishers))],
        )
        + _list("watchers", watchers, watcher_attributes)
        + '<div class="graph-sink"><div class="graph-update">'
        + _node(nodes[DATA_UPDATE_NODE])
        + "</div>"
        + _label("outputs", "", OUTPUTS_LABEL)
        + _list("outputs", outputs, ["" for _ in outputs])
        + "</div></div></div>"
    )
