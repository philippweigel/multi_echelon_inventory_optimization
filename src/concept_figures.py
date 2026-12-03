"""Concept illustrations for readers who are new to the topic.

`make_figures.py` plots what the pipeline measured. This module draws the
*ideas* behind it, for a reader who has never heard the word "echelon":

  1. `concept.svg`   -- every stage protects itself vs. one network buffer
  2. `pooling.svg`   -- why one shared buffer needs less than three separate ones
  3. `two_steps.svg` -- where the money comes from: right-size, then re-place

They are schematics, but the euro figures they quote are the study's own
(README, "The result"), so the pictures and the text cannot disagree. A test
pins them to the same constants.

    python -m src.concept_figures
"""

from __future__ import annotations

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

try:
    from . import config as cfg
except ImportError:  # running as a script
    import config as cfg


DOCS_IMG = cfg.PROJECT_ROOT / "docs" / "img"

# Same palette as make_figures.py and the Power BI theme.
TEAL, RUST, SAND, RED = "#0C6C6D", "#A95D18", "#C08A3E", "#98301F"
INK, INK_SOFT, INK_FAINT, LINE, WASH = "#0F1A1E", "#47585F", "#6D7D84", "#CCD7DA", "#F2F5F5"

# Safety stock by echelon in €M, as in docs/img/buffers.png (today vs.
# network placement, same 99% promise to the customer).
SAFETY_TODAY = {"Concentrate works": 1.6, "Bottling plants": 3.7, "Regional DCs": 1.0}
SAFETY_NETWORK = {"Concentrate works": 0.0, "Bottling plants": 0.0, "Regional DCs": 1.1}

# Total inventory in €M at the *same* customer service as today (README).
TODAY_EQUAL_SERVICE = 10.59
AFTER_RIGHT_SIZING = 7.43
AFTER_RE_PLACING = 5.03

STAGE_COLOURS = (SAND, RUST, TEAL)


def _style() -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "DejaVu Sans"],
        "font.size": 11,
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
        "savefig.bbox": "tight",
    })


def _save(fig: plt.Figure, name: str) -> None:
    DOCS_IMG.mkdir(parents=True, exist_ok=True)
    for ext in ("svg", "png"):
        fig.savefig(DOCS_IMG / f"{name}.{ext}", dpi=200)
    plt.close(fig)
    print(f"  docs/img/{name}.svg + .png")


def _box(ax, x, y, w, h, edge, face="white", lw=1.6, dashed=False):
    ax.add_patch(FancyBboxPatch(
        (x, y), w, h, boxstyle="round,pad=0,rounding_size=0.06",
        linewidth=lw, edgecolor=edge, facecolor=face,
        linestyle=(0, (3, 3)) if dashed else "solid"))


def _arrow(ax, x0, x1, y):
    ax.annotate("", xy=(x1, y), xytext=(x0, y),
                arrowprops=dict(arrowstyle="-|>", color=INK_FAINT, lw=1.4))


# ------------------------------------------------------------ 1. concept ---


