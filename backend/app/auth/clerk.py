"""Clerk session tokens, checked the way @clerk/backend's verifyToken checks them.

The TS API calls `verifyToken(token, {secretKey?, jwtKey?, authorizedParties?})`
from @clerk/backend 3.35.1 (apps/api/src/common.ts). This module repeats what
that library does, step for step, so both APIs accept exactly the same tokens.
tests/test_clerk_fixtures.py checks it against verdicts recorded from the
library itself (tools/dump_clerk_fixtures.mjs). PyJWT does the cryptography:
loading keys and checking signatures. The rest is Clerk's own rules, which
differ from PyJWT's defaults in small ways that decide whether a token passes:

1. The token must be three base64url parts. Clerk's decoder refuses characters
   outside the alphabet and leftover bits that are not zero; Python's base64
   module skips the first and ignores the second. Trailing "=" are allowed and
   stay part of what was signed.
2. The header must say it is a session token (`cat`), may only say `typ: "JWT"`,
   and must use RS256, RS384, RS512 or ES256.
3. Which key:
   - CLERK_JWT_KEY (a PEM public key) is not parsed as a certificate. Clerk cuts
     a fixed prefix and suffix off the text and takes the rest as the RSA
     modulus, so only 2048-bit RSA keys with exponent 65537 (Clerk's own) or
     P-256 EC keys work, and an RSA key only verifies RS256. See `jwk_from_pem`.
   - Otherwise CLERK_SECRET_KEY fetches Clerk's public keys (JWKS) and picks one
     by the token's `kid`. They are cached for 5 minutes per secret key; an
     unknown kid fetches again.
   - With both, the local key is used unless it cannot verify the token's
     algorithm; then the JWKS is used.
4. Claims: `sub` must be a string; `azp` must be one of the authorized parties
   when any are configured (a missing azp fails); `exp` is required, `nbf` and
   `iat` are optional, all with 5 seconds of clock skew. The audience and
   issuer are not checked (the API passes neither).

Times follow JavaScript's Date: seconds are cut to whole seconds, and a time
outside Date's range (±8.64e15 ms) becomes NaN, which never compares as
expired. So `"exp": 1e400` never expires. Only Clerk can sign tokens, so this
cannot be abused, but it is what the TS API does (PORTING_NOTES.md, prompt 6).
"""

import asyncio
import base64
import json
import logging
import math
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from app.domain.shared.js import UNDEFINED, js_double, js_string, js_truthy

ALGORITHMS = ("RS256", "RS384", "RS512", "ES256")
# The key type (and curve) each algorithm needs.
_KEY_TYPE = {"RS256": ("RSA", None), "RS384": ("RSA", None), "RS512": ("RSA", None), "ES256": ("EC", "P-256")}
SESSION_TOKEN_CATEGORY = "cl_B7d4PD111AAA"
JWT_TEMPLATE_CATEGORY = "cl_B7d4PD222AAA"
CLOCK_SKEW_MS = 5_000

API_URL = "https://api.clerk.com"
API_VERSION = "v1"
# Sent as the Clerk-API-Version header, as @clerk/backend 3.35.1 does.
CLERK_API_VERSION = "2026-05-12"
JWKS_CACHE_MS = 5 * 60 * 1000
# Clerk retries a failed key fetch up to 5 attempts, waiting 125 ms, 250 ms,
# 500 ms and 1 s between them, each stretched by a random 0-100% (jitter).
FETCH_ATTEMPTS = 5
# Clerk's fetch has no timeout at all; a hung request would hold every
# sign-in waiting on it. 10 s per attempt is our addition (PORTING_NOTES.md).
FETCH_TIMEOUT_SECONDS = 10.0
# Clerk sends "@clerk/backend@3.35.1"; we name ourselves instead.
USER_AGENT = "packforge-api (python)"

logger = logging.getLogger(__name__)
_warned_about_jwt_key = False

# JavaScript's Date holds times up to ±8.64e15 ms from 1970; beyond that it is NaN.
_MAX_DATE_MS = 8.64e15


