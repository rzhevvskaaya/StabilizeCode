"""Command line: ``python -m backend_repair <command> --help``."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import sys
from pathlib import Path

from backend_repair import __version__, bench, economics
from backend_repair.actions import MAIN_ACTIONS, ActionRunner, hint_action
from backend_repair.agents import Agents
from backend_repair.experiment import collect, export_baxbench, forget, run_paired, seed_from, write_manifest
from backend_repair.llm import LLMError
from backend_repair.router import Router
from backend_repair.settings import ROOT, Settings, load_dotenv

HINT_GRID = tuple(hint_action(kind, n) for kind in ("localize", "action") for n in (50, 150, 300))


def _runner(args, settings: Settings) -> ActionRunner:
    cheap, strong = settings.clients(Path(args.out) / "llm_cache.jsonl", args.max_usd)
    return ActionRunner(Agents(settings, cheap, strong))


def cmd_check(args, settings: Settings) -> None:
    """Keys, model names and parameters with two tiny calls; then the local test runtime."""
    from backend_repair.verifier import verify

    missing = [m for m in ("flask", "jwt", "passlib") if importlib.util.find_spec(m) is None]
    if missing:  # generated backends may import any package BaxBench allows; a missing one would look like a model error
        raise SystemExit(f"Missing packages: {', '.join(missing)}. Run: pip install -r requirements.txt")
    if settings.strong.price.output <= settings.cheap.price.output:
        print("WARNING: the strong model is not more expensive per output token than the cheap one, "
              "so a review cannot save money compared with a strong rewrite.")
    print(f"backend_repair version {__version__}\nconfig: {args.config}\n  cheap  {settings.cheap.model} at {settings.cheap.base_url}, key from "
          f"{settings.cheap.api_key_env}\n  strong {settings.strong.model} at {settings.strong.base_url}, key from "
          f"{settings.strong.api_key_env}")
    cheap, strong = settings.clients(None, 0.05)
    for client in (cheap, strong):
        if settings.is_mock:
            break
        call = client.chat("check", "Answer with one word.", "Say OK.", max_tokens=500)
        print(f"{call.model}: '{call.text.strip()[:20]}', {call.tokens_in} in, {call.tokens_out} out "
              f"({call.reasoning_tokens} hidden reasoning), ${call.usd:.6f}")
        if call.reasoning_tokens > 50 or "<think>" in call.text or call.tokens_out > 30:
            print(f"  WARNING: {call.model} seems to think before answering ({call.tokens_out} output tokens for 'OK'). "
                  "Reasoning is billed as output and makes the review expensive. Check extra_body in the config.")
    code = (ROOT / "tests" / "reference_backends" / "Login.py").read_text(encoding="utf-8")
    verdict = verify("Login", code)
    print(f"local runtime: {verdict.state}" + ("" if verdict.green else f"\n{verdict.feedback}"))
    if not verdict.green:
        raise SystemExit("The reference backend must be GREEN. Is requirements.txt installed?")


def cmd_collect(args, settings: Settings) -> None:
    write_manifest(Path(args.out), settings)
    collect(_runner(args, settings), Path(args.out), args.samples, args.workers, args.scenarios)


def cmd_repair(args, settings: Settings) -> None:
    write_manifest(Path(args.out), settings)
    if args.from_run:
        seed_from(Path(args.from_run), Path(args.out))
    actions = MAIN_ACTIONS + (HINT_GRID if args.hint_grid else ())
    if args.redo_reviews:
        redo = {a for a in actions if "review" in a}
        removed = forget(Path(args.out), redo, "review prompt fixed: reviewers had written code instead of a review")
        print(f"removed {removed} old results of {len(redo)} review actions and resampling; running them again")
    run_paired(_runner(args, settings), Path(args.out), args.workers, args.limit, actions)


def cmd_analyze(args, settings: Settings) -> None:
    from backend_repair.analysis import Analysis

    print(f"Report: {Analysis(Path(args.out), settings).report()}")


def cmd_solve(args, settings: Settings) -> None:
    from backend_repair.orchestrator import Orchestrator

    path = Path(args.router or Path(args.out) / "router.json")
    router = Router.load(path) if path.exists() else Router()
    solution = Orchestrator(_runner(args, settings), router).solve(args.scenario, args.budget, args.sample)
    print(json.dumps(solution.trace, indent=2, ensure_ascii=False))
    print(f"{solution.scenario}: {solution.verdict.state}, ${solution.usd:.5f} of ${args.budget}, {solution.latency_s:.1f} s")
    if args.save:
        Path(args.save).write_text(solution.code, encoding="utf-8")


def cmd_compare(args, settings: Settings) -> None:
    from backend_repair.compare import compare

    print(f"Comparison: {compare([Path(r) for r in args.runs], Path(args.report))}")


def cmd_economics(args, settings: Settings) -> None:
    he = economics.median_sizes(economics.humaneval_sizes())
    bax = economics.median_sizes(list(economics.baxbench_sizes().values()))
    print(f"prices: {settings.prices_checked}\n{settings.cheap.model} -> {settings.strong.model}")
    for name, z in (("HumanEval function", he), ("BaxBench backend", bax)):
        print(f"\n{name}: context {z.context:.0f}, file {z.file:.0f} tokens")
        for hint in (50, 75, 150, 300):
            h = dataclasses.replace(z, hint=hint)
            prices = settings.cheap.price, settings.strong.price
            print(f"  hint {hint:3}: review/rewrite cost = {economics.break_even(h, *prices):.2f}, "
                  f"cheaper than a patch if the patch is longer than {economics.min_patch_tokens(h, *prices):.0f} tokens")


def cmd_figures(args, settings: Settings) -> None:
    from backend_repair.figures import draw_static

    draw_static()


def cmd_export(args, settings: Settings) -> None:
    print(f"{export_baxbench(Path(args.out), Path(args.target), settings.cheap.model)} programs exported to {args.target}")


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    load_dotenv()
    chosen = os.getenv("BACKEND_REPAIR_CONFIG")
    if chosen and not Path(chosen).is_absolute():  # relative to the repository, wherever the command is run
        os.environ["BACKEND_REPAIR_CONFIG"] = str(ROOT / chosen)
    parser = argparse.ArgumentParser(prog="backend_repair", description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=os.getenv("BACKEND_REPAIR_CONFIG") or str(ROOT / "configs" / "default.json"),
                        help="model settings (default: configs/default.json = deepseek-flash + qwen3.8-27b)")
    common.add_argument("--out", default=str(ROOT / "results" / "main"), help="directory of this run")
    common.add_argument("--max-usd", type=float, default=5.0, help="hard spending limit of this command")
    common.add_argument("--workers", type=int, default=4)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, parents=[common], help=help_text)
        p.set_defaults(func=func)
        return p

    add("check", cmd_check, "test keys, models and the local runtime")
    p = add("collect", cmd_collect, "generate backends with the cheap model and keep the failures")
    p.add_argument("--samples", type=int, default=8, help="backends per scenario")
    p.add_argument("--scenarios", nargs="*", choices=list(bench.load_scenarios()))
    p = add("repair", cmd_repair, "run every repair action on every failure")
    p.add_argument("--limit", type=int, help="only the first N failures (balanced over scenarios)")
    p.add_argument("--hint-grid", action="store_true", help="also run hint length x content (6 extra actions)")
    p.add_argument("--from", dest="from_run", metavar="RUN",
                   help="repair the same failed backends as this finished run (e.g. results/main) with this config")
    p.add_argument("--redo-reviews", action="store_true",
                   help="delete and re-run the results of all review actions (and resampling); a backup is kept")
    add("analyze", cmd_analyze, "tables, figures and the fitted router")
    p = add("solve", cmd_solve, "run the whole multi-agent system on one task")
    p.add_argument("--scenario", required=True, choices=list(bench.load_scenarios()))
    p.add_argument("--budget", type=float, default=0.03, help="USD for this task")
    p.add_argument("--sample", type=int, default=0)
    p.add_argument("--router", help="router.json of an analysed run")
    p.add_argument("--save", help="write the final app.py here")
    p = add("compare", cmd_compare, "compare runs with different strong models on the same failures")
    p.add_argument("runs", nargs="+", help="run folders, e.g. results/main results/gpt")
    p.add_argument("--report", default=str(ROOT / "results" / "COMPARE.md"))
    add("economics", cmd_economics, "break-even table from prices and measured sizes (no API)")
    add("figures", cmd_figures, "figures that need no API (docs/figures)")
    p = add("export", cmd_export, "export generations for the official Docker runner of BaxBench")
    p.add_argument("--target", required=True)
    args = parser.parse_args(argv)
    try:
        args.func(args, Settings.load(args.config))
    except LLMError as exc:  # a readable message instead of a traceback
        raise SystemExit(f"Error: {exc}") from None


if __name__ == "__main__":
    main()