def _chain(ax, y0, buffers: dict[str, float], scale: float, title: str,
           subtitle: str, total_colour: str) -> None:
    """One row: three stages, each a box with a bar for its safety stock."""
    ax.text(0.0, y0 + 2.05, title, fontsize=13, fontweight="semibold", color=INK)
    ax.text(0.0, y0 + 1.72, subtitle, fontsize=10.5, color=INK_SOFT)

    w, h, gap = 2.7, 1.25, 0.75
    for i, ((stage, value), colour) in enumerate(zip(buffers.items(), STAGE_COLOURS)):
        x = i * (w + gap)
        _box(ax, x, y0, w, h, edge=colour)
        ax.text(x + 0.12, y0 + h - 0.22, stage, fontsize=10.5,
                fontweight="semibold", color=INK, va="center")
        # the buffer: a filled bar whose length is the safety stock in €M
        bar_w = (w - 0.24) * min(value / scale, 1.0)
        ax.add_patch(plt.Rectangle((x + 0.12, y0 + 0.2), w - 0.24, 0.42,
                                   facecolor=WASH, edgecolor="none"))
        if bar_w > 0:
            ax.add_patch(plt.Rectangle((x + 0.12, y0 + 0.2), bar_w, 0.42,
                                       facecolor=colour, edgecolor="none"))
        if value > 0:
            ax.text(x + 0.12, y0 + 0.8, f"buffer €{value:.1f}M", fontsize=9.5,
                    color=INK_SOFT, va="center")
        else:
            ax.text(x + 0.12, y0 + 0.8, "no buffer", fontsize=9.5,
                    color=INK_SOFT, va="center")
            ax.text(x + 0.24, y0 + 0.41, "cycle stock only", fontsize=9,
                    color=INK_FAINT, va="center", style="italic")
        if i < 2:
            _arrow(ax, x + w + 0.05, x + w + gap - 0.05, y0 + h / 2)

    # the customer
    xc = 3 * (w + gap)
    _arrow(ax, xc - gap + 0.05, xc - 0.05, y0 + h / 2)
    _box(ax, xc, y0, 2.0, h, edge=INK_FAINT, dashed=True)
    ax.text(xc + 1.0, y0 + h / 2 + 0.17, "Customer", ha="center",
            fontsize=10.5, color=INK_SOFT)
    ax.text(xc + 1.0, y0 + h / 2 - 0.2, "99% served", ha="center",
            fontsize=10.5, fontweight="semibold", color=RUST)

    total = sum(buffers.values())
    ax.text(xc + 2.3, y0 + h / 2, f"€{total:.1f}M\nsafety stock", fontsize=12,
            fontweight="semibold", color=total_colour, va="center")


def figure_concept() -> None:
    fig, ax = plt.subplots(figsize=(11.5, 5.6))
    scale = max(max(SAFETY_TODAY.values()), max(SAFETY_NETWORK.values()))

    _chain(ax, 3.1, SAFETY_TODAY, scale,
           "Today: every location plans for itself",
           "Each stage buys insurance against the same customer surprise. "
           "You pay for it three times.", RED)
    _chain(ax, 0.0, SAFETY_NETWORK, scale,
           "Multi-echelon: the network decides where the buffer sits",
           "One buffer, close to the customer. Upstream stages run on the stock "
           "they hold anyway between deliveries.", TEAL)

    ax.set_xlim(-0.1, 16.3)
    ax.set_ylim(-0.35, 5.35)
    ax.axis("off")
    fig.text(0.01, 0.0,
             "NordBev case study, synthetic data. Safety stock only; both rows "
             "hold the same 99% promise to the customer.",
             fontsize=9.5, color=INK_FAINT)
    _save(fig, "concept")


# ------------------------------------------------------------ 2. pooling ---


