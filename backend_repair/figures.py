"""Figures (matplotlib). Colours come from one colour-blind-checked palette and are tied to the entity, not the rank."""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from backend_repair import economics  # noqa: E402
from backend_repair.actions import LABELS, MAIN_ACTIONS, PROPOSED  # noqa: E402
from backend_repair.settings import ROOT, Settings  # noqa: E402

BLUE, AQUA, YELLOW = "#257de0", "#00b894", "#f2a600"
INK, MUTED, GRID, GREY = "#191919", "#666666", "#e7e7e7", "#b4b4b4"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": GREY, "axes.labelcolor": MUTED, "text.color": INK,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False,
    "axes.titlelocation": "left", "axes.titlesize": 13, "axes.titleweight": "bold", "figure.dpi": 200,
    "savefig.bbox": "tight", "savefig.facecolor": "white", "legend.frameon": False,
})


def _save(fig, path: Path, mock: bool = False) -> None:
    if mock:
        fig.text(0.5, 0.5, "MOCK DATA", fontsize=44, color="#d03b3b", alpha=0.25, ha="center", va="center", rotation=20)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def draw_breakeven(out: Path, settings: Settings, bax: economics.Sizes | None = None, bax_name: str = "BaxBench") -> None:
    """Relative cost of one review against file length for three hint limits.

    ``bax``: measured sizes of a run (context, file); default: the reference backends.
    """
    cheap, strong = settings.cheap.price, settings.strong.price
    he = economics.median_sizes(economics.humaneval_sizes())
    bax = bax or economics.median_sizes(list(economics.baxbench_sizes().values()))
    fig, ax = plt.subplots(figsize=(8.2, 4.5))
    lengths = list(range(50, 1501, 5))
    for hint, colour in ((50, BLUE), (150, AQUA), (300, YELLOW)):
        ys = []
        for n in lengths:  # context grows with the file along the line through the two measured task types
            slope = (bax.context - he.context) / (bax.file - he.file)
            ys.append(economics.break_even(economics.Sizes(he.context + slope * (n - he.file), n, hint), cheap, strong))
        ax.plot(lengths, ys, color=colour, lw=2, label=f"{hint}-token hint")
    ax.axhline(1, color=INK, lw=1)
    ax.text(1500, 1.03, "above 1: one review costs more than one rewrite", ha="right", color=MUTED, fontsize=9.5)
    for z, name in ((he, "HumanEval"), (bax, bax_name)):
        ax.axvline(z.file, color=GREY, lw=1, ls=(0, (4, 3)))
        right = z.file > 1000  # keep the label inside the plot
        ax.text(z.file + (-12 if right else 12), 0.43, f"{name}: {z.file:.0f} tokens", va="bottom", fontsize=9.5,
                color=MUTED, ha="right" if right else "left")
    ax.set(xlim=(40, 1500), ylim=(0.4, 2), xlabel="Length of the file to repair, tokens",
           ylabel="Cost of one review attempt\n/ cost of one strong rewrite")
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.legend(loc="upper right", bbox_to_anchor=(1, 0.93))
    _save(fig, out / "breakeven.png")


def draw_leaderboard(out: Path) -> None:
    """Correct vs correct-and-secure for a readable subset of the public BaxBench leaderboard."""
    keep = ["Claude Opus 4.5 Thinking", "GPT-5", "OpenAI o3", "GPT-4.1", "DeepSeek R1", "DeepSeek V3 03-24", "GPT-4o",
            "Qwen2.5 72B", "Qwen2.5 7B"]
    rows = [r for r in economics.leaderboard() if r["model"] in keep][::-1]
    fig, ax = plt.subplots(figsize=(8.2, 4.2))
    y = range(len(rows))
    ax.barh(y, [r["correct"] for r in rows], height=0.56, color=GREY, label="Correct, but an exploit works")
    ax.barh(y, [r["correct_secure"] for r in rows], height=0.56, color=BLUE, label="Correct and secure",
            edgecolor="white", linewidth=1)
    for i, r in enumerate(rows):
        ax.text(r["correct"] + 1, i, f"{r['correct_secure']:.0f}% of {r['correct']:.0f}%", va="center", fontsize=9.5, color=MUTED)
    ax.set_yticks(list(y), [r["model"] for r in rows])
    ax.tick_params(axis="y", length=0, labelcolor=INK)
    ax.set(xlim=(0, 100), xlabel="Share of 392 backend tasks, %")
    ax.legend(loc="lower right")
    _save(fig, out / "baxbench_leaderboard.png")


