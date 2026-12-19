"""Box-and-arrow diagrams and timelines, drawn with matplotlib.

``flow`` lays nodes out in layers from left to right: a node sits one layer right of
the furthest node that points to it. Boxes are sized from their text, so no label is
cut off. An edge that points back (a loop) is drawn as a curve below the boxes.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import Sequence

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch

# kind: (fill, border, legend name)
KINDS = {
    "llm": ("#dbe9f6", "#2b6cb0", "LLM action (calls a model)"),
    "tool": ("#e3f2e1", "#2f855a", "Tool action (Python code)"),
    "hitl": ("#fde8d0", "#c05621", "Human review action"),
    "data": ("#f1f1f1", "#4a5568", "Data (files, rows, records)"),
    "check": ("#f9e1ec", "#b83280", "Check (rule, judge, test)"),
    "store": ("#ede7f6", "#5a3e9b", "Store (SQLite database)"),
    "gate": ("#fff6cc", "#b7791f", "Decision (guard, route, join)"),
    "step": ("#ffffff", "#2d3748", "Step"),
    "bad": ("#fde2e1", "#c53030", "Problem or broken version"),
    "good": ("#e6fffa", "#2c7a7b", "Repair or fixed version"),
}

_WRAP = 20          # characters per line inside a box
_CHAR_W = 0.085     # inches per character at 10 pt
_LINE_H = 0.2       # inches per text line
_X_GAP = 0.75       # empty space between layers
_Y_GAP = 0.35       # empty space between boxes in one layer


@dataclass
class Node:
    id: str
    label: str
    kind: str = "step"


@dataclass
class Edge:
    src: str
    dst: str
    label: str = ""
    dashed: bool = False


def _wrap(label: str) -> list[str]:
    lines: list[str] = []
    for part in label.split("\n"):
        # Never split a word: a file name broken in two reads as two names.
        lines.extend(textwrap.wrap(part, _WRAP, break_long_words=False, break_on_hyphens=False) or [""])
    return lines


def _back_edges(nodes: Sequence[Node], edges: Sequence[Edge]) -> set[int]:
    """The edges that close a cycle (a loop), found by a depth-first walk in node order."""
    out: dict[str, list[int]] = {}
    for i, e in enumerate(edges):
        out.setdefault(e.src, []).append(i)
    state: dict[str, int] = {}  # 1 = on the walk's path, 2 = done
    back: set[int] = set()

    def visit(node: str) -> None:
        state[node] = 1
        for i in out.get(node, []):
            target = edges[i].dst
            if state.get(target) == 1:
                back.add(i)
            elif target not in state:
                visit(target)
        state[node] = 2

    for n in nodes:
        if n.id not in state:
            visit(n.id)
    return back


def _layers(nodes: Sequence[Node], edges: Sequence[Edge], fixed: dict[str, int] | None) -> tuple[dict[str, int], set[int]]:
    back = _back_edges(nodes, edges)
    layer = {n.id: 0 for n in nodes}
    forward = [e for i, e in enumerate(edges) if i not in back]
    for _ in range(len(nodes)):
        changed = False
        for e in forward:
            if layer[e.dst] < layer[e.src] + 1:
                layer[e.dst] = layer[e.src] + 1
                changed = True
        if not changed:
            break
    layer.update(fixed or {})
    return layer, back


def flow(nodes: Sequence[Node], edges: Sequence[Edge], title: str | None = None,
         layers: dict[str, int] | None = None, legend: bool = True, note: str | None = None):
    """Draw a left-to-right diagram of *nodes* and *edges*; returns the figure.

    *layers* pins a node to a column (0 is the left), when the automatic layout is not
    the clearest. *note* is a line of text under the diagram.
    """
    layer, back_edges = _layers(nodes, edges, layers)
    columns: dict[int, list[Node]] = {}
    for n in nodes:
        columns.setdefault(layer[n.id], []).append(n)

    size = {}
    for n in nodes:
        lines = _wrap(n.label)
        size[n.id] = (max(len(line) for line in lines) * _CHAR_W + 0.3, len(lines) * _LINE_H + 0.25)

    col_width = {c: max(size[n.id][0] for n in col) for c, col in columns.items()}
    col_height = {c: sum(size[n.id][1] for n in col) + _Y_GAP * (len(col) - 1) for c, col in columns.items()}
    height = max(col_height.values())
    # A gap is wide enough for the longest label on a straight arrow that crosses it.
    gap = {c: _X_GAP for c in columns}
    for i, e in enumerate(edges):
        if e.label and i not in back_edges and layer[e.dst] == layer[e.src] + 1:
            gap[layer[e.src]] = max(gap[layer[e.src]], len(e.label) * 0.075 + 0.5)
    x, pos = 0.0, {}
    for c in sorted(columns):
        y = height / 2 + col_height[c] / 2
        for n in columns[c]:
            w, h = size[n.id]
            pos[n.id] = (x + col_width[c] / 2, y - h / 2)
            y -= h + _Y_GAP
        x += col_width[c] + gap[c]
    width = x - gap[max(columns)]

    curved = [i for i, e in enumerate(edges) if i in back_edges or layer[e.dst] <= layer[e.src]]
    _RAD = -0.45

    def ends(e: Edge) -> tuple[tuple[float, float], tuple[float, float]]:
        (sx, sy), (dx, dy) = pos[e.src], pos[e.dst]
        return (sx, sy - size[e.src][1] / 2), (dx, dy - size[e.dst][1] / 2)

    def rad(e: Edge) -> float:
        # A long curve bends less, so it sinks at most about 0.7 inch below the boxes.
        (x1, y1), (x2, y2) = ends(e)
        length = max(((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5, 0.01)
        return -min(-_RAD, 1.4 / length)

    def apex(e: Edge) -> tuple[float, float]:
        # The middle of matplotlib's arc3 curve: halfway from the chord's middle to its control point.
        (x1, y1), (x2, y2) = ends(e)
        r = rad(e)
        return ((x1 + x2) / 2 + r * (y2 - y1) / 2, (y1 + y2) / 2 - r * (x2 - x1) / 2)

    lowest = min((apex(edges[i])[1] for i in curved), default=0.0)
    extra_bottom = max(0.0, -lowest + 0.3) if curved else 0.0
    fig_w = max(width + 0.6, 4.0)
    fig_h = height + 0.6 + extra_bottom + (0.35 if title else 0) + (0.3 if note else 0)
    used = sorted({n.kind for n in nodes})
    if legend:
        fig_h += 0.3 * ((len(used) + 2) // 3)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=110)
    ax.set_xlim(-0.3, fig_w - 0.3)
    ax.set_ylim(-0.3 - extra_bottom - (0.3 * ((len(used) + 2) // 3) if legend else 0) - (0.3 if note else 0),
                height + 0.3 + (0.35 if title else 0))
    ax.axis("off")

    for n in nodes:
        cx, cy = pos[n.id]
        w, h = size[n.id]
        fill, border, _ = KINDS.get(n.kind, KINDS["step"])
        ax.add_patch(FancyBboxPatch((cx - w / 2, cy - h / 2), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
                                    facecolor=fill, edgecolor=border, linewidth=1.4))
        ax.text(cx, cy, "\n".join(_wrap(n.label)), ha="center", va="center", fontsize=10, color="#1a202c")

    for i, e in enumerate(edges):
        if e.src not in pos or e.dst not in pos:
            raise KeyError(f"edge {e.src} -> {e.dst} names a node that is not in the diagram")
        (sx, sy), (dx, dy) = pos[e.src], pos[e.dst]
        sw, sh = size[e.src]
        dw, dh = size[e.dst]
        style = dict(arrowstyle="-|>", color="#4a5568", lw=1.3, linestyle="--" if e.dashed else "-",
                     shrinkA=0, shrinkB=0, mutation_scale=12)
        if i not in curved:
            start, end = (sx + sw / 2, sy), (dx - dw / 2, dy)
            ax.annotate("", xy=end, xytext=start, arrowprops=style)
            mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        else:
            start, end = ends(e)
            ax.annotate("", xy=end, xytext=start, arrowprops={**style, "connectionstyle": f"arc3,rad={rad(e):.3f}"})
            mid = apex(e)
        if e.label:
            ax.text(mid[0], mid[1], e.label, ha="center", va="center", fontsize=8.5, color="#2d3748",
                    bbox=dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor="none"))

    if title:
        ax.text(-0.2, height + 0.3, title, ha="left", va="center", fontsize=12, fontweight="bold")
    bottom = -0.3 - extra_bottom
    if note:
        ax.text(-0.2, bottom - 0.1, note, ha="left", va="top", fontsize=9, color="#4a5568", style="italic")
        bottom -= 0.3
    if legend:
        handles = [Patch(facecolor=KINDS[k][0], edgecolor=KINDS[k][1], label=KINDS[k][2]) for k in used if k in KINDS]
        ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 0.0), ncol=3, fontsize=8.5, frameon=False)
    plt.tight_layout(pad=0.2)
    plt.show()
    return fig


def timeline(events: Sequence[tuple[float, str, str]], title: str | None = None, unit: str = "",
             note: str | None = None):
    """Draw *events* = (time, label, kind) on one horizontal axis; returns the figure.

    Labels alternate above and below the axis, so neighbours do not overlap.
    """
    times = [t for t, _, _ in events]
    span = (max(times) - min(times)) or 1.0
    fig_w = max(6.0, 1.3 * len(events))
    fig, ax = plt.subplots(figsize=(fig_w, 2.6 + (0.3 if note else 0)), dpi=110)
    ax.axhline(0, color="#4a5568", lw=1.2)
    for i, (t, label, kind) in enumerate(events):
        x = (t - min(times)) / span * (fig_w - 1.5)
        fill, border, _ = KINDS.get(kind, KINDS["step"])
        up = i % 2 == 0
        ax.plot([x], [0], marker="o", color=border, markersize=7)
        ax.plot([x, x], [0, 0.5 if up else -0.5], color=border, lw=1)
        ax.text(x, 0.55 if up else -0.55, "\n".join(textwrap.wrap(label, 18)), ha="center",
                va="bottom" if up else "top", fontsize=9,
                bbox=dict(boxstyle="round,pad=0.25", facecolor=fill, edgecolor=border))
        ax.text(x, -0.12 if up else 0.12, f"{t:g}{unit}", ha="center", va="top" if up else "bottom",
                fontsize=8, color="#4a5568")
    ax.set_xlim(-0.8, fig_w - 0.7)
    ax.set_ylim(-1.6, 1.6)
    ax.axis("off")
    if title:
        ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
    if note:
        fig.text(0.01, 0.01, note, fontsize=9, color="#4a5568", style="italic")
    plt.tight_layout(pad=0.3)
    plt.show()
    return fig
