"""Cognito JWT authentication and RBAC authorization helpers for PACT v2 gateway."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import jwt
from jwt.algorithms import RSAAlgorithm
from jwt.exceptions import InvalidTokenError

VALID_ROLES: frozenset[str] = frozenset(
    {"admin", "dispatcher", "provider", "field", "volunteer_gw"}
)

JWKS_CACHE_TTL_SECONDS: float = 3600.0
DEFAULT_REGION: str = "ap-south-1"

_jwks_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


class AuthError(Exception):
    """Authentication or authorization failure formatted to OpenAPI ErrorResponse."""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message

    def to_http_response(self, *, request_id: str | None = None) -> dict[str, Any]:
        """Serialize as an API Gateway HTTP API v2 error response."""
        body: dict[str, Any] = {
            "code": self.error_code,
            "message": self.message,
        }
        if request_id:
            body["request_id"] = request_id
        return {
            "statusCode": self.status_code,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body),
        }


@dataclass(frozen=True)
class AuthContext:
    """Normalized caller identity extracted from a verified Cognito JWT."""

    uid: str
    email: str | None
    groups: frozenset[str]
    org_id: str | None
    token_use: str
    claims: dict[str, Any]


def clear_jwks_cache() -> None:
    """Clear the in-memory JWKS cache (intended for unit tests)."""
    _jwks_cache.clear()


def _jwks_url(user_pool_id: str, region: str) -> str:
    return (
        f"https://cognito-idp.{region}.amazonaws.com/"
        f"{user_pool_id}/.well-known/jwks.json"
    )


def _issuer_url(user_pool_id: str, region: str) -> str:
    return f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}"


def _fetch_jwks(url: str) -> list[dict[str, Any]]:
    """Download JWKS document over HTTPS."""
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise AuthError(401, "UNAUTHORIZED", "Unable to verify token signing keys") from exc
    keys = payload.get("keys")
    if not isinstance(keys, list):
        raise AuthError(401, "UNAUTHORIZED", "Invalid JWKS document")
    return keys


def _get_jwks_keys(url: str, *, force_refresh: bool = False) -> list[dict[str, Any]]:
    now = time.monotonic()
    cached = _jwks_cache.get(url)
    if not force_refresh and cached is not None:
        expires_at, keys = cached
        if now < expires_at:
            return keys
    keys = _fetch_jwks(url)
    _jwks_cache[url] = (now + JWKS_CACHE_TTL_SECONDS, keys)
    return keys


def _find_jwk(keys: list[dict[str, Any]], kid: str) -> dict[str, Any] | None:
    for jwk in keys:
        if isinstance(jwk, dict) and jwk.get("kid") == kid:
            return jwk
    return None


def normalize_groups(raw_groups: Any) -> frozenset[str]:
    """Normalize `cognito:groups` from list or API Gateway bracketed string."""
    if raw_groups is None:
        return frozenset()
    if isinstance(raw_groups, (list, tuple, set, frozenset)):
        return frozenset(str(g).strip() for g in raw_groups if str(g).strip())
    if isinstance(raw_groups, str):
        cleaned = raw_groups.strip()
        if not cleaned:
            return frozenset()
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1].strip()
        if not cleaned:
            return frozenset()
        tokens = [t.strip().strip('"').strip("'") for t in re.split(r"[\s,]+", cleaned)]
        return frozenset(t for t in tokens if t)
    return frozenset()


def _get_header_ci(headers: dict[str, Any] | None, name: str) -> str | None:
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == target and value is not None:
            return str(value)
    return None


def extract_token(event: dict[str, Any]) -> str:
    """Extract raw JWT from Authorization Bearer header or WS `token` query param."""
    auth_header = _get_header_ci(event.get("headers"), "authorization")
    if auth_header is not None:
        parts = auth_header.strip().split()
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
            raise AuthError(401, "UNAUTHORIZED", "Malformed Authorization header")
        return parts[1]

    query_params = event.get("queryStringParameters")
    if isinstance(query_params, dict):
        token = query_params.get("token")
        if isinstance(token, str) and token.strip():
            return token.strip()

    raise AuthError(401, "UNAUTHORIZED", "Missing authentication token")


def _has_raw_token_input(event: dict[str, Any]) -> bool:
    if _get_header_ci(event.get("headers"), "authorization") is not None:
        return True
    query_params = event.get("queryStringParameters")
    if isinstance(query_params, dict) and query_params.get("token") is not None:
        return True
    return False


def _verify_jwt(token: str, *, user_pool_id: str, client_id: str, region: str) -> dict[str, Any]:
    """Strictly verify a Cognito RS256 JWT against JWKS."""
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError as exc:
        raise AuthError(401, "UNAUTHORIZED", "Invalid JWT header") from exc

    alg = header.get("alg")
    if alg != "RS256":
        raise AuthError(401, "UNAUTHORIZED", "Unsupported JWT signing algorithm")

    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise AuthError(401, "UNAUTHORIZED", "Missing JWT key identifier")

    url = _jwks_url(user_pool_id, region)
    keys = _get_jwks_keys(url, force_refresh=False)
    jwk = _find_jwk(keys, kid)
    if jwk is None:
        # Refresh JWKS once on unknown kid to handle key rotation.
        keys = _get_jwks_keys(url, force_refresh=True)
        jwk = _find_jwk(keys, kid)
    if jwk is None:
        raise AuthError(401, "UNAUTHORIZED", "Unknown JWT signing key")

    try:
        public_key = RSAAlgorithm.from_jwk(json.dumps(jwk))
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            issuer=_issuer_url(user_pool_id, region),
            options={
                "require": ["exp", "iss", "sub", "token_use"],
                "verify_aud": False,
            },
        )
    except InvalidTokenError as exc:
        raise AuthError(401, "UNAUTHORIZED", "Invalid or expired JWT") from exc

    token_use = claims.get("token_use")
    if token_use == "id":
        aud = claims.get("aud")
        aud_ok = (aud == client_id) or (isinstance(aud, list) and client_id in aud)
        if not aud_ok:
            raise AuthError(401, "UNAUTHORIZED", "Invalid token audience")
    elif token_use == "access":
        if claims.get("client_id") != client_id:
            raise AuthError(401, "UNAUTHORIZED", "Invalid token client_id")
    else:
        raise AuthError(401, "UNAUTHORIZED", "Unsupported Cognito token_use")

    return claims


def _claims_to_context(claims: dict[str, Any]) -> AuthContext:
    uid = claims.get("sub")
    if not isinstance(uid, str) or not uid.strip():
        raise AuthError(401, "UNAUTHORIZED", "Token missing subject claim")

    email_raw = claims.get("email")
    email = email_raw if isinstance(email_raw, str) and email_raw else None

    org_raw = claims.get("custom:org_id")
    org_id = org_raw if isinstance(org_raw, str) and org_raw.strip() else None

    token_use_raw = claims.get("token_use")
    token_use = token_use_raw if isinstance(token_use_raw, str) else "unknown"

    return AuthContext(
        uid=uid.strip(),
        email=email,
        groups=normalize_groups(claims.get("cognito:groups")),
        org_id=org_id,
        token_use=token_use,
        claims=dict(claims),
    )


def authenticate_event(
    event: dict[str, Any],
    *,
    user_pool_id: str | None = None,
    client_id: str | None = None,
    region: str | None = None,
) -> AuthContext:
    """Authenticate an API Gateway HTTP API v2 or WebSocket event."""
    if _has_raw_token_input(event):
        token = extract_token(event)
        resolved_pool = user_pool_id or os.environ.get("COGNITO_USER_POOL_ID", "")
        resolved_client = client_id or os.environ.get("COGNITO_CLIENT_ID", "")
        resolved_region = region or os.environ.get("AWS_REGION") or DEFAULT_REGION
        if not resolved_pool or not resolved_client:
            raise AuthError(
                401, "UNAUTHORIZED", "Cognito verifier configuration is incomplete"
            )
        claims = _verify_jwt(
            token,
            user_pool_id=resolved_pool,
            client_id=resolved_client,
            region=resolved_region,
        )
        return _claims_to_context(claims)

    authorizer = (event.get("requestContext") or {}).get("authorizer") or {}
    jwt_claims = (authorizer.get("jwt") or {}).get("claims")
    if isinstance(jwt_claims, dict) and jwt_claims:
        return _claims_to_context(jwt_claims)

    raise AuthError(401, "UNAUTHORIZED", "Missing authentication token")


def require_roles(ctx: AuthContext, allowed_roles: Iterable[str]) -> AuthContext:
    """Enforce that the caller belongs to at least one allowed Cognito group."""
    allowed = frozenset(allowed_roles)
    if ctx.groups.isdisjoint(allowed):
        raise AuthError(403, "FORBIDDEN", "Insufficient role permissions")
    return ctx


def require_org_scope(ctx: AuthContext, target_org_id: str) -> AuthContext:
    """Enforce tenant scoping: admins/dispatchers unrestricted; providers own org only."""
    if not ctx.groups.isdisjoint({"admin", "dispatcher"}):
        return ctx
    if "provider" in ctx.groups:
        if ctx.org_id and target_org_id and ctx.org_id == target_org_id:
            return ctx
        raise AuthError(403, "FORBIDDEN", "Access denied for requested organization")
    raise AuthError(403, "FORBIDDEN", "Insufficient role permissions for organization scope")
