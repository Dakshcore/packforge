"""The app's routes against the TS controllers: the same routes, public ones and success statuses.

NestJS guards every route unless it is marked @Public(); FastAPI protects only
routes that declare `ctx: CurrentCtx`. Forgetting it would silently make a
route public, so this walks every route of the real app and checks.

How the walk works: since FastAPI 0.13x, `app.include_router` no longer copies
a router's routes onto `app.routes`; it adds one wrapper per router, and the
wrapper works out each route's final path and dependencies (the router's own
plus the include's) when asked. `iter_route_contexts` asks. An earlier version
of this file looked for `APIRoute`s on `app.routes` directly, found none, and so
passed without checking anything; `test_the_walk_sees_every_route` now fails
if that ever happens again.
"""

import re
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel

from app.auth import current_ctx
from app.main import create_app
from app.schema import ApiIn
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

TS_CONTROLLERS = Path(__file__).resolve().parents[2] / "apps" / "api" / "src"
# jobs.controller.ts (POST /ai/artwork, GET /jobs/:id, GET /exports/:id/download) comes with
# the queue (prompt 10).
NOT_YET_PORTED = {"jobs.controller.ts"}
DECORATORS = re.compile(
    r"((?:@\w+\([^)]*\)\s*)+)"
)  # a run of decorators, e.g. `@Public() @Post("x") @HttpCode(200)`
ROUTE = re.compile(r"@(Get|Post|Put|Patch|Delete)\(\"([^\"]*)\"\)")
HTTP_CODE = re.compile(r"@HttpCode\((\d+)\)")


@dataclass(frozen=True)
class TsRoute:
    public: bool
    status: int  # what a success answers: @HttpCode, else NestJS's default (201 for POST, 200 otherwise)


def same_shape(path: str) -> str:
    """Path parameters written as {}, so `:orgId` (TS) and `{org_id}` (here) compare equal."""
    return re.sub(r":\w+|\{\w+\}", "{}", path)


def ts_routes() -> dict[tuple[str, str], TsRoute]:
    """(method, path) -> TsRoute for every route of the TS controllers, read from their source."""
    if not TS_CONTROLLERS.is_dir():
        pytest.skip("needs the TS API source (apps/api/src) next to backend/")
    routes = {}
    for source in sorted(TS_CONTROLLERS.glob("*.controller.ts")):
        if source.name in NOT_YET_PORTED:
            continue
        text = source.read_text()
        assert "@Controller()" in text, f"{source.name}: a controller prefix would change every path"
        for block in DECORATORS.findall(text):
            route = ROUTE.search(block)
            if route is None:
                continue
            method, path = route.group(1).upper(), same_shape("/" + route.group(2))
            code = HTTP_CODE.search(block)
            status = int(code.group(1)) if code else (201 if method == "POST" else 200)
            routes[(method, path)] = TsRoute("@Public()" in block, status)
    return routes


def app_routes() -> dict[tuple[str, str], Any]:
    """(method, path) -> the route as served (path and dependencies after include_router)."""
    app = create_app(make_settings())
    routes = {}
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            continue  # /docs and /openapi.json (development only)
        for method in route.methods:
            key = (method, same_shape(route.path))
            assert key not in routes, f"{method} {route.path} is defined twice"
            routes[key] = route
    return routes


def needs_auth(dependant: Dependant) -> bool:
    return any(d.call is current_ctx or needs_auth(d) for d in dependant.dependencies)


def test_the_walk_sees_every_route() -> None:
    assert len(app_routes()) >= len(ts_routes()) > 50


def test_every_route_but_the_public_ones_needs_auth() -> None:
    wrong = []
    for (method, path), route in app_routes().items():
        public = (method, path) in PUBLIC
        if needs_auth(route.dependant) == public:
            wrong.append(f"{method} {path}: {'public route needs auth' if public else 'no auth'}")
    assert wrong == []


def test_the_app_has_exactly_the_ts_routes() -> None:
    ts, here = ts_routes(), app_routes()
    assert sorted(set(ts) - set(here)) == [], "TS routes missing here"
    assert sorted(set(here) - set(ts)) == [], "routes here that the TS API does not have"


def test_the_public_list_is_the_ts_public_routes() -> None:
    ts = ts_routes()
    assert {key for key, route in ts.items() if route.public} == PUBLIC


def test_success_statuses_match_nestjs() -> None:
    ts = ts_routes()
    wrong = [
        f"{method} {path}: TS {ts[(method, path)].status}, here {route.status_code or 200}"
        for (method, path), route in app_routes().items()
        if (method, path) in ts and (route.status_code or 200) != ts[(method, path)].status
    ]
    assert wrong == []


# --- request bodies ---


def body_models() -> set[type[BaseModel]]:
    """Every Pydantic model a request body can contain, nested ones included."""
    found: set[type[BaseModel]] = set()

    def visit(annotation: Any) -> None:
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            if annotation not in found:
                found.add(annotation)
                for field in annotation.model_fields.values():
                    visit(field.annotation)
            return
        for arg in typing.get_args(annotation):
            visit(arg)

    for route in app_routes().values():
        for param in route.dependant.body_params:
            visit(param.field_info.annotation)
    return found


def test_request_bodies_read_only_the_camel_case_names() -> None:
    """zod knows only `unitPriceInr`; a body sending `unit_price_inr` must get 400, as in TS."""
    models = body_models()
    assert len(models) > 30
    assert sorted(m.__name__ for m in models if not issubclass(m, ApiIn)) == []
    assert sorted(m.__name__ for m in models if m.model_config.get("validate_by_name")) == []


def test_field_names_with_a_digit_have_an_explicit_alias() -> None:
    """Pydantic's to_camel("point3d") is "point3D", not the TS name "point3d"."""
    wrong = [
        f"{model.__name__}.{name} -> {field.alias}"
        for model in body_models()
        for name, field in model.model_fields.items()
        if re.search(r"\d[a-z]", name) and field.alias != name
    ]
    assert wrong == []
