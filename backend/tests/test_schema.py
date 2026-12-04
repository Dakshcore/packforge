"""ApiModel (camelCase JSON) and Timestamp (JavaScript date format)."""

from datetime import UTC, datetime, timedelta, timezone

from app.schema import ApiModel, Timestamp, iso_ms


class Example(ApiModel):
    template_code: str
    panel_area_mm2: float = 0
    created_at: Timestamp | None = None


def test_reads_camel_case_and_snake_case() -> None:
    assert Example.model_validate({"templateCode": "STE"}).template_code == "STE"
    assert Example.model_validate({"template_code": "STE"}).template_code == "STE"


def test_writes_camel_case() -> None:
    assert Example(template_code="STE").model_dump(mode="json") == {
        "templateCode": "STE",
        "panelAreaMm2": 0,
        "createdAt": None,
    }


def test_unknown_fields_are_dropped() -> None:
    model = Example.model_validate({"templateCode": "STE", "junk": 1})
    assert "junk" not in model.model_dump()


def test_timestamp_is_javascripts_format() -> None:
    when = datetime(2026, 12, 5, 9, 30, 12, 345678)
    assert Example(template_code="STE", created_at=when).model_dump(mode="json")["createdAt"] == (
        "2026-12-05T09:30:12.345Z"
    )
    # Python code still sees a datetime; only JSON output is formatted.
    assert Example(template_code="STE", created_at=when).model_dump()["createdAt"] == when


def test_iso_ms_converts_zones_to_utc() -> None:
    india = timezone(timedelta(hours=5, minutes=30))
    assert iso_ms(datetime(2026, 12, 5, 15, 0, 0, tzinfo=india)) == "2026-12-05T09:30:00.000Z"
    assert iso_ms(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)) == "2026-01-02T03:04:05.000Z"
    assert iso_ms(datetime(999, 1, 2)) == "0999-01-02T00:00:00.000Z"
