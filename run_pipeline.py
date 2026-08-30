"""
Run the whole case study end to end.

    python run_pipeline.py            # every stage
    python run_pipeline.py --from extract
    python run_pipeline.py --only generate

Stages are deliberately re-runnable and deterministic: the same seed produces
the same extract, so a reviewer who clones the repo gets the numbers quoted in
the README rather than something close to them.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable

STAGES: list[tuple[str, str, Callable[[], object]]] = []


def stage(name: str, description: str):
    def register(fn):
        STAGES.append((name, description, fn))
        return fn

    return register


@stage("generate", "Generate the synthetic SAP extract into data/raw")
def _generate():
    from src.generate_sap_data import main

    main()


@stage("extract", "Clean the extract into analysis-ready tables in data/interim")
def _extract():
    from src.extract import run_extract

    run_extract()


@stage("stats", "Demand statistics, classification and measured lead times")
def _stats():
    from src.demand_stats import run_demand_stats

    run_demand_stats()


@stage("holding", "Cost of holding a unit, by material form and location")
def _holding():
    import runpy

    runpy.run_module("src.holding_cost", run_name="__main__")


@stage("baseline", "Single-echelon baseline policy -- the as-is, in euros")
def _baseline():
    from src.policy_baseline import run_baseline

    run_baseline()


@stage("meio", "Guaranteed-service multi-echelon optimisation")
def _meio():
    from src.meio_gsm import run_gsm

    run_gsm()


@stage("validate", "Simulate every policy against the same demand and measure service")
def _validate():
    from src.simulate import run_simulation

    run_simulation()


@stage("star", "Star schema for BI, plus the EISBE worklist")
def _star():
    from src.build_star_schema import run_star_schema

    run_star_schema()


def main() -> None:
    names = [s[0] for s in STAGES]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", choices=names, help="start at this stage")
    parser.add_argument("--only", choices=names, help="run just this stage")
    parser.add_argument("--list", action="store_true", help="list the stages and exit")
    args = parser.parse_args()

    if args.list:
        for name, description, _ in STAGES:
            print(f"  {name:<12} {description}")
        return

    selected = STAGES
    if args.only:
        selected = [s for s in STAGES if s[0] == args.only]
    elif args.start:
        selected = STAGES[names.index(args.start):]

    for name, description, fn in selected:
        print(f"\n{'=' * 72}\n{name.upper()}  --  {description}\n{'=' * 72}")
        started = time.perf_counter()
        fn()
        print(f"[{name} finished in {time.perf_counter() - started:.1f}s]")

    print("\nPipeline complete.")


if __name__ == "__main__":
    main()
