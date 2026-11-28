"""Local HTTP adapter. Run one process; keys are headers or process environment only."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import public_rules, safety_gate, service, mcp_setup
from .jobs import Jobs


class PublicJSONResponse(JSONResponse):
    def render(self, content):
        data = content if isinstance(content, dict) else {"data": content}
        # Optional output gate (PP_SAFETY_GATE); off by default, then the response is unchanged.
        return public_rules.dumps(safety_gate.apply(data)).encode("utf-8")


class PolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_text: str | None = Field(default=None, min_length=1, max_length=service.MAX_CHARS)
    plan_id: str | None = None
    sample: StrictInt = Field(default=service.DEFAULT_SAMPLE, ge=1, le=service.MAX_SAMPLE)
    decision_sample: StrictInt | None = Field(default=None, ge=1, le=5000)
    baseline: dict | None = None
    i_confirm_public: StrictBool = False
    limits: dict | None = None
    conditions: dict | list[dict] | None = None
    seed: StrictInt = Field(default=42, ge=0, le=2147483647)


def create_app(jobs: Jobs | None = None) -> FastAPI:
    safety_gate.mode()  # an invalid PP_SAFETY_GATE stops startup instead of failing every response
    jobs = jobs or Jobs()

    @asynccontextmanager
    async def lifespan(app):
        yield
        jobs.close()

    app = FastAPI(title="정책 미리듣기", lifespan=lifespan, default_response_class=PublicJSONResponse)

    @app.middleware("http")
    async def loopback_only(request, call_next):
        import ipaddress
        host = request.client.host if request.client else ""
        if host != "testclient":
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = False
            if not local:
                return PublicJSONResponse(status_code=403, content={"detail": "localhost only"})
        return await call_next(request)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        return PublicJSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    @app.exception_handler(Exception)
    async def unexpected_error(request, exc):
        return PublicJSONResponse(status_code=500, content={"detail": "처리 실패: 서버 설정과 연결을 확인하세요."})

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        # Do not echo submitted values (including misplaced keys) in validation errors.
        return PublicJSONResponse(status_code=422, content={"detail": "Invalid request; use plan_id, policy_text, sample, decision_sample, baseline, seed, i_confirm_public, limits, conditions only. "
                                                     "API keys belong in headers or environment variables."})

    def request_keys(x_anthropic_api_key: str | None = Header(default=None),
              x_typesafe_api_key: str | None = Header(default=None),
              x_openai_api_key: str | None = Header(default=None),
              x_google_api_key: str | None = Header(default=None),
              x_upstage_api_key: str | None = Header(default=None)):
        env = service.Credentials.from_env()
        return service.Credentials(env.anthropic if x_anthropic_api_key is None else x_anthropic_api_key,
                                   env.typesafe if x_typesafe_api_key is None else x_typesafe_api_key,
                                   env.openai if x_openai_api_key is None else x_openai_api_key,
                                   env.gemini if x_google_api_key is None else x_google_api_key,
                                   env.upstage if x_upstage_api_key is None else x_upstage_api_key,
                                   env.local)

    @app.post("/estimate")
    def estimate(body: PolicyRequest, keys=Depends(request_keys)):
        try:
            with service.use_credentials(keys):
                return jobs.estimate(body.policy_text, body.sample, body.seed, i_confirm_public=body.i_confirm_public,
                                     limits=body.limits, conditions=body.conditions, decision_sample=body.decision_sample, baseline=body.baseline)
        except mcp_setup.SetupError as e:
            raise HTTPException(400, mcp_setup.error_payload(e)['error']) from None

    @app.post("/runs", status_code=202)
    def start(body: PolicyRequest, keys=Depends(request_keys)):
        try:
            if not body.plan_id and not mcp_setup.mock_mode():raise mcp_setup.SetupError('estimate_required')
            with service.use_credentials(keys):
                return jobs.start_planned(plan_id=body.plan_id,policy_text=body.policy_text,
                    **{key:getattr(body,key) for key in body.model_fields_set if key not in {'policy_text','plan_id'}})
        except mcp_setup.SetupError as e:
            raise HTTPException(400, mcp_setup.error_payload(e)['error']) from None

    @app.get("/runs/{run_id}")
    def get(run_id: str):
        if run_id.startswith("cs_"):
            raise HTTPException(404, "Unknown run id")
        try:
            return jobs.get(run_id)
        except (KeyError, mcp_setup.SetupError):
            raise HTTPException(404, "Unknown run id; runs are lost on restart") from None

    @app.post("/slice-results")
    def slice_results(body: dict):
        from .numbers import slice_results as aggregate
        try:
            if body.keys() - {"result", "id", "filters", "reason_limit"} or ("result" in body) == ("id" in body):
                raise ValueError("invalid slice request")
            result = jobs.get(body["id"], view="full") if "id" in body else body["result"]
            return aggregate(result, body.get("filters"), body.get("reason_limit", 3))
        except (ValueError, TypeError, KeyError):
            raise HTTPException(400, "Invalid slice request; use full result or run id and supported filters") from None

    return app