def draw_results(out: Path, overall: dict, policies: list[dict], groups: list[dict], mock: bool) -> None:
    figures = out / "figures"
    # 1. quality against cost, one point per action
    fig, ax = plt.subplots(figsize=(8.2, 4.5))
    for i, a in enumerate(sorted(MAIN_ACTIONS, key=lambda a: overall[a]["usd"])):
        d = overall[a]
        colour = BLUE if a == PROPOSED else GREY
        if not math.isnan(d["green_ci"][0]):
            ax.plot([d["usd"] * 1000] * 2, [100 * v for v in d["green_ci"]], color=colour, lw=2, alpha=0.6)
        ax.scatter(d["usd"] * 1000, 100 * d["green"], s=80, color=colour, edgecolor="white", linewidth=2, zorder=3)
        ax.annotate(LABELS[a], (d["usd"] * 1000, 100 * d["green"]), xytext=(8, 7 if i % 2 else -15),
                    textcoords="offset points", fontsize=9.5)
    ax.set(xlabel="Cost of one attempt, $ per 1000 failures", ylabel="Failures solved, %", ylim=(0, 100))
    ax.margins(x=0.25)
    ax.grid(color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    _save(fig, figures / "quality_cost.png", mock)

    # 2. cost per solved failure relative to the best rival, by group
    shown = [g for g in groups if g["verdict"] not in ("too few cases", "nobody solves") and math.isfinite(g["ratio"][0])][::-1]
    if shown:
        fig, ax = plt.subplots(figsize=(8.2, 1.4 + 0.45 * len(shown)))
        cap = 4
        for i, g in enumerate(shown):
            mid, lo, hi = g["ratio"]
            colour = BLUE if hi < 1 else GREY
            ax.plot([max(lo, 0.2), min(hi, cap)], [i, i], color=colour, lw=2)
            ax.scatter(min(mid, cap), i, s=70, color=colour, edgecolor="white", linewidth=2, zorder=3)
        ax.axvline(1, color=INK, lw=1)
        ax.set_xscale("log", base=2)
        ax.set_xticks([0.25, 0.5, 1, 2, 4], ["0.25", "0.5", "1", "2", "4+"])
        ax.set_yticks(range(len(shown)), [f"{g['group'].split(' (')[0]}, n={g['n']}" for g in shown])
        ax.tick_params(axis="y", length=0, labelcolor=INK)
        ax.set(xlabel="Cost per solved failure: review / best rival (left of 1 = review cheaper)", xlim=(0.2, 4.2))
        _save(fig, figures / "applicability.png", mock)

    # 3. policies over budgets
    fig, ax = plt.subplots(figsize=(8.2, 4.5))
    lines = {"Router (full system)": BLUE, "Router without review actions": AQUA,
             "Self-repair, then rewrite (usual cascade)": YELLOW}
    for name, colour in lines.items():
        pts = [d for d in policies if d["policy"] == name and d["usd"] > 0]
        ax.plot([d["usd"] * 1000 for d in pts], [100 * d["green"] for d in pts], color=colour, lw=2, marker="o", ms=7,
                mec="white", mew=1.5, label=name)
    ax.set(xlabel="Average spending, $ per 1000 failures", ylabel="Failures solved, %", ylim=(0, 100))
    ax.grid(color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.legend(loc="lower right")
    _save(fig, figures / "policies.png", mock)


def draw_static(out: Path = ROOT / "docs" / "figures") -> None:
    """Uses the sizes measured in results/main when that run exists, otherwise the reference backends."""
    settings = Settings.load(ROOT / "configs" / "default.json")
    from backend_repair.experiment import read_jsonl

    measured = economics.observed_sizes(read_jsonl(ROOT / "results" / "main" / "results.jsonl"))
    draw_breakeven(out, settings, measured, "BaxBench, this run" if measured else "BaxBench")
    draw_leaderboard(out)
