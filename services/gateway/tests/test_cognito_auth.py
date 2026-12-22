"""Offline unit tests for Cognito RS256 JWT verification and RBAC helpers."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from lib.cognito_auth import (  # noqa: E402
    VALID_ROLES,
    AuthContext,
    AuthError,
    authenticate_event,
    clear_jwks_cache,
    extract_token,
    normalize_groups,
    require_org_scope,
    require_roles,
)

REGION = "ap-south-1"
USER_POOL_ID = "ap-south-1_TestPool123"
CLIENT_ID = "testclientid123456"
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{USER_POOL_ID}"


def _make_rsa_keypair(kid: str) -> tuple[rsa.RSAPrivateKey, dict]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return private_key, jwk


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    clear_jwks_cache()
    yield
    clear_jwks_cache()


@pytest.fixture(scope="module")
def keypair_1() -> tuple[rsa.RSAPrivateKey, dict]:
    return _make_rsa_keypair("kid-1")


@pytest.fixture(scope="module")
def keypair_2() -> tuple[rsa.RSAPrivateKey, dict]:
    return _make_rsa_keypair("kid-2")


def _sign_token(
    private_key: rsa.RSAPrivateKey,
    *,
    kid: str = "kid-1",
    token_use: str = "id",
    sub: str = "user-123",
    email: str | None = "user@example.org",
    groups: list[str] | None = None,
    org_id: str | None = None,
    iss: str = ISSUER,
    aud: str | None = CLIENT_ID,
    client_id: str | None = CLIENT_ID,
    exp_offset: int = 3600,
    alg: str = "RS256",
) -> str:
    now = int(time.time())
    claims: dict = {
        "sub": sub,
        "iss": iss,
        "iat": now,
        "exp": now + exp_offset,
        "token_use": token_use,
    }
    if email is not None:
        claims["email"] = email
    if groups is not None:
        claims["cognito:groups"] = groups
    if org_id is not None:
        claims["custom:org_id"] = org_id
    if token_use == "id" and aud is not None:
        claims["aud"] = aud
    if token_use == "access" and client_id is not None:
        claims["client_id"] = client_id
    return jwt.encode(claims, private_key, algorithm=alg, headers={"kid": kid})


def test_valid_id_token_http_bearer(keypair_1: tuple[rsa.RSAPrivateKey, dict]) -> None:
    priv, jwk = keypair_1
    token = _sign_token(
        priv,
        token_use="id",
        groups=["provider"],
        org_id="NGO_TN_RED_CROSS",
    )
    event = {"headers": {"Authorization": f"Bearer {token}"}}
    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk]) as mock_fetch:
        ctx = authenticate_event(
            event, user_pool_id=USER_POOL_ID, client_id=CLIENT_ID, region=REGION
        )
        # Second call hits JWKS in-memory cache
        ctx2 = authenticate_event(
            event, user_pool_id=USER_POOL_ID, client_id=CLIENT_ID, region=REGION
        )
    assert mock_fetch.call_count == 1
    assert ctx.uid == "user-123"
    assert ctx.email == "user@example.org"
    assert ctx.groups == frozenset({"provider"})
    assert ctx.org_id == "NGO_TN_RED_CROSS"
    assert ctx.token_use == "id"
    assert ctx2.uid == ctx.uid


def test_valid_access_token_ws_query_param(keypair_1: tuple[rsa.RSAPrivateKey, dict]) -> None:
    priv, jwk = keypair_1
    token = _sign_token(
        priv,
        token_use="access",
        aud=None,
        client_id=CLIENT_ID,
        groups=["admin", "dispatcher"],
    )
    event = {"queryStringParameters": {"token": token}}
    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk]):
        ctx = authenticate_event(
            event, user_pool_id=USER_POOL_ID, client_id=CLIENT_ID, region=REGION
        )
    assert ctx.token_use == "access"
    assert ctx.groups == frozenset({"admin", "dispatcher"})


def test_extract_token_case_insensitive_and_malformed() -> None:
    assert extract_token({"headers": {"authorization": "bearer abc.def.ghi"}}) == "abc.def.ghi"
    assert extract_token({"queryStringParameters": {"token": "ws.tok.val"}}) == "ws.tok.val"

    for bad_event in (
        {},
        {"headers": {"Authorization": "Basic dXNlcjpwYXNz"}},
        {"headers": {"Authorization": "Bearer"}},
        {"headers": {"Authorization": "Bearer a b"}},
        {"queryStringParameters": {"token": "   "}},
    ):
        with pytest.raises(AuthError) as exc_info:
            extract_token(bad_event)
        assert exc_info.value.status_code == 401
        assert exc_info.value.error_code == "UNAUTHORIZED"


def test_expired_token_rejected(keypair_1: tuple[rsa.RSAPrivateKey, dict]) -> None:
    priv, jwk = keypair_1
    token = _sign_token(priv, exp_offset=-60)
    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk]):
        with pytest.raises(AuthError) as exc_info:
            authenticate_event(
                {"headers": {"Authorization": f"Bearer {token}"}},
                user_pool_id=USER_POOL_ID,
                client_id=CLIENT_ID,
                region=REGION,
            )
    assert exc_info.value.status_code == 401
    resp = exc_info.value.to_http_response(request_id="req-1")
    payload = json.loads(resp["body"])
    assert resp["statusCode"] == 401
    assert payload["code"] == "UNAUTHORIZED"
    assert payload["request_id"] == "req-1"
    assert token not in resp["body"]


def test_wrong_issuer_aud_and_client_id_rejected(keypair_1: tuple[rsa.RSAPrivateKey, dict]) -> None:
    priv, jwk = keypair_1
    cases = [
        _sign_token(priv, token_use="id", iss="https://cognito-idp.ap-south-1.amazonaws.com/wrong"),
        _sign_token(priv, token_use="id", aud="wrong-client"),
        _sign_token(priv, token_use="access", aud=None, client_id="wrong-client"),
        _sign_token(priv, token_use="refresh"),
    ]
    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk]):
        for bad_tok in cases:
            with pytest.raises(AuthError) as exc_info:
                authenticate_event(
                    {"headers": {"Authorization": f"Bearer {bad_tok}"}},
                    user_pool_id=USER_POOL_ID,
                    client_id=CLIENT_ID,
                    region=REGION,
                )
            assert exc_info.value.status_code == 401


def test_hs256_and_alg_none_rejected(keypair_1: tuple[rsa.RSAPrivateKey, dict]) -> None:
    _, jwk = keypair_1
    hs_token = jwt.encode(
        {
            "sub": "u1",
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "token_use": "id",
            "exp": int(time.time()) + 300,
        },
        "symmetric-secret",
        algorithm="HS256",
        headers={"kid": "kid-1"},
    )
    none_token = jwt.encode(
        {
            "sub": "u1",
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "token_use": "id",
            "exp": int(time.time()) + 300,
        },
        None,
        algorithm="none",
        headers={"kid": "kid-1"},
    )
    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk]) as mock_fetch:
        for bad_tok in (hs_token, none_token):
            with pytest.raises(AuthError) as exc_info:
                authenticate_event(
                    {"headers": {"Authorization": f"Bearer {bad_tok}"}},
                    user_pool_id=USER_POOL_ID,
                    client_id=CLIENT_ID,
                    region=REGION,
                )
            assert exc_info.value.status_code == 401
        assert mock_fetch.call_count == 0


def test_unknown_kid_triggers_single_jwks_refresh(
    keypair_1: tuple[rsa.RSAPrivateKey, dict],
    keypair_2: tuple[rsa.RSAPrivateKey, dict],
) -> None:
    _, jwk1 = keypair_1
    priv2, jwk2 = keypair_2
    token = _sign_token(priv2, kid="kid-2", token_use="id", groups=["field"])

    with patch("lib.cognito_auth._fetch_jwks", side_effect=[[jwk1], [jwk1, jwk2]]) as mock_fetch:
        ctx = authenticate_event(
            {"headers": {"Authorization": f"Bearer {token}"}},
            user_pool_id=USER_POOL_ID,
            client_id=CLIENT_ID,
            region=REGION,
        )
    assert mock_fetch.call_count == 2
    assert ctx.groups == frozenset({"field"})

    # Still-unknown kid refreshes once and then rejects with 401
    clear_jwks_cache()
    token_missing = _sign_token(priv2, kid="kid-missing")
    with patch("lib.cognito_auth._fetch_jwks", return_value=[jwk1]) as mock_fetch2:
        with pytest.raises(AuthError) as exc_info:
            authenticate_event(
                {"headers": {"Authorization": f"Bearer {token_missing}"}},
                user_pool_id=USER_POOL_ID,
                client_id=CLIENT_ID,
                region=REGION,
            )
    assert exc_info.value.status_code == 401
    assert mock_fetch2.call_count == 2


def test_apigw_preverified_claims_list_and_bracketed_string() -> None:
    event_str = {
        "requestContext": {
            "authorizer": {
                "jwt": {
                    "claims": {
                        "sub": "sub-1",
                        "email": "ops@example.org",
                        "cognito:groups": "[admin dispatcher]",
                        "custom:org_id": "ORG_1",
                        "token_use": "id",
                    }
                }
            }
        }
    }
    ctx_str = authenticate_event(event_str)
    assert ctx_str.uid == "sub-1"
    assert ctx_str.groups == frozenset({"admin", "dispatcher"})
    assert ctx_str.org_id == "ORG_1"

    event_list = {
        "requestContext": {
            "authorizer": {
                "jwt": {
                    "claims": {
                        "sub": "sub-2",
                        "cognito:groups": ["volunteer_gw"],
                        "token_use": "access",
                    }
                }
            }
        }
    }
    ctx_list = authenticate_event(event_list)
    assert ctx_list.groups == frozenset({"volunteer_gw"})
    assert normalize_groups("[provider, field]") == frozenset({"provider", "field"})
    assert normalize_groups("[]") == frozenset()


def test_all_five_role_guards_and_org_scope() -> None:
    assert VALID_ROLES == frozenset({"admin", "dispatcher", "provider", "field", "volunteer_gw"})

    for role in sorted(VALID_ROLES):
        ctx = AuthContext(
            uid="u",
            email=None,
            groups=frozenset({role}),
            org_id="ORG_A" if role == "provider" else None,
            token_use="id",
            claims={},
        )
        assert require_roles(ctx, [role]) is ctx
        other_roles = VALID_ROLES - {role}
        with pytest.raises(AuthError) as exc_info:
            require_roles(ctx, other_roles)
        assert exc_info.value.status_code == 403
        assert exc_info.value.error_code == "FORBIDDEN"

    admin_ctx = AuthContext("u1", None, frozenset({"admin"}), None, "id", {})
    disp_ctx = AuthContext("u2", None, frozenset({"dispatcher"}), None, "id", {})
    prov_ok = AuthContext("u3", None, frozenset({"provider"}), "NGO_TN", "id", {})
    prov_empty = AuthContext("u4", None, frozenset({"provider"}), None, "id", {})
    field_ctx = AuthContext("u5", None, frozenset({"field"}), "NGO_TN", "id", {})

    assert require_org_scope(admin_ctx, "ANY_ORG") is admin_ctx
    assert require_org_scope(disp_ctx, "ANY_ORG") is disp_ctx
    assert require_org_scope(prov_ok, "NGO_TN") is prov_ok

    for bad_ctx in (prov_ok, prov_empty, field_ctx):
        target = "OTHER_ORG" if bad_ctx is prov_ok else "NGO_TN"
        with pytest.raises(AuthError) as exc_info:
            require_org_scope(bad_ctx, target)
        assert exc_info.value.status_code == 403
