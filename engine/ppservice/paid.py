"""The legacy web runner is off for v1; an operator flag is never a consent bypass."""
import os
from pp import mcp_setup,paid_boundary,budget


def require(role=None):
    if mcp_setup.mock_mode():return
    from pp import providers
    selected=providers.resolve_config()
    specs=[getattr(selected,role)] if role else [selected.sentence,selected.decision]
    if all(spec.provider=='mock' for spec in specs):return
    # Future operator integrations must supply an explicit consent-bound reservation.
    # Current web endpoints have no plan-id protocol and therefore cannot enable paid runs.
    if os.environ.get('PP_SERVICE_PAID')!='1':
        raise mcp_setup.SetupError('feature_disabled','웹 유료 실행은 v1에서 꺼져 있습니다. MCP의 비용 견적과 동의 경로를 이용하세요.')
    paid_boundary.require_reservation()
    if not getattr(budget.current(),'consented_service_plan',False):
        raise mcp_setup.SetupError('estimate_required')
