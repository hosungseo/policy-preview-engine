"""MCP review workflow; real execution remains closed until P3."""
from copy import deepcopy
from dataclasses import asdict
import json
import math
import os
from time import monotonic
from uuid import uuid4

from . import budget, case, fixes, lines, monthly, mcp_setup, pii_mask, prompts, public_rules, review_lenses, run_progress, service, summary_card
from .run_plans import environment


def estimate(policy_text=None, *, from_id=None, public_check=None, lenses=None, limits=None):
    requested = list(review_lenses.LENSES) if lenses is None else lenses
    if not isinstance(requested, list) or not requested or len(set(requested)) != len(requested) or any(l not in review_lenses.LENSES for l in requested):
        raise mcp_setup.SetupError("input_rejected")
    if (policy_text is None) == (from_id is None):
        raise mcp_setup.SetupError("missing_policy_text" if policy_text is None else "input_rejected")
    confirmation = fixes.public_check(public_check) if public_check is not None else None
    if from_id:
        case.identity(from_id, "v")
        with case.locked(from_id) as record:
            case.check_mode(record)
            record.check_review(from_id)
            policy_text = record.artifact(from_id, "v")["text"]
            confirmation = confirmation or record.confirmations(from_id)
    if confirmation is None:
        raise mcp_setup.SetupError("public_check_required")
    service.validate(policy_text, i_confirm_public=confirmation["i_confirm_public"])
    normalized = asdict(service.normalize_limits(limits))
    normalized["max_output_tokens"] = min(normalized["max_output_tokens"], 3000)
    mock = mcp_setup.mock_mode()
    rate = (0, 0) if mock else service.model_prices()["llm"]
    numbered = "\n".join(row["n"] + "|" + row["text"] for row in lines.split(policy_text))
    masked_text, masked, _ = pii_mask.mask(numbered)
    payloads = [[system + ("" if mock else public_rules.SYSTEM_RULES), prompt]
                for system, prompt in (prompts.review_lens(lens, masked_text) for lens in requested)]
    bounds = [budget.call_reservation("review_lens", payload, rate, limits=budget.Limits(**normalized)) for payload in payloads]
    high = math.ceil((math.fsum(bounds) + max(2, math.ceil(len(bounds) * .2)) * max(bounds)) * 10000) / 10000
    mid = sum((len(system) + len(prompt)) * rate[0] + min(1500, normalized["max_output_tokens"]) * rate[1] for system, prompt in payloads) / 1e6
    if normalized["max_cost_usd"] is not None and normalized["max_cost_usd"] < high:
        raise mcp_setup.SetupError("estimate_over_cap")
    normalized["max_cost_usd"] = high
    quote = dict(kind="review", mode="mock" if mock else "real", estimated_cost_usd=dict(low=mid / 2, mid=mid, high=high),
                 estimated_seconds=dict(low=1 if mock else 30, high=1 if mock else 120), masked=masked,
                 destinations=["외부 전송 없음(0원 체험)" if mock else "해외 서버 전송(Anthropic, 미국)"],
                 requires_consent=not mock, budget_limits=normalized,
                 **({"cap_check": {"mode": "mock_bypass"}, "trial_notice": mcp_setup.TRIAL_NOTICE} if mock else {}))
    monthly.quote(quote, high, case.identity(from_id)[0] if from_id else None)
    settings = dict(kind="review", policy_text=policy_text if from_id is None else None, from_id=from_id,
                    public_check=confirmation, lenses=requested, limits=normalized,
                    prompt_hash=case.digest(prompts.REVIEW_RULE + json.dumps(prompts.REVIEW_LENSES, ensure_ascii=False)), masked=masked)
    return quote, settings


