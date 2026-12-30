from uuid import uuid4

import httpx
import pytest

from platform_core.config import PaymentSettings, Settings
from platform_core.main import create_app

FEEDBACK = {
    ("get", "/api/v1/assessments/admin/feedback"),
    ("get", "/api/v1/assessments/admin/feedback/{feedback_id}/transcript"),
}
BILLING = {
    ("get", "/api/v1/billing/admin/payment-issues"),
    ("post", "/api/v1/billing/admin/payment-issues/{issue_id}/resolve"),
    ("get", "/api/v1/billing/admin/plan-requests"),
    ("post", "/api/v1/billing/admin/plan-requests/{request_id}/close"),
    ("put", "/api/v1/billing/admin/workspaces/{workspace_id}/subscription"),
}


@pytest.mark.parametrize("single", [True, False])
async def test_admin_contract_matches_available_routes_and_authentication(single: bool) -> None:
    app = create_app(Settings(single_organization=single, payments=PaymentSettings(provider=None)))
    paths = app.openapi()["paths"]
    expected = FEEDBACK if single else FEEDBACK | BILLING
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as client:
            for method, route in sorted(FEEDBACK | BILLING):
                path = route.format(feedback_id=uuid4(), issue_id=uuid4(), request_id=uuid4(), workspace_id=uuid4())
                response = await client.request(method, path)
                if (method, route) not in expected:
                    assert response.status_code == 404
                    assert route not in paths
                    continue
                assert response.status_code == 401, (method, route)
                operation = paths[route][method]
                assert operation["security"]
                assert {"401", "403"} <= operation["responses"].keys(), (method, route)
    finally:
        await app.state.container.close()
