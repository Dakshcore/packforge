"""S3 export storage (app/services/storage.py), against the stub in tests/s3stub.py."""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.services.storage import Storage
from tests.helpers import make_settings
from tests.s3stub import s3_stub

# Obviously fake keys, as in the TS e2e test.
S3 = {
    "s3_bucket": "packforge-exports",
    "s3_force_path_style": "true",
    "s3_region": "us-east-1",
    "s3_access_key_id": "test",
    "s3_secret_access_key": "test",
}


def test_storage_is_off_without_a_bucket() -> None:
    assert not Storage(make_settings()).enabled
    # A bucket of only spaces is no bucket: the TS code trims the variable.
    assert not Storage(make_settings(s3_bucket="  ")).enabled


async def test_put_uploads_the_file_and_the_link_downloads_it() -> None:
    with s3_stub() as stub:
        storage = Storage(make_settings(s3_endpoint=stub.url, **S3))
        assert storage.enabled
        await storage.put("exports/org-1/abc.svg", b"<svg/>", "image/svg+xml")
        stored = stub.objects["packforge-exports/exports/org-1/abc.svg"]
        assert (stored.body, stored.content_type) == (b"<svg/>", "image/svg+xml")
        # Signed with the configured keys (Signature Version 4).
        method, path, headers = stub.requests[0]
        assert (method, path) == ("PUT", "/packforge-exports/exports/org-1/abc.svg")
        assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=test/")

        link = await storage.url("exports/org-1/abc.svg", "abc.svg")
        assert link["expiresInSeconds"] == 900
        async with httpx.AsyncClient() as client:
            got = await client.get(link["url"])
        assert got.status_code == 200
        assert got.content == b"<svg/>"
        assert got.headers["content-disposition"] == 'attachment; filename="abc.svg"'
        storage.close()


async def test_the_link_is_path_style_presigned_and_expires_after_the_ttl() -> None:
    storage = Storage(make_settings(s3_endpoint="http://s3.test:9090", s3_url_ttl_seconds=60, **S3))
    link = await storage.url("exports/o/x.pdf", 'we"ird.pdf')
    parts = urlsplit(link["url"])
    assert (parts.scheme, parts.netloc, parts.path) == (
        "http",
        "s3.test:9090",
        "/packforge-exports/exports/o/x.pdf",
    )
    query = parse_qs(parts.query)
    assert query["X-Amz-Expires"] == ["60"]
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    # Quotes are dropped so the name cannot end the quoted value early.
    assert query["response-content-disposition"] == ['attachment; filename="weird.pdf"']
    assert link["expiresInSeconds"] == 60


async def test_without_path_style_the_bucket_is_in_the_host_name() -> None:
    settings = make_settings(**{**S3, "s3_force_path_style": "TRUE"})  # only the exact value "true" counts
    link = await Storage(settings).url("k", "k")
    assert urlsplit(link["url"]).netloc == "packforge-exports.s3.amazonaws.com"


async def test_using_storage_that_is_off_is_an_error() -> None:
    storage = Storage(make_settings())
    with pytest.raises(RuntimeError, match="S3_BUCKET"):
        await storage.put("k", b"", "text/plain")
    with pytest.raises(RuntimeError, match="S3_BUCKET"):
        await storage.url("k", "k")
