from dataclasses import dataclass
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import HTTPException, Request
from pydantic import TypeAdapter, ValidationError

from .demo import DEMO
from .models import Slug

_slug: TypeAdapter[str] = TypeAdapter(Slug)


@dataclass(frozen=True)
class Identity:
    tenant: str
    subject: str


class Authentication:
    def __init__(self, public_key: Path | None, issuer: str, audience: str, *, demo: bool = False):
        self.demo = demo
        self.issuer = issuer
        self.audience = audience
        self.key: RSAPublicKey | None = None
        if not demo:
            if not public_key or not issuer or not audience:
                raise ValueError("Set the issuer, audience and RSA public key or choose --demo")
            key = load_pem_public_key(public_key.read_bytes())
            if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
                raise ValueError("Expected a 2048-bit or stronger RSA public key")
            self.key = key

    def __call__(self, request: Request) -> Identity:
        if self.demo:
            if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
                raise HTTPException(403, "loopback_only")
            return Identity(DEMO, request.headers.get("X-Demo-Actor", "nina"))
        raw = request.headers.get("Authorization", "")
        try:
            if not raw.startswith("Bearer ") or len(request.headers.getlist("authorization")) != 1:
                raise jwt.InvalidTokenError()
            assert self.key is not None
            payload = jwt.decode(
                raw[7:],
                self.key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["sub", "iss", "aud", "iat", "exp", "tenant"]},
            )
            if any(type(payload[claim]) is not int for claim in ("exp", "iat")):
                raise jwt.InvalidTokenError()
            if not 0 < payload["exp"] - payload["iat"] <= 3600:
                raise jwt.InvalidTokenError()
            tenant = _slug.validate_python(payload["tenant"], strict=True)
            subject = _slug.validate_python(payload["sub"], strict=True)
            if tenant == DEMO:
                raise jwt.InvalidTokenError()
            return Identity(tenant, subject)
        except (jwt.InvalidTokenError, ValidationError, TypeError, ValueError) as exc:
            raise HTTPException(
                401, "invalid_bearer", headers={"WWW-Authenticate": "Bearer"}
            ) from exc
