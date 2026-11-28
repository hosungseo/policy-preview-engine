"""Optional MCP plan and export operations, kept apart from the legacy job contract."""
from copy import deepcopy
from uuid import uuid4

from . import monthly, public_rules, review_export, service, mcp_setup, providers


def _planned_config(fn):
    from functools import wraps
    @wraps(fn)
    def wrapped(*args,**kwargs):
        try:
            selected=providers.resolve_config({'PP_LLM_PROVIDER':'mock'}) if mcp_setup.mock_mode() else providers.resolve_config()
        except providers.ProviderError:
            raise service.RequestError('공급사 설정이 바뀌었습니다. estimate로 새 견적을 요청하세요.') from None
        with providers.use_config(selected):
            return fn(*args,**kwargs)
    return wrapped


class RunExperience:
    def try_example(self, example="subway-free-ride"):
        state = mcp_setup.try_example(example)
        state["id"] = uuid4().hex
        with self._lock:
            self._runs[state["id"]] = state
        result = self.get(state["id"], view="summary")
        result["review_example"] = deepcopy(state["review_example"])
        result["summary"]["text"] += "\n" + state["review_example"]["text"]
        return result

    @providers.frozen_config
    def estimate(self, policy_text=None, sample=None, seed=None, i_confirm_public=None, limits=None, conditions=None, decision_sample=None, baseline=None, *, kind="ask", from_id=None, public_check=None, lenses=None):
        if kind != "ask":
            if any(v is not None for v in (sample, seed, i_confirm_public, conditions, decision_sample, baseline)):
                raise mcp_setup.SetupError("input_rejected")
            return self.estimate_review(policy_text, kind=kind, from_id=from_id, public_check=public_check, lenses=lenses, limits=limits)
        if any(v is not None for v in (from_id, public_check, lenses)):
            raise mcp_setup.SetupError("input_rejected")
        if policy_text is None:
            raise mcp_setup.SetupError("missing_policy_text")
        with self._lock:
            return self._plans.estimate(policy_text, service.DEFAULT_SAMPLE if sample is None else sample, 42 if seed is None else seed, False if i_confirm_public is None else i_confirm_public, limits, conditions, decision_sample, baseline)

    @_planned_config
    def start_planned(self, policy_text=None, sample=None, seed=None, i_confirm_public=None, limits=None, plan_id=None, conditions=None, decision_sample=None, baseline=None):
        credentials = service.Credentials.from_env()
        overrides = dict(policy_text=policy_text, sample=sample, seed=seed,
                         i_confirm_public=i_confirm_public, limits=limits, conditions=conditions, decision_sample=decision_sample, baseline=baseline)
        if plan_id is None:  # Existing callers may still use the legacy direct-start contract.
            return self.start(policy_text, service.DEFAULT_SAMPLE if sample is None else sample,
                              42 if seed is None else seed, credentials,
                              False if i_confirm_public is None else i_confirm_public, limits, conditions, decision_sample, baseline)
        with self._lock:
            settings, previous = self._plans.resolve(plan_id, overrides, credentials)
            if previous:
                state = self._runs[previous]
                return public_rules.envelope({"id": previous, "status": state["status"],
                    "plan_id": plan_id, "message": "이미 시작한 계획입니다. get_run으로 같은 작업을 조회하세요."})
            if settings.get("kind") in {"review", "law_check"}:
                return self.start_review(plan_id, settings)
            mcp_setup.preflight(credentials)
            # Reserve and bind atomically; _run waits for this lock before updating state.
            run_id = uuid4().hex
            initial = public_rules.envelope({"id": run_id, "status": "queued",
                "mode": "mock" if mcp_setup.mock_mode() else "real",
                **({"result_label": mcp_setup.TRIAL_LABEL, "trial_notice": mcp_setup.TRIAL_NOTICE} if mcp_setup.mock_mode() else {}),
                "estimate": service.estimate(settings["policy_text"], settings["sample"],
                    i_confirm_public=settings["i_confirm_public"], limits=settings["limits"], conditions=settings["conditions"], decision_sample=settings["decision_sample"], baseline=settings["baseline"])})
            reservation = monthly.reserve("ask", settings["limits"]["max_cost_usd"], run_id=run_id)
            if reservation:
                self._run_locks[run_id] = reservation.handle
            self._runs[run_id] = initial
            self._plans.items[plan_id]["run_id"] = run_id
            try:
                self._pool.submit(self._run, run_id, settings["policy_text"], settings["sample"],
                                  settings["seed"], credentials, settings["i_confirm_public"], settings["limits"], deepcopy(settings["conditions"]), settings["decision_sample"], deepcopy(settings["baseline"]), reservation)
            except BaseException:
                self._enqueue_failed(run_id, reservation)
                self._plans.items[plan_id]["run_id"] = None
                raise
            return deepcopy(initial)

    def _stage(self, run_id, stage):
        with self._lock:
            self._runs[run_id]["stage"] = stage

    def save_review(self, run_id, path=None):
        if run_id.startswith("cs_"):
            return review_export.save_case(run_id, path)
        return review_export.save(self.get(run_id), path)

