"""Minimal public CLI; legacy research commands remain at python -m pp."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import budget, config, jev, llm, monthly, mcp_setup, public_rules, service


def _load_conditions(raw: str | None):
    if not raw:
        return None
    text = Path(raw[1:]).read_text(encoding="utf-8") if raw.startswith("@") else raw
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise service.RequestError("conditions must be valid JSON (or @path to a JSON file)") from None


def main(argv: list[str] | None = None) -> int:
    class PublicParser(argparse.ArgumentParser):
        def _print_message(self, message, file=None):
            if message:
                super()._print_message(public_rules.NOTICE + "\n" + message, file)

    parser = PublicParser(prog="pp")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in ("run", "estimate"):
        p = sub.add_parser(command)
        p.add_argument("policy", type=Path, help="UTF-8 policy text (Markdown or plain text)")
        p.add_argument("--i-confirm-public", action="store_true", help="Confirm the text is already public despite draft markers")
        p.add_argument("--sample", type=int, default=service.DEFAULT_SAMPLE)
        p.add_argument("--baseline", type=Path, help="pp trend JSON with an exact confirmed definition")
        p.add_argument("--decision-sample", type=int, default=None, help="Judgment distribution size (default 3000, maximum 5000); --sample controls reasons")
        p.add_argument("--max-calls", type=int, default=100000)
        p.add_argument("--max-output-tokens", type=int, default=16384)
        p.add_argument("--max-retries", type=int, default=2)
        p.add_argument("--max-concurrency", type=int, default=8)
        p.add_argument("--max-cost-usd", type=float, default=10.0)
        p.add_argument("--conditions", type=str, default=None,
                       help="Confirmed target conditions as JSON string or @path.json")
        p.add_argument("--seed", type=int, default=42)
        if command == "run":
            p.add_argument("--out", type=Path)
            p.add_argument("--plan-id", help="Consent to a prior local CLI estimate")
    api = sub.add_parser("api")
    api.add_argument("--port", type=int, default=8765)
    sub.add_parser("mcp")
    sliced = sub.add_parser("slice-results", help="저장한 전체 결과 무료 재집계")
    sliced.add_argument("result", type=Path)
    sliced.add_argument("--filters", default="{}", help="JSON: age_min, age_max, age_band, region, province, sex, stance, panel")
    sliced.add_argument("--reason-limit", type=int, default=3)
    trend = sub.add_parser("trend", help="공개 집계로 과거 추세 기준선 계산 (모델 호출 0회)")
    trend.add_argument("--history", type=Path, required=True)
    trend.add_argument("--question-id", required=True)
    trend.add_argument("--group", required=True)
    trend.add_argument("--definition-id", required=True)
    trend.add_argument("--target-year", type=int, required=True)
    trend.add_argument("--as-of", required=True, help="Prediction cutoff, YYYY-MM-DD")
    trend.add_argument("--method", choices=("last", "linear"), default="last")
    ledger = sub.add_parser("ledger", help="로컬 비용 장부 확인")
    ledger_sub = ledger.add_subparsers(dest="ledger_cmd", required=True)
    status = ledger_sub.add_parser("status", help="장부를 바꾸지 않는 요약")
    status.add_argument("--json", action="store_true")
    resolve = ledger_sub.add_parser("resolve", help="제공자 콘솔 확인 뒤 사람이 장부 정산")
    resolve.add_argument("entry_id")
    resolve.add_argument("--amount", type=int, required=True)
    resolve.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "ledger":
            if args.ledger_cmd == "status":
                print(json.dumps(monthly.status(), ensure_ascii=False, indent=None if args.json else 2))
            else:
                result = monthly.resolve(args.entry_id, args.amount, args.reason, stream=sys.stdin, output=sys.stderr)
                print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.cmd == "slice-results":
            from .numbers import slice_results
            try:
                result = slice_results(json.loads(args.result.read_text(encoding="utf-8")), json.loads(args.filters), args.reason_limit)
            except (ValueError, TypeError, KeyError):
                raise service.RequestError("전체 결과와 재집계 필터 형식을 확인하세요.") from None
            print(public_rules.dumps(result))
            return 0
        if args.cmd == "trend":
            from .trend_baseline import predict
            try:
                rows = json.loads(args.history.read_text(encoding="utf-8"))
                if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                    raise ValueError("history_rows_required")
                result = predict(rows, question_id=args.question_id, group=args.group,
                                 definition_id=args.definition_id, target_year=args.target_year,
                                 as_of=args.as_of, method=args.method)
            except (ValueError, KeyError, TypeError, OverflowError):
                raise service.RequestError("과거 집계의 정의·공표일·확률과 입력 형식을 확인하세요.") from None
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0
        if args.cmd == "api":
            import uvicorn
            from .api import create_app
            uvicorn.run(create_app(), host="127.0.0.1", port=args.port)
            return 0
        if args.cmd == "mcp":
            from .mcp import main as mcp_main
            mcp_main()
            return 0
        limits = service.normalize_limits({k: getattr(args, k) for k in (
            "max_calls", "max_output_tokens", "max_retries", "max_concurrency", "max_cost_usd")})
        conditions = _load_conditions(args.conditions)
        baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
        text = args.policy.read_text(encoding="utf-8")
        preview = service.estimate(text, args.sample, i_confirm_public=args.i_confirm_public,
                                   limits=limits, conditions=conditions, decision_sample=args.decision_sample, baseline=baseline)
        monthly.quote(preview, limits.max_cost_usd)
        from dataclasses import asdict
        from . import cli_plans
        settings = dict(sample=args.sample, seed=args.seed, i_confirm_public=args.i_confirm_public,
                        limits=asdict(limits), conditions=conditions, decision_sample=args.decision_sample, baseline=baseline)
        if args.cmd == "estimate":
            print(public_rules.dumps(cli_plans.estimate(preview, text, settings)))
            return 0
        print(public_rules.NOTICE + "\n실행 전 예상: " + public_rules.dumps(preview), file=sys.stderr, flush=True)
        if mcp_setup.mock_mode():
            result = service.run_policy(text, **settings)
        else:
            with cli_plans.consent(args.plan_id, text, settings) as reservation:
                result = service.run_policy(text, **settings, reservation=reservation)
        body = public_rules.dumps(result) + "\n"
        if args.out:
            args.out.write_text(body, encoding="utf-8")
        else:
            print(body, end="")
        return 0
    except jev.JevError as exc:
        error = mcp_setup.error_payload(exc)
        print(public_rules.NOTICE + "\nerror: " + error["error"], file=sys.stderr)
        return 2
    except (llm.LLMError, budget.BudgetExceeded):
        print(public_rules.NOTICE + "\nerror: 모델 응답 처리 실패. 키·잔액·연결과 문안을 확인하세요.", file=sys.stderr)
        return 2
    except mcp_setup.SetupError as e:
        # Known local configuration errors contain no provider response or secret.
        print(f"{public_rules.NOTICE}\nerror: {mcp_setup.error_payload(e)['error']}", file=sys.stderr)
        return 2
    except (config.DataMissing, OSError, UnicodeDecodeError):
        print(public_rules.NOTICE + "\nerror: 파일·패널 자료 설정과 UTF-8 형식을 확인하세요.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
