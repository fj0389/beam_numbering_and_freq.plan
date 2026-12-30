"""Render the same Layout Page to PNG/PDF with matplotlib (quick look without Visio)."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from .layout import Line, Page, Picture, Rect, Text  # noqa: E402


def write_preview(path: str, page: Page, dpi: int = 150):
    fig = plt.figure(figsize=(page.width, page.height))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, page.width)
    ax.set_ylim(0, page.height)
    ax.axis("off")
    for z, it in enumerate(page.items):
        if isinstance(it, Rect):
            ax.add_patch(Rectangle((it.x, it.y), it.w, it.h, facecolor=it.fill or "none",
                                   edgecolor=it.line or "none", linewidth=0.5, zorder=z))
            if it.text:
                ax.text(it.x + it.w / 2, it.y + it.h / 2, it.text, ha="center", va="center",
                        fontsize=it.size_pt, color=it.text_color, zorder=z + 0.5)
        elif isinstance(it, Text):
            x = {"left": it.x, "center": it.x + it.w / 2, "right": it.x + it.w}[it.align]
            ax.text(x, it.y + it.h / 2, it.text, ha=it.align, va="center", fontsize=it.size_pt,
                    color=it.color, fontweight="bold" if it.bold else "normal", zorder=z)
        elif isinstance(it, Picture):
            ax.imshow(plt.imread(it.path), extent=(it.x, it.x + it.w, it.y, it.y + it.h), zorder=z, aspect="auto")
        elif isinstance(it, Line):
            pts = list(it.pts) + ([it.pts[0]] if it.closed else [])
            if it.fill and it.closed:
                ax.fill([p[0] for p in pts], [p[1] for p in pts], color=it.fill, zorder=z - 0.1, linewidth=0)
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=it.color, linewidth=it.weight_pt, zorder=z)
    ax.set_xlim(0, page.width)
    ax.set_ylim(0, page.height)
    fig.savefig(path, dpi=dpi)
    plt.close(fig)
