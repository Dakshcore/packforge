"""Every route needs a signed-in caller, except the public ones.

NestJS guards every route unless it is marked @Public(); FastAPI protects only
routes that declare `ctx: CurrentCtx`. Forgetting it would silently make a
route public, so this walks every route of the real app and checks.
"""

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.auth import current_ctx
from app.main import create_app
from tests.helpers import make_settings

# The @Public() routes of apps/api/src/*.controller.ts (CONTRACT.md marks them **Public**).
PUBLIC = {
    ("GET", "/health"),
    ("GET", "/templates"),
    ("GET", "/substrates"),
    ("GET", "/plans"),
    ("POST", "/webhooks/stripe"),
    ("POST", "/webhooks/razorpay"),
}


def needs_auth(dependant: Dependant) -> bool:
    return any(d.call is current_ctx or needs_auth(d) for d in dependant.dependencies)


def test_every_route_but_the_public_ones_needs_auth() -> None:
    app = create_app(make_settings())
    wrong = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue  # /docs and /openapi.json (development only)
        for method in route.methods:
            public = (method, route.path) in PUBLIC
            if needs_auth(route.dependant) == public:
                wrong.append(f"{method} {route.path}: {'public route needs auth' if public else 'no auth'}")
    assert wrong == []