def figure_pooling() -> None:
    """Three separate buffers vs. one shared buffer for the same three stores.

    With independent demand of equal variability, the shared buffer needs
    sqrt(3) units of protection where separate ones need 3.
    """
    n = 3
    pooled = math.sqrt(n)
    saving = 1 - pooled / n

    fig, ax = plt.subplots(figsize=(11.5, 4.3))
    unit = 1.0  # height of one store's buffer

    # left: separate
    ax.text(0.0, 3.55, "Three separate buffers", fontsize=13,
            fontweight="semibold", color=INK)
    ax.text(0.0, 3.2, "Each store covers its own bad days alone.",
            fontsize=10.5, color=INK_SOFT)
    for i in range(n):
        x = i * 1.35
        ax.add_patch(plt.Rectangle((x, 0.5), 1.0, unit * 1.6,
                                   facecolor=RED, alpha=0.85, edgecolor="none"))
        ax.text(x + 0.5, 0.2, f"Store {chr(65 + i)}", ha="center",
                fontsize=10, color=INK_SOFT)
    ax.text(1.85, 2.45, f"total = {n} × 1 = {n:.0f}", ha="center",
            fontsize=11.5, fontweight="semibold", color=RED)

    # right: pooled
    x0 = 6.2
    ax.text(x0, 3.55, "One shared buffer", fontsize=13,
            fontweight="semibold", color=INK)
    ax.text(x0, 3.2, "Bad days at one store and good days at another cancel out.",
            fontsize=10.5, color=INK_SOFT)
    # Same total width as the three separate bars, so height compares directly.
    ax.add_patch(plt.Rectangle((x0 + 0.3, 0.5), 3.0, unit * 1.6 * pooled / n,
                               facecolor=TEAL, edgecolor="none"))
    ax.text(x0 + 1.8, 0.2, "Shared by A, B and C", ha="center",
            fontsize=10, color=INK_SOFT)
    ax.text(x0 + 1.8, 2.45, f"total ≈ √{n} ≈ {pooled:.1f}", ha="center",
            fontsize=11.5, fontweight="semibold", color=TEAL)

    ax.text(x0 + 3.5, 1.2, f"about {saving:.0%} less\nfor the same protection",
            fontsize=12, fontweight="semibold", color=TEAL, va="center")

    ax.set_xlim(-0.1, 12.6)
    ax.set_ylim(0, 3.9)
    ax.axis("off")
    fig.text(0.01, 0.0,
             "Illustration: three stores with equally variable, independent "
             "demand. Real savings are smaller when demand moves together.",
             fontsize=9.5, color=INK_FAINT)
    _save(fig, "pooling")


# ---------------------------------------------------------- 3. two steps ---


def figure_two_steps() -> None:
    """Waterfall: today -> right-sized -> re-placed, at equal customer service."""
    step1 = TODAY_EQUAL_SERVICE - AFTER_RIGHT_SIZING
    step2 = AFTER_RIGHT_SIZING - AFTER_RE_PLACING

    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    bars = [
        ("Today", 0.0, TODAY_EQUAL_SERVICE, RED, f"€{TODAY_EQUAL_SERVICE:.1f}M"),
        ("Step 1\nright-size\n(fix the numbers)", AFTER_RIGHT_SIZING, step1, SAND,
         f"−€{step1:.1f}M"),
        ("Step 2\nre-place\n(network view)", AFTER_RE_PLACING, step2, RUST,
         f"−€{step2:.1f}M"),
        ("After", 0.0, AFTER_RE_PLACING, TEAL, f"€{AFTER_RE_PLACING:.1f}M"),
    ]
    for i, (label, bottom, height, colour, text) in enumerate(bars):
        ax.bar(i, height, bottom=bottom, width=0.6, color=colour)
        ax.text(i, bottom + height + 0.2, text, ha="center", fontsize=12,
                fontweight="semibold", color=INK)
    # connectors
    for i, level in enumerate([TODAY_EQUAL_SERVICE, AFTER_RIGHT_SIZING, AFTER_RE_PLACING]):
        ax.plot([i + 0.3, i + 0.7], [level, level], color=INK_FAINT, lw=1, ls=":")

    ax.set_xticks(range(len(bars)), [b[0] for b in bars], fontsize=10.5, color=INK_SOFT)
    ax.set_yticks([])
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(LINE)
    ax.set_ylim(0, TODAY_EQUAL_SERVICE * 1.15)
    ax.set_title("Where the money comes from: the unglamorous step is the bigger one",
                 loc="left", fontsize=13, fontweight="semibold", color=INK, pad=14)
    fig.text(0.01, -0.12,
             "Total inventory, compared at the same customer service as today. "
             "NordBev case study, synthetic data.",
             fontsize=9.5, color=INK_FAINT)
    _save(fig, "two_steps")


def main() -> None:
    _style()
    print("Building concept illustrations ...")
    figure_concept()
    figure_pooling()
    figure_two_steps()


if __name__ == "__main__":
    main()
