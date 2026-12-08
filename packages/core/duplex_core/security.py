"""API keys and short-lived client session tokens (spec §15.1).

* API keys are organisation-scoped, shown once, and stored only as a SHA-256 hash.
* Client tokens are HS256 JWTs bound to one session. A browser only ever holds
  one of these; it never sees an API key or any inference endpoint.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

API_KEY_PREFIX = "dpx"
TOKEN_AUDIENCE = "duplex.realtime"
TOKEN_ISSUER = "duplex.api"


class AuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class GeneratedApiKey:
    plaintext: str
    prefix: str
    key_hash: str


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


def generate_api_key() -> GeneratedApiKey:
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    plaintext = f"{API_KEY_PREFIX}_{prefix}_{secret}"
    return GeneratedApiKey(plaintext=plaintext, prefix=prefix, key_hash=hash_api_key(plaintext))


def parse_api_key_prefix(plaintext: str) -> str | None:
    parts = plaintext.split("_", 2)
    if len(parts) != 3 or parts[0] != API_KEY_PREFIX or not parts[1] or not parts[2]:
        return None
    return parts[1]


def verify_api_key(plaintext: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_api_key(plaintext), stored_hash)


@dataclass(frozen=True)
class SessionClaims:
    session_id: str
    organization_id: str
    project_id: str
    participant_id: str
    role: str
    expires_at: datetime


def _require_secret(secret: str) -> str:
    if len(secret) < 32:
        raise AuthError("jwt_secret_missing", "DUPLEX_JWT_SECRET is not set or too short; run `make init`.")
    return secret


def issue_session_token(
    secret: str,
    *,
    session_id: str,
    organization_id: str,
    project_id: str,
    participant_id: str,
    role: str = "user",
    ttl_s: int = 900,
) -> tuple[str, datetime]:
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=ttl_s)
    token = jwt.encode(
        {
            "iss": TOKEN_ISSUER,
            "aud": TOKEN_AUDIENCE,
            "sub": participant_id,
            "sid": session_id,
            "org": organization_id,
            "proj": project_id,
            "role": role,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": secrets.token_hex(8),
        },
        _require_secret(secret),
        algorithm="HS256",
    )
    return token, expires_at


def verify_session_token(secret: str, token: str) -> SessionClaims:
    try:
        claims = jwt.decode(
            token,
            _require_secret(secret),
            algorithms=["HS256"],
            audience=TOKEN_AUDIENCE,
            issuer=TOKEN_ISSUER,
            options={"require": ["exp", "sid", "org", "proj", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("token_expired", "client token expired; request a new one") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("token_invalid", "client token is not valid") from exc
    return SessionClaims(
        session_id=claims["sid"],
        organization_id=claims["org"],
        project_id=claims["proj"],
        participant_id=claims["sub"],
        role=claims.get("role", "user"),
        expires_at=datetime.fromtimestamp(claims["exp"], UTC),
    )
