"""Parts of app/auth/clerk.py the recorded Clerk fixture does not reach.

Mainly what happens when many requests need Clerk's keys at once: they must
share one fetch (Clerk does the same), and one request giving up must not
cancel the fetch the others are waiting for.
"""

import asyncio
import base64
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.auth.clerk import (
    ClerkTokenError,
    ClerkTokenVerifier,
    b64url_decode,
    clear_jwks_cache,
    jwk_from_pem,
)

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_JWK = {
    **jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True),
    "kid": "ins_1",
    "alg": "RS256",
}


def token(kid: str = "ins_1") -> str:
    now = int(time.time())
    claims = {"sub": "user_1", "exp": now + 60, "iat": now - 5}
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": kid, "cat": "cl_B7d4PD111AAA"})


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    clear_jwks_cache()


class SlowClerk:
    """A JWKS endpoint that answers after `delay` seconds, `status` and all."""

    def __init__(self, delay: float = 0.05, status: int = 200) -> None:
        self.delay = delay
        self.status = status
        self.calls = 0

    async def serve(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.status != 200:
            return httpx.Response(self.status, json={"errors": [{"code": "internal"}]})
        return httpx.Response(200, json={"keys": [PUBLIC_JWK]})

    def verifier(self) -> ClerkTokenVerifier:
        return ClerkTokenVerifier(
            secret_key="fake_secret",
            jwt_key=None,
            authorized_parties=[],
            api_url="https://api.clerk.test",
            transport=httpx.MockTransport(self.serve),
            retry_delay_ms=0,
        )


async def test_concurrent_requests_share_one_key_fetch() -> None:
    clerk = SlowClerk()
    verifier = clerk.verifier()
    results = await asyncio.gather(*(verifier.verify(token()) for _ in range(10)))
    assert [r["sub"] for r in results] == ["user_1"] * 10
    assert clerk.calls == 1
    await verifier.verify(token())  # cached now
    assert clerk.calls == 1


async def test_a_failed_fetch_fails_every_waiter_and_is_retried_next_time() -> None:
    clerk = SlowClerk(delay=0.01, status=503)
    verifier = clerk.verifier()
    results = await asyncio.gather(*(verifier.verify(token()) for _ in range(4)), return_exceptions=True)
    assert all(isinstance(r, ClerkTokenError) and r.reason == "jwk-remote-failed-to-load" for r in results)
    assert clerk.calls == 5  # one fetch, tried 5 times, shared by all 4 requests
    clerk.status = 200
    assert (await verifier.verify(token()))["sub"] == "user_1"
    assert clerk.calls == 6


async def test_a_cancelled_request_does_not_cancel_the_shared_fetch() -> None:
    clerk = SlowClerk(delay=0.1)
    verifier = clerk.verifier()
    first = asyncio.create_task(verifier.verify(token()))
    second = asyncio.create_task(verifier.verify(token()))
    await asyncio.sleep(0.02)
    first.cancel()  # e.g. the client hung up
    assert (await second)["sub"] == "user_1"
    with pytest.raises(asyncio.CancelledError):
        await first
    assert clerk.calls == 1


async def test_an_unknown_kid_fetches_again_every_time() -> None:
    clerk = SlowClerk(delay=0)
    verifier = clerk.verifier()
    for expected_calls in (1, 2, 3):
        with pytest.raises(ClerkTokenError) as caught:
            await verifier.verify(token(kid="ins_unknown"))
        assert caught.value.reason == "jwk-kid-mismatch"
        assert clerk.calls == expected_calls


async def test_secret_keys_have_separate_caches() -> None:
    clerk = SlowClerk(delay=0)
    one, two = clerk.verifier(), clerk.verifier()
    two.secret_key = "another_fake_secret"
    await one.verify(token())
    await two.verify(token())
    assert clerk.calls == 2


# --- decoding ---


@pytest.mark.parametrize(
    ("text", "data"),
    [
        ("", b""),
        ("YQ", b"a"),
        ("YWI", b"ab"),
        ("YWJj", b"abc"),
        ("YQ==", b"a"),
        ("YQ=", b"a"),
        ("-_8", b"\xfb\xff"),
    ],
)
def test_base64url_decoding(text: str, data: bytes) -> None:
    assert b64url_decode(text) == data


@pytest.mark.parametrize(
    "text",
    [
        "YR",  # leftover bits that are not zero
        "Y",  # 6 bits: not even one byte
        "YWJjZ",  # the same, after whole bytes
        "YQ+/",  # "+" and "/" belong to standard base64, not base64url
        "Y Q",
        "Y=Q",  # "=" only counts at the end
    ],
)
def test_base64url_refuses_what_clerk_refuses(text: str) -> None:
    with pytest.raises(ValueError):
        b64url_decode(text)


def test_python_base64_would_have_accepted_them() -> None:
    """Why the module has its own decoder: Python's accepts both of these."""
    assert base64.urlsafe_b64decode("YR==") == b"a"
    assert base64.b64decode("Y Q==") == b"a"


# --- keys ---


def test_p256_jwt_key_becomes_an_es256_jwk() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    jwk = jwk_from_pem(pem.decode())
    expected = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    assert (jwk["kty"], jwk["crv"], jwk["alg"], jwk["x"], jwk["y"]) == (
        "EC",
        "P-256",
        "ES256",
        expected["x"],
        expected["y"],
    )


def test_other_curves_are_refused() -> None:
    key = ec.generate_private_key(ec.SECP384R1())
    pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    # Not the P-256 prefix, so Clerk reads it as an RSA key: a modulus of garbage that verifies nothing.
    assert jwk_from_pem(pem.decode())["kty"] == "RSA"


def test_rsa_jwt_key_becomes_the_same_modulus() -> None:
    pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    jwk = jwk_from_pem(pem.decode())
    assert (jwk["n"], jwk["e"], jwk["alg"]) == (PUBLIC_JWK["n"], "AQAB", "RS256")
