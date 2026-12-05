"""Export files on S3 or any S3-compatible store (apps/api/src/storage.ts).

Off unless S3_BUCKET is set. Then each export is uploaded before it is
charged, and its answer carries a short-lived download link; GET
/exports/:id/download issues a fresh link later. Without S3_BUCKET exports
carry their content inline only.

boto3 is synchronous: every call to S3 runs in a worker thread
(`asyncio.to_thread`), so a slow upload does not stall other requests.

Settings, as in storage.ts:
    S3_BUCKET              turns storage on
    S3_REGION              default us-east-1
    S3_ENDPOINT            for S3-compatible stores (MinIO, R2, the dev mock)
    S3_FORCE_PATH_STYLE    "true": http://endpoint/bucket/key instead of http://bucket.endpoint/key
    S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY
                           both set: these keys; otherwise boto3's default chain
                           (instance role, AWS_* variables), as the AWS SDK does
    S3_URL_TTL_SECONDS     how long a download link works, default 900
"""

import asyncio
from typing import Any

import boto3
from botocore.config import Config

from app.config import Settings
from app.work.exports import DownloadLink


def _env(value: str | None) -> str:
    """`(process.env[name] ?? "").trim()`."""
    return (value or "").strip()


class Storage:
    """S3 storage for export files; `enabled` is False when S3_BUCKET is not set."""

    def __init__(self, settings: Settings) -> None:
        self.bucket = _env(settings.s3_bucket)
        self.ttl = settings.s3_url_ttl_seconds
        self._client: Any = None
        if not self.bucket:
            return
        key_id, secret = _env(settings.s3_access_key_id), _env(settings.s3_secret_access_key)
        options: dict[str, Any] = {"region_name": _env(settings.s3_region) or "us-east-1"}
        if _env(settings.s3_endpoint):
            options["endpoint_url"] = _env(settings.s3_endpoint)
        if key_id and secret:
            options["aws_access_key_id"] = key_id
            options["aws_secret_access_key"] = secret
        self._client = boto3.session.Session().client(
            "s3",
            config=Config(
                # The AWS SDK v3 always signs with Signature Version 4; boto3
                # would pick an older scheme for presigned links in some regions.
                signature_version="s3v4",
                s3={"addressing_style": "path" if _env(settings.s3_force_path_style) == "true" else "auto"},
            ),
            **options,
        )

    @property
    def enabled(self) -> bool:
        return self._client is not None

    async def put(self, key: str, body: bytes, content_type: str) -> None:
        if self._client is None:
            raise RuntimeError("S3 storage is not configured (S3_BUCKET)")
        await asyncio.to_thread(
            self._client.put_object, Bucket=self.bucket, Key=key, Body=body, ContentType=content_type
        )

    async def url(self, key: str, filename: str) -> DownloadLink:
        """A short-lived download link that saves under the original file name."""
        if self._client is None:
            raise RuntimeError("S3 storage is not configured (S3_BUCKET)")
        params = {
            "Bucket": self.bucket,
            "Key": key,
            # Quotes are dropped from the name so they cannot end the quoted value early.
            "ResponseContentDisposition": 'attachment; filename="' + filename.replace('"', "") + '"',
        }
        link = await asyncio.to_thread(
            self._client.generate_presigned_url, "get_object", Params=params, ExpiresIn=self.ttl
        )
        return {"url": link, "expiresInSeconds": self.ttl}

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