class ClerkTokenError(Exception):
    """The token is not accepted. `reason` uses Clerk's reason names (for logs and tests)."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


# --- decoding ---

_B64URL_CODES = {char: value for value, char in enumerate(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)}  # fmt: skip


def b64url_decode(text: str) -> bytes:
    """Clerk's base64url decoder in "loose" mode (rfc4648 parse with loose: true).

    Trailing "=" are dropped; any other character outside the alphabet, a
    length that leaves 6 or more bits over, or leftover bits that are not zero
    is an error. Python's base64 module would skip bad characters and ignore
    the leftover bits, accepting texts Clerk refuses.
    """
    end = len(text)
    while end and text[end - 1] == "=":
        end -= 1
    out = bytearray()
    bits = 0
    buffer = 0
    for char in text[:end]:
        value = _B64URL_CODES.get(char)
        if value is None:
            raise ValueError("Invalid character " + char)
        buffer = ((buffer << 6) | value) & 0xFFFF  # only the low bits are ever read
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((buffer >> bits) & 0xFF)
    if bits >= 6 or (buffer << (8 - bits)) & 0xFF:
        raise ValueError("Unexpected end of data")
    return bytes(out)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")  # JSON.parse refuses NaN and Infinity


def _decode_json(data: bytes) -> Any:
    """TextDecoder then JSON.parse: a leading byte order mark is dropped, bad UTF-8 becomes U+FFFD."""
    return json.loads(data.decode("utf-8-sig", errors="replace"), parse_constant=_reject_constant)


@dataclass(frozen=True)
class DecodedToken:
    header: dict[str, Any]
    payload: dict[str, Any]
    signature: bytes
    # What was signed: the first two parts exactly as sent, joined by ".".
    signing_input: bytes


def decode_token(token: str) -> DecodedToken:
    """Clerk's decodeJwt: three parts, each decodable, header and payload JSON objects."""
    parts = token.split(".")
    if len(parts) != 3:
        raise ClerkTokenError("token-invalid", "Invalid JWT form: expected three parts.")
    raw_header, raw_payload, raw_signature = parts
    try:
        header = _decode_json(b64url_decode(raw_header))
        payload = _decode_json(b64url_decode(raw_payload))
        signature = b64url_decode(raw_signature)
    except ValueError as error:
        raise ClerkTokenError("token-invalid", "Invalid JWT form. " + str(error)) from error
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise ClerkTokenError("token-invalid", "Invalid JWT form. Header and payload must be objects.")
    # Latin-1 keeps every character of an ASCII token as one byte; a non-ASCII
    # token has already failed to decode above.
    return DecodedToken(header, payload, signature, (raw_header + "." + raw_payload).encode("latin-1"))


# --- keys ---

_PEM_HEADER = "-----BEGIN PUBLIC KEY-----"
_PEM_TRAILER = "-----END PUBLIC KEY-----"
_RSA_PREFIX = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA"
_RSA_SUFFIX = "IDAQAB"
_P256_SPKI_PREFIX = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE"
_P256_SPKI_LENGTH = 27 + 64
_PEM_ARMOR = re.compile(r"-----BEGIN.*?-----|-----END.*?-----")
_WHITESPACE_OR_ESCAPED_NEWLINE = re.compile(r"\\n|\s")


_BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _atob(text: str) -> bytes:
    """JavaScript's atob (forgiving base64): whitespace skipped, padding optional, leftover bits ignored."""
    text = re.sub(r"[\t\n\f\r ]", "", text)
    if len(text) % 4 == 0:
        text = text.removesuffix("=").removesuffix("=")
    if len(text) % 4 == 1 or re.search(r"[^A-Za-z0-9+/]", text):
        raise ValueError("invalid base64")
    out = bytearray()
    bits = buffer = 0
    for char in text:
        buffer = ((buffer << 6) | _BASE64.index(char)) & 0xFFFF
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((buffer >> bits) & 0xFF)
    return bytes(out)