class ReviewExperience:
    def estimate_review(self, policy_text=None, *, kind="review", from_id=None, public_check=None, lenses=None, limits=None):
        if kind in {"law_check", "reask"}:
            raise mcp_setup.SetupError("feature_disabled")
        if kind != "review":
            raise mcp_setup.SetupError("invalid_kind")
        quote, settings = estimate(policy_text, from_id=from_id, public_check=public_check, lenses=lenses, limits=limits)
        plan_id = uuid4().hex
        with self._lock:
            self._plans.items[plan_id] = dict(settings=settings, environment=environment(service.Credentials.from_env()), run_id=None, quote=quote)
        quote = {**quote, "plan_id": plan_id}
        return summary_card.review_response(quote)

    def start_review(self, plan_id, settings):
        # Called under Jobs._lock, then the case lock; the worker follows the same order.
        if not mcp_setup.mock_mode():
            raise mcp_setup.SetupError("feature_disabled")
        run_id = uuid4().hex
        version_id = settings["from_id"]
        if version_id is None:
            _, version_id = case.create(settings["policy_text"], settings["public_check"])
        with case.locked(version_id) as record:
            case.check_mode(record)
            record.check_review(version_id)
            record.data["pending_runs"].append(dict(run_id=run_id, kind="review", version_id=version_id, pid=os.getpid(), at=case.now()))
        initial = dict(id=run_id, kind="review", case_id=case.identity(version_id)[0], version_id=version_id, status="queued", mode="mock",
                       trial_notice=mcp_setup.TRIAL_NOTICE, estimate=self._plans.items[plan_id]["quote"])
        initial = summary_card.review_response(initial)
        self._runs[run_id] = initial
        self._plans.items[plan_id]["run_id"] = run_id
        try:
            self._pool.submit(self._run_review, run_id, version_id, deepcopy(settings))
        except Exception:
            with case.locked(version_id) as record:
                record.data["pending_runs"] = [r for r in record.data["pending_runs"] if r["run_id"] != run_id]
            self._runs.pop(run_id, None)
            self._plans.items[plan_id]["run_id"] = None
            raise
        return public_rules.envelope(deepcopy(initial))

    def _run_review(self, run_id, version_id, settings):
        with self._lock:
            self._runs[run_id].update(status="running", stage="preparing")
            self._started_at[run_id] = monotonic()
        try:
            with run_progress.track(lambda stage: self._stage(run_id, stage)):
                result = service.review_policy(case.load(version_id), settings["lenses"], service.normalize_limits(settings["limits"]))
            with self._lock, case.locked(version_id) as record:
                result.update(id=f"{record.data['id']}.rev{len(record.data['reviews']) + 1}", case_id=record.data["id"], version_id=version_id, run_id=run_id)
                number = max((r["number_range"][1] for r in record.data["reviews"] if r["version_id"] == version_id), default=0)
                start = number + 1
                for i, finding in enumerate(result["findings"], start=1):
                    number += 1
                    finding.update(id=f"f{i}", number=number)
                entry = {k: result[k] for k in ("id", "version_id", "run_id", "scope", "status", "full_pass")}
                entry.update(lenses_requested=settings["lenses"], lenses_ok=[l["id"] for l in result["lenses"] if l["status"] == "ok"],
                             lenses_missing=[l["id"] for l in result["lenses"] if l["status"] != "ok"], number_range=[start, number])
                record.data["reviews"].append(entry)
                record.data["pending_runs"] = [r for r in record.data["pending_runs"] if r["run_id"] != run_id]
                # State reads the persisted artifact; the summary is regenerated on retrieval.
                record.put(result)
                record.update_state()
                result = summary_card.review_response(result, record.data)
                self._runs[run_id].update(status="completed", result=result)
        except Exception as exc:
            with self._lock:
                self._runs[run_id].update(status="failed", **mcp_setup.error_payload(exc))
                with case.locked(version_id) as record:
                    record.data["pending_runs"] = [r for r in record.data["pending_runs"] if r["run_id"] != run_id]

    def apply_fixes(self, review_id, accept=None, reject=None, edited_text=None, redo_from=None, public_check=None):
        result = fixes.apply_fixes(review_id, accept, reject, edited_text, redo_from, public_check)
        return summary_card.review_response(result, case.load(result.get("case_id", result["id"])))

    def check_intent(self, from_id, release=None):
        return summary_card.review_response(fixes.check_intent(from_id, release))

    def get_artifact(self, value):
        data = case.load(value)
        index = case.load(case.identity(value)[0])
        if data.get("schema") == "pp.version/1":
            intent = next((row for row in reversed(index["intents"]) if row["version_id"] == value), None)
            if intent:
                data["intent"] = case.load(intent["id"])
        data = summary_card.review_response(data, index)
        return public_rules.envelope(dict(id=value, case_id=index["id"], kind="review", status="completed", result=data, summary=data["summary"], mode=index["mode"]))
