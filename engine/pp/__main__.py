"""CLI.

  python -m pp run policies/subway.json [--n-rep 300 --n-aff 100 --workers 8 --force react]
  python -m pp export <run_id> [--allow-mock]
  python -m pp series series/housing.json [--n 200 --tag pilot --only <measure id> … --workers 24 --no-export]
  python -m pp peoplemap --run series-housing-ctx --bundle ../web/public/series/housing.json --geo <dir> --out <dir>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import budget, config, export, pipeline


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pp")
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("validate-scenario", help="validate a test card locally, without model calls")
    check.add_argument("scenario", type=Path)
    run = sub.add_parser("run", help="run every stage for one policy file (resumes)")
    run.add_argument("policy", type=Path)
    run.add_argument("--n-rep", type=int, default=300)
    run.add_argument("--n-aff", type=int, default=100)
    run.add_argument("--n-jev", type=int, default=5000, help="decision-model quantitative panel size")
    run.add_argument("--n-alt", type=int, default=1500, help="people in the paired amendment test")
    run.add_argument("--workers", type=int, default=8)
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--force", nargs="*", default=[], choices=pipeline.STAGES)
    run.add_argument("--only", nargs="*", default=[], choices=pipeline.STAGES)
    run.add_argument("--allow-mock", action="store_true")
    run.add_argument("--run-dir", type=Path, help="separate folder for changed inputs")
    run.add_argument('--estimate-only',action='store_true',help='write a local research quote without dispatch')
    run.add_argument('--plan-id',help='consent to the matching local research quote')
    run.add_argument('--i-confirm-public',action='store_true')
    cmp = sub.add_parser("compare", help="repeat both policy versions with frozen personas and one question")
    cmp.add_argument("parent", type=Path)
    cmp.add_argument("policy", type=Path)
    cmp.add_argument("--out", type=Path, required=True)
    cmp.add_argument("--question", required=True)
    cmp.add_argument("--repeats", type=int, default=3)
    cmp.add_argument("--workers", type=int, default=8)
    for command in (run, cmp):
        command.add_argument("--max-calls", type=int, default=100_000)
        command.add_argument("--max-output-tokens", type=int, default=16_384)
        command.add_argument("--max-retries", type=int, default=2)
        command.add_argument("--max-concurrency", type=int, default=8)
        command.add_argument("--max-cost-usd", type=float, default=6.25)
        command.add_argument("--unknown-cost", action="store_true", help="use call limits when billing cannot be bounded")
    ser = sub.add_parser("series", help="run a Jev-only policy series (resumes)")
    ser.add_argument("series", type=Path)
    ser.add_argument("--n", type=int, default=None, help="panel size (default: the series file's)")
    ser.add_argument("--tag", default="", help="suffix for a separate run folder, e.g. pilot")
    ser.add_argument("--only", nargs="*", default=[], help="measure ids to (re)ask")
    ser.add_argument("--workers", type=int, default=24)
    ser.add_argument("--no-export", action="store_true")
    ser.add_argument("--housing", action="store_true",
                     help="assign tenure from official statistics and add local housing-market facts to every question")
    ser.add_argument("--panel-from", default=None, help="run folder whose panel to subsample, e.g. series-housing")
    ser.add_argument("--export-id", default=None, help="bundle name (default: the series id)")
    pm = sub.add_parser("peoplemap", help="write the 100만 명 지도 bundle (every persona as a dot + a series panel)")
    pm.add_argument("--run", required=True, help="series run folder under runs/, e.g. series-housing-ctx")
    pm.add_argument("--bundle", type=Path, required=True, help="the exported series bundle (measures and favour means)")
    pm.add_argument("--geo", type=Path, required=True, help="folder with sigg-, emd- and sido-boundaries.geojson")
    pm.add_argument("--out", type=Path, required=True)
    again = sub.add_parser("export", help="re-export an existing run directory")
    again.add_argument("run_id")
    again.add_argument("--allow-mock", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd in ('compare','series'):
        from . import mcp_setup
        if not mcp_setup.mock_mode():
            raise mcp_setup.SetupError('feature_disabled','유료 연구 비교·연속 실행은 v1에서 꺼져 있습니다. 견적 가능한 run 또는 MCP 경로를 이용하세요.')
    if args.cmd in ("run", "compare"):
        limits = budget.Limits(args.max_calls, args.max_output_tokens, args.max_retries, args.max_concurrency,
                               None if args.unknown_cost else args.max_cost_usd)
    if args.cmd == "validate-scenario":
        from .scenario import validate_scenario

        try:
            result = validate_scenario(json.loads(args.scenario.read_text(encoding="utf-8")))
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.cmd == "run":
        job = pipeline.Run(args.policy, n_rep=args.n_rep, n_aff=args.n_aff, n_jev=args.n_jev, n_alt=args.n_alt,
                           workers=args.workers,
                           i_confirm_public=args.i_confirm_public, seed=args.seed, allow_mock=args.allow_mock, run_dir=args.run_dir, limits=limits)
        dest = job.run(force=tuple(args.force), only=tuple(args.only),estimate_only=args.estimate_only,plan_id=args.plan_id)
        if args.estimate_only:
            print(json.dumps(dest,ensure_ascii=False,indent=2))
            return
        if dest:
            print(f"exported {dest}")
    elif args.cmd == "compare":
        from .compare import compare_runs
        print(compare_runs(args.parent, args.policy, args.out, question=args.question,
                           repeats=args.repeats, workers=args.workers, limits=limits))
    elif args.cmd == "series":
        from . import series

        dest = series.SeriesRun(args.series, n=args.n, tag=args.tag, workers=args.workers, housing=args.housing,
                                panel_from=args.panel_from, export_id=args.export_id).run(
            only=tuple(args.only), export=not args.no_export)
        if dest:
            print(f"exported {dest}")
    elif args.cmd == "peoplemap":
        from . import peoplemap

        print(peoplemap.build(config.runs_dir() / args.run, args.bundle, args.geo, args.out))
    else:
        bundle = export.assemble(config.runs_dir() / args.run_id)
        print(f"exported {export.write(bundle, allow_mock=args.allow_mock)}")


if __name__ == "__main__":
    main()