def jwk_from_pem(pem: str) -> dict[str, Any]:
    """Clerk's loadClerkJwkFromPem: turns CLERK_JWT_KEY into a JWK, by text surgery, as Clerk does.

    For RSA, Clerk removes the fixed DER prefix and suffix of a 2048-bit key with
    exponent 65537 from the base64 text (first occurrence each) and treats the
    rest as the modulus. Any other RSA key (4096 bits, PKCS#1 "RSA PUBLIC KEY"
    armor) yields a wrong modulus, so every token then fails, in both APIs.
    The JWK is pinned to RS256 (ES256 for a P-256 key).
    """
    body = _WHITESPACE_OR_ESCAPED_NEWLINE.sub(
        "", pem.replace(_PEM_HEADER, "", 1).replace(_PEM_TRAILER, "", 1)
    )
    if body.startswith(_P256_SPKI_PREFIX):
        try:
            spki = _atob(_PEM_ARMOR.sub("", body))
        except ValueError:
            spki = b""
        if len(spki) != _P256_SPKI_LENGTH:
            raise ClerkTokenError(
                "jwk-failed-to-resolve",
                "Unsupported public key type for jwtKey. Expected an RSA or P-256 (ES256) public key.",
            )
        point = spki[-64:]
        return {
            "kty": "EC", "crv": "P-256", "alg": "ES256",
            "x": _b64url_encode(point[:32]), "y": _b64url_encode(point[32:]),
        }  # fmt: skip
    modulus = body.replace(_RSA_PREFIX, "", 1).replace(_RSA_SUFFIX, "", 1).replace("+", "-").replace("/", "_")
    return {"kty": "RSA", "alg": "RS256", "n": modulus, "e": "AQAB"}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def key_fits_algorithm(key: dict[str, Any], alg: Any) -> bool:
    """Clerk's isKeyCompatibleWithAlgorithm: right key type (and curve), and the key's alg if it names one."""
    if alg not in ALGORITHMS:
        return False
    kty, crv = _KEY_TYPE[alg]
    return (
        key.get("kty") == kty
        and (crv is None or key.get("crv") == crv)
        and ("alg" not in key or key["alg"] == alg)
    )


def _signature_is_valid(token: DecodedToken, key: dict[str, Any]) -> bool:
    """Clerk's hasValidSignature. Raises when the key cannot be loaded (WebCrypto's importKey fails)."""
    alg = token.header["alg"]
    if not key_fits_algorithm(key, alg):
        return False
    # Checks WebCrypto makes when importing a JWK for verifying.
    if "use" in key and key["use"] != "sig":
        raise ClerkTokenError("token-verification-failed", "key is not for signatures")
    ops = key.get("key_ops")
    if ops is not None and (not isinstance(ops, list) or "verify" not in ops):
        raise ClerkTokenError("token-verification-failed", "key_ops does not allow verify")
    if "d" in key:
        raise ClerkTokenError("token-verification-failed", "a private key cannot verify")
    algorithm = jwt.get_algorithm_by_name(alg)
    try:
        public_key = algorithm.from_jwk(key)
    except Exception as error:  # any import failure means the token is refused
        raise ClerkTokenError("token-verification-failed", f"key could not be loaded: {error}") from error
    return bool(algorithm.verify(token.signing_input, public_key, token.signature))


# --- remote keys (JWKS) ---


@dataclass
class _JwksCache:
    keys: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_updated_ms: float = 0
    refresh: "asyncio.Future[None] | None" = None


# One cache per API URL, version and secret key, for the whole process, as in
# @clerk/backend (a module-level Map). Tests clear it with clear_jwks_cache().
_JWKS_CACHES: dict[str, _JwksCache] = {}


def clear_jwks_cache() -> None:
    _JWKS_CACHES.clear()


