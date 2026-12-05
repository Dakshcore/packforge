"""Client for services/prepress, the PDF/X-4 converter (apps/api/src/prepress.ts).

The service (Ghostscript + pikepdf) converts a PDF to PDF/X-4 and verifies the
output before returning it. This client checks the version header again and
never falls back to the unconverted PDF: when the service is missing or fails,
the export fails ("No metadata-only PDF/X is ever produced").

Every failure is an HTTP error in shape B (CONTRACT.md section 8):
    501  PREPRESS_URL not set
    502  service unreachable, wrong answer, not a PDF/X-4
    503  the service answered 503 (it is up but cannot convert: no Ghostscript
         or ICC profile)

Differences from the TS code, all about wording or timing, none visible on the
happy path (PORTING_NOTES.md, prompt 8):
- Node's fetch reports every network failure as "fetch failed" and a timeout
  as "The operation was aborted due to timeout". httpx has its own messages,
  so they are translated to Node's words for the 502 text.
- The timeout is one deadline for the whole exchange, like AbortSignal.timeout:
  it covers connecting, sending, and reading the answer.
"""

import asyncio
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.config import Settings
from app.domain.shared.js import js_trim
from app.errors import PlainHttpError

# Node's own error texts for a failed fetch (see the module docstring).
_NODE_FETCH_FAILED = "fetch failed"
_NODE_TIMEOUT = "The operation was aborted due to timeout"

# encodeURIComponent leaves letters, digits and - _ . ! ~ * ' ( ) as they are.
# urllib's quote() always keeps letters, digits and - _ . ~; the rest go here.
_URI_COMPONENT_SAFE = "!*'()"


@dataclass(frozen=True)
class PdfX4Result:
    pdf: bytes
    output_intent: str
    press_standard: bool


def prepress_url(settings: Settings) -> str | None:
    """PREPRESS_URL trimmed, with one trailing "/" removed; None when it is not set.

    Like the TS code, a URL of just "/" becomes "" (empty, so also "not set"):
    callers test it for truthiness, never against None.
    """
    url = js_trim(settings.prepress_url or "")
    return url.removesuffix("/") if url else None


def encode_uri_component(text: str) -> str:
    """JavaScript's encodeURIComponent for ordinary text (UTF-8, then %XX)."""
    return quote(text, safe=_URI_COMPONENT_SAFE)


def _js_slice(text: str, end: int) -> str:
    """text.slice(0, end) in JavaScript: counts UTF-16 units, so it can split an emoji in half."""
    encoded = text.encode("utf-16-le", "surrogatepass")  # two bytes per UTF-16 unit
    if len(encoded) <= 2 * end:
        return text
    return encoded[: 2 * end].decode("utf-16-le", "surrogatepass")


async def convert_to_pdf_x4(
    settings: Settings, pdf: bytes, title: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> PdfX4Result:
    """Send `pdf` to the prepress service and return the converted PDF/X-4.

    `title` goes into the query string (the export's file name base). The
    request is a multipart form with one file, `pdf_file` = proof.pdf.
    `transport` is for tests.
    """
    base = prepress_url(settings)
    if not base:
        raise PlainHttpError(
            501,
            "PDF/X-4 export needs the prepress service: set PREPRESS_URL."
            " No metadata-only PDF/X is ever produced.",
        )
    # `PREPRESS_PROFILE || "generic-fogra39"`: an empty profile means the default.
    profile = settings.prepress_profile or "generic-fogra39"
    url = base + "/pdfx?profile=" + encode_uri_component(profile) + "&title=" + encode_uri_component(title)
    # AbortSignal.timeout(ms) in TS: one deadline for everything below.
    deadline = asyncio.get_running_loop().time() + settings.prepress_timeout_ms / 1000
    # trust_env=False: Node's fetch ignores HTTP(S)_PROXY, so this does too.
    # follow_redirects: Node's fetch follows redirects (up to 20), so this does too.
    async with httpx.AsyncClient(
        timeout=None, trust_env=False, follow_redirects=True, transport=transport
    ) as client:
        request = client.build_request("POST", url, files={"pdf_file": ("proof.pdf", pdf, "application/pdf")})
        # Only the request itself is covered by "unreachable", as in TS: there
        # `fetch()` is inside the try and reading the body is not. A timeout
        # while reading the body is therefore a plain crash (500) in both.
        try:
            async with asyncio.timeout_at(deadline):
                response = await client.send(request, stream=True)
        except TimeoutError as exc:
            raise PlainHttpError(502, f"prepress service unreachable at {base}: {_NODE_TIMEOUT}") from exc
        except httpx.HTTPError as exc:
            raise PlainHttpError(
                502, f"prepress service unreachable at {base}: {_NODE_FETCH_FAILED}"
            ) from exc
        try:
            if not response.is_success:
                async with asyncio.timeout_at(deadline):
                    body = await response.aread()
                # res.text(): UTF-8, a leading byte order mark dropped, bad bytes as U+FFFD.
                detail = _js_slice(body.decode("utf-8-sig", errors="replace"), 2000)
                raise PlainHttpError(
                    503 if response.status_code == 503 else 502,
                    f"prepress conversion failed (HTTP {response.status_code}): {detail}",
                )
            if response.headers.get("x-pdfx-version") != "PDF/X-4":
                raise PlainHttpError(
                    502, "prepress service returned a PDF without the PDF/X-4 version marker"
                )
            async with asyncio.timeout_at(deadline):
                converted = await response.aread()
        finally:
            await response.aclose()
    if converted[:5] != b"%PDF-":
        raise PlainHttpError(502, "prepress service returned something that is not a PDF")
    return PdfX4Result(
        pdf=converted,
        output_intent=response.headers.get("x-output-intent") or "",
        press_standard=response.headers.get("x-press-standard") == "true",
    )
