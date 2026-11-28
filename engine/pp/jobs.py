"""Ephemeral run handles with persistent local EGM case artifacts."""
from __future__ import annotations

from .budget import ThreadPoolExecutor
from copy import deepcopy
from threading import Lock
from uuid import uuid4
from time import monotonic

from . import run_progress, summary_card
from .run_experience import RunExperience
from .run_plans import Plans
from .review_experience import ReviewExperience

from . import monthly, public_rules, service, mcp_setup, providers


class Jobs(ReviewExperience, RunExperience):
    def __init__(self):
        self._runs: dict[str, dict] = {}
        self._run_locks = {}
        # Startup recovery is fail closed for paid work, but must not prevent free tools.
        self._ledger_problem = None
        try:
            monthly.cleanup()
        except mcp_setup.SetupError as exc:
            self._ledger_problem = exc.code
        self._lock = Lock()
        self._plans = Plans()
        self._started_at = {}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pp-run")

    @providers.frozen_config
    def start(self, policy_text: str, sample: int = service.DEFAULT_SAMPLE, seed: int = 42,
              credentials: service.Credentials | None = None, i_confirm_public: bool = False, limits=None,
              conditions=None, decision_sample=None, baseline=None) -> dict:
        if not mcp_setup.mock_mode():raise mcp_setup.SetupError('estimate_required')
        service.validate(policy_text, sample, seed, i_confirm_public)
        limits = service.normalize_limits(limits)
        service.normalize_conditions(conditions)
        decision_sample = service.normalize_decision_sample(decision_sample)
        baseline = service.normalize_baseline(policy_text, baseline)
        credentials = credentials or service.Credentials.from_env()
        mcp_setup.preflight(credentials)
        run_id = uuid4().hex
        initial = public_rules.envelope({
            "id": run_id, "status": "queued",
            "mode": "mock" if mcp_setup.mock_mode() else "real",
            **({"result_label": mcp_setup.TRIAL_LABEL, "trial_notice": mcp_setup.TRIAL_NOTICE} if mcp_setup.mock_mode() else {}),
            "estimate": service.estimate(policy_text, sample, i_confirm_public=i_confirm_public,
                                         limits=limits, conditions=conditions, decision_sample=decision_sample, credentials=credentials, baseline=baseline),
        })
        with self._lock:
            reservation = monthly.reserve("ask", limits.max_cost_usd, run_id=run_id)
            if reservation:
                self._run_locks[run_id] = reservation.handle
            self._runs[run_id] = initial
            try:
                self._submit(self._run, run_id, policy_text, sample, seed, credentials, i_confirm_public,
                                  limits, deepcopy(conditions), decision_sample, deepcopy(baseline), reservation)
            except BaseException:
                self._enqueue_failed(run_id, reservation)
                raise
            return deepcopy(initial)

    def _submit(self, fn, *args):
        selected=providers.resolve_config({'PP_LLM_PROVIDER':'mock'}) if mcp_setup.mock_mode() else providers.resolve_config()
        with providers.use_config(selected):
            return self._pool.submit(fn,*args)

    def _run(self, run_id, policy_text, sample, seed, credentials, i_confirm_public, limits, conditions=None, decision_sample=None, baseline=None, reservation=None):
        with self._lock:
            self._runs[run_id] = {**self._runs[run_id], "status": "running", "stage": "preparing"}
            self._started_at[run_id] = monotonic()
        try:
            with run_progress.track(lambda stage: self._stage(run_id, stage)):
                result = service.run_policy(policy_text, sample=sample, seed=seed, credentials=credentials, i_confirm_public=i_confirm_public, limits=limits, conditions=conditions, decision_sample=decision_sample, baseline=baseline, **({"reservation": reservation} if reservation else {}))
            update = {"status": "completed", "result": result}
        except Exception as exc:
            update = {"status": "failed", **mcp_setup.error_payload(exc)}
            if hasattr(exc, "budget_snapshot"):
                update["budget"] = exc.budget_snapshot
        finally:
            # Service normally owns settlement; cover failures before entering it, too.
            if reservation and not reservation.handle.closed:
                try:
                    journal = reservation.path.with_suffix(".attempts.jsonl")
                    if journal.exists() and journal.stat().st_size == 0:
                        monthly.settle(reservation, {"cost_usd": 0, "attempts": []})
                finally:
                    reservation.close()
        with self._lock:
            self._run_locks.pop(run_id, None)
            self._runs[run_id] = {**self._runs[run_id], **update}

    def _enqueue_failed(self, run_id, reservation):
        if reservation:
            try:
                monthly.settle(reservation, {"cost_usd": 0, "attempts": []}, reason="enqueue_failed")
            finally:
                reservation.close()
        self._run_locks.pop(run_id, None)
        self._runs.pop(run_id, None)

    def get(self, run_id: str, view="full") -> dict:
        if view not in {"summary", "full"}:
            raise service.RequestError("view는 summary 또는 full이어야 합니다.")
        if run_id.startswith("cs_"):
            return self.get_artifact(run_id)
        with self._lock:
            if run_id not in self._runs:
                if run_id in self._plans.items:
                    raise mcp_setup.SetupError("plan_id_as_run_id")
                raise mcp_setup.SetupError("run_not_found")
            state = deepcopy(self._runs[run_id])
            started_at = self._started_at.get(run_id)
        state = run_progress.snapshot(state, started_at)
        if state.get("kind") in {"review", "law_check"}:
            if state["status"] == "completed":
                state["result"] = self.get_artifact(state["result"]["id"])["result"]
                state["summary"] = state["result"]["summary"]
            return summary_card.review_response(state) if state["status"] in {"queued", "running"} else state
        if state["status"] == "completed":
            state["save_notice"] = summary_card.SAVE_NOTICE.format(run_id=run_id)
        return summary_card.response(state) if view == "summary" else state

    def close(self):
        self._pool.shutdown(wait=True)