class ClerkTokenVerifier:
    """Verifies Clerk session tokens. One per app; the key cache is shared process-wide.

    `api_url`, `transport`, `clock_ms` and `retry_delay_ms` exist for tests.
    """

    def __init__(
        self,
        *,
        secret_key: str | None,
        jwt_key: str | None,
        authorized_parties: list[str],
        api_url: str = API_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        clock_ms: Callable[[], float] | None = None,
        retry_delay_ms: float = 125,
    ) -> None:
        self.secret_key = secret_key
        self.jwt_key = jwt_key
        self.authorized_parties = authorized_parties
        self.api_url = api_url
        self._transport = transport
        self._clock_ms = clock_ms or (lambda: float(int(time.time() * 1000)))
        self._retry_delay_ms = retry_delay_ms

    async def verify(self, token: str) -> dict[str, Any]:
        """The token's claims, or ClerkTokenError (verifyToken's steps, in its order)."""
        decoded = decode_token(token)
        if decoded.header.get("cat") not in (SESSION_TOKEN_CATEGORY, JWT_TEMPLATE_CATEGORY):
            raise ClerkTokenError("token-invalid", "Invalid session token category.")
        if not self.jwt_key and not self.secret_key:
            raise ClerkTokenError("jwk-failed-to-resolve", "Failed to resolve JWK during verification.")
        key = await self._verification_key(decoded.header)
        return self._verify_jwt(decoded, key)

    async def _verification_key(self, header: dict[str, Any]) -> dict[str, Any]:
        """Clerk's loadVerificationKey."""
        if not self.jwt_key:
            return await self._remote_key(header.get("kid", UNDEFINED))
        pinned = jwk_from_pem(self.jwt_key)
        alg = header.get("alg")
        if not self.secret_key or alg not in ALGORITHMS or key_fits_algorithm(pinned, alg):
            return pinned
        remote = await self._remote_key(header.get("kid", UNDEFINED))
        if key_fits_algorithm(remote, alg):
            _warn_once_about_jwt_key(alg)
        return remote

    def _verify_jwt(self, token: DecodedToken, key: dict[str, Any]) -> dict[str, Any]:
        """Clerk's verifyJwt: header, signature, then claims."""
        header, payload = token.header, token.payload
        if "typ" in header and header["typ"] != "JWT":
            raise ClerkTokenError("token-invalid", "Invalid JWT type.")
        if header.get("alg") not in ALGORITHMS:
            raise ClerkTokenError("token-invalid-algorithm", "Invalid JWT algorithm.")
        if not _signature_is_valid(token, key):
            raise ClerkTokenError("token-invalid-signature", "JWT signature is invalid.")
        if not isinstance(payload.get("sub"), str):
            raise ClerkTokenError("token-verification-failed", "Subject claim (sub) must be a string.")
        if self.authorized_parties:
            azp = payload.get("azp")
            if not js_truthy(azp) or azp not in self.authorized_parties:
                raise ClerkTokenError("token-invalid-authorized-parties", "Invalid azp claim.")
        now = self._clock_ms()
        early, late = now - CLOCK_SKEW_MS, now + CLOCK_SKEW_MS
        _check_time(payload, "exp", True, lambda ms: ms <= early, "token-expired")
        _check_time(payload, "nbf", False, lambda ms: ms > late, "token-not-active-yet")
        _check_time(payload, "iat", False, lambda ms: ms > late, "token-iat-in-the-future")
        return payload

    async def _remote_key(self, kid: Any) -> dict[str, Any]:
        """Clerk's loadClerkJWKFromRemote: cached keys, refetched when stale or the kid is unknown."""
        scope = f"{self.api_url}|{API_VERSION}|{self.secret_key or ''}"
        cache = self._cache(scope)
        # Clerk keeps keys in a plain JavaScript object, so `keys[kid]` looks up
        # String(kid): a missing kid looks for "undefined", the number 5 for "5".
        lookup = js_string(kid)
        if self._cache_has_expired(cache) or lookup not in cache.keys:
            if not self.secret_key:
                raise ClerkTokenError("jwk-remote-failed-to-load", "Failed to load JWKS.")
            if cache.refresh is None:
                # Requests that arrive while a fetch is running wait for that fetch.
                refresh = asyncio.ensure_future(self._refresh(cache))
                cache.refresh = refresh
                refresh.add_done_callback(lambda done: _finish_refresh(cache, done))
            await asyncio.shield(cache.refresh)
        jwk_ = cache.keys.get(lookup)
        if jwk_ is None:
            raise ClerkTokenError("jwk-kid-mismatch", f"No signing key in the JWKS matches kid={lookup!r}.")
        return jwk_

    def _cache(self, scope: str) -> _JwksCache:
        cache = _JWKS_CACHES.get(scope)
        if cache is None:
            # Clerk drops other stale caches only when it creates a new one.
            for other, entry in list(_JWKS_CACHES.items()):
                if self._cache_has_expired(entry):
                    del _JWKS_CACHES[other]
            cache = _JWKS_CACHES[scope] = _JwksCache()
        return cache

    def _cache_has_expired(self, cache: _JwksCache) -> bool:
        expired = self._clock_ms() - cache.last_updated_ms >= JWKS_CACHE_MS
        if expired:
            cache.keys = {}
        return expired

    async def _refresh(self, cache: _JwksCache) -> None:
        body = await self._fetch_with_retries()
        keys = body.get("keys") if isinstance(body, dict) else None
        if not isinstance(keys, list) or not keys:
            raise ClerkTokenError("jwk-remote-failed-to-load", "The JWKS endpoint has no signing keys.")
        fetched: dict[str, dict[str, Any]] = {}
        for key in keys:
            if key is None:
                # `null.kid` throws in JavaScript, failing the whole refresh.
                raise ClerkTokenError("jwk-remote-failed-to-load", "The JWKS has a null key.")
            # Entries without a kid (or that are not objects) are skipped.
            if isinstance(key, dict) and js_truthy(key.get("kid")):
                fetched[js_string(key["kid"])] = key
        cache.keys = fetched
        cache.last_updated_ms = self._clock_ms()

    async def _fetch_with_retries(self) -> Any:
        attempt = 0
        while True:
            try:
                return await self._fetch_jwks()
            except Exception:
                attempt += 1
                if attempt >= FETCH_ATTEMPTS:
                    raise
                delay_ms = self._retry_delay_ms * 2 ** (attempt - 1) * (1 + random.random())
                await asyncio.sleep(delay_ms / 1000)

    async def _fetch_jwks(self) -> Any:
        """GET <api>/v1/jwks with the secret key, as Clerk's fetchJWKSFromBAPI does."""
        headers = {
            "Authorization": f"Bearer {self.secret_key}",
            "Clerk-API-Version": CLERK_API_VERSION,
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        async with httpx.AsyncClient(transport=self._transport, timeout=FETCH_TIMEOUT_SECONDS) as client:
            response = await client.get(self.api_url.rstrip("/") + f"/{API_VERSION}/jwks", headers=headers)
        if response.status_code < 200 or response.status_code > 299:
            body = response.json()  # an error page that is not JSON fails here, as in Clerk
            errors = body.get("errors") if isinstance(body, dict) else None
            for error in errors if isinstance(errors, list) else []:
                if isinstance(error, dict) and error.get("code") == "clerk_key_invalid":
                    raise ClerkTokenError("secret-key-invalid", js_string(error.get("message", UNDEFINED)))
            raise ClerkTokenError(
                "jwk-remote-failed-to-load", f"Error loading Clerk JWKS with code={response.status_code}"
            )
        return response.json()


def _warn_once_about_jwt_key(alg: str) -> None:
    """Clerk logs this once per process; so do we."""
    global _warned_about_jwt_key
    if not _warned_about_jwt_key:
        _warned_about_jwt_key = True
        logger.warning(
            "Clerk: a token used %s, which CLERK_JWT_KEY cannot verify, so its key was loaded from JWKS."
            " If the instance's signing key changed, update CLERK_JWT_KEY.",
            alg,
        )


def _finish_refresh(cache: _JwksCache, done: "asyncio.Future[None]") -> None:
    if cache.refresh is done:
        cache.refresh = None
    if not done.cancelled():
        done.exception()  # marks a failure as seen; the waiting requests already got it


def _check_time(
    payload: dict[str, Any], claim: str, required: bool, fails: Callable[[float], bool], reason: str
) -> None:
    """One of Clerk's exp / nbf / iat checks: a number of seconds, compared as a JavaScript Date."""
    if claim not in payload:
        if required:
            raise ClerkTokenError("token-verification-failed", f"Invalid JWT {claim} claim. Expected number.")
        return
    value = payload[claim]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ClerkTokenError("token-verification-failed", f"Invalid JWT {claim} claim. Expected number.")
    ms = _date_ms(value)
    # A time outside Date's range is NaN, and every comparison with NaN is false.
    if ms is not None and fails(ms):
        raise ClerkTokenError(reason, f"JWT {claim} check failed.")


def _date_ms(seconds: int | float) -> float | None:
    """`new Date(0).setUTCSeconds(seconds)` in ms: whole seconds (cut toward zero), or None for NaN."""
    number = js_double(seconds)
    if not math.isfinite(number):
        return None
    ms = float(math.trunc(number)) * 1000
    return None if abs(ms) > _MAX_DATE_MS else ms
