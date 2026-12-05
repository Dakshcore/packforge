"""Base pieces for the request and response models every router uses.

ApiModel: Python code uses snake_case names (`template_code`); the JSON on the
wire uses camelCase (`templateCode`), like the TS API. Unknown fields in a
request are dropped silently, as zod does in the TS API. Request bodies use
ApiIn, which reads only the camelCase names.

    class DesignIn(ApiIn):
        template_code: str
        gsm: float

    DesignIn.model_validate({"templateCode": "STE", "gsm": 300, "junk": 1})
    # -> DesignIn(template_code="STE", gsm=300.0); "junk" is dropped

Timestamp: a datetime that is sent as "2026-12-05T09:30:12.345Z", the format
JavaScript's Date produces. Python's own format is different
("2026-12-05T09:30:12.345000"), and the frontend parses these strings.
"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, PlainSerializer
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=True,  # so Python code can build models by field name: DesignIn(template_code=...)
        serialize_by_alias=True,
        extra="ignore",
    )


class ApiIn(ApiModel):
    """Base for request bodies: only the camelCase names are read.

    ApiModel also accepts the Python names, which is handy in Python code but
    wrong on the wire: zod only knows `unitPriceInr`, so a request sending
    `unit_price_inr` is missing the field and gets 400. Every model a request
    body can contain must use this base (tests/test_route_auth.py checks).
    """

    model_config = ConfigDict(validate_by_name=False)


def iso_ms(value: datetime) -> str:
    """Format like JavaScript's Date.toISOString(): UTC, milliseconds, trailing Z.

    A datetime without a time zone is taken to be UTC already: Postgres stores
    the TS API's timestamps as TIMESTAMP(3) in UTC with no zone. Microseconds
    are cut to milliseconds, which is all a JavaScript date can hold.
    """
    if value.tzinfo is not None:
        value = value.astimezone(UTC)
    return (
        f"{value.year:04d}-{value.month:02d}-{value.day:02d}"
        f"T{value.hour:02d}:{value.minute:02d}:{value.second:02d}.{value.microsecond // 1000:03d}Z"
    )


# when_used="json": Python code still sees a datetime; only JSON output is formatted.
Timestamp = Annotated[datetime, PlainSerializer(iso_ms, return_type=str, when_used="json")]
