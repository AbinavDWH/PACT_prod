"""Offline unit tests for privacy projection, phone hashing, and SSM secret caching."""

from __future__ import annotations

import copy
import re
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from lib.privacy_projection import (  # noqa: E402
    RAW_PHONE_FIELDS,
    clear_hmac_cache,
    compute_sender_hash,
    get_hmac_secret,
    mask_coord,
    mask_coordinates,
    normalize_phone,
    project_record,
    strip_raw_pii,
)


@pytest.fixture(autouse=True)
def _reset_hmac_cache() -> None:
    clear_hmac_cache()
    yield
    clear_hmac_cache()


def test_normalize_phone_and_invalid_inputs() -> None:
    assert normalize_phone("+91 (98400)-123.45") == "+919840012345"
    assert normalize_phone("  98400 12345 ") == "9840012345"

    for bad in ("", "   ", "abc", "+12", "123-456", "+91-abc-1234"):
        with pytest.raises(ValueError):
            normalize_phone(bad)


def test_compute_sender_hash_deterministic_normalized_and_secret_scoped() -> None:
    secret_a = "unit-test-secret-alpha"
    secret_b = "unit-test-secret-beta"

    h1 = compute_sender_hash("+91 98400-12345", secret_a)
    h2 = compute_sender_hash("+91(98400).12345", secret_a)
    h3 = compute_sender_hash("+919840012345", secret_b)

    assert h1 == h2
    assert h1 != h3
    assert re.fullmatch(r"[a-f0-9]{64}", h1)


def test_strip_raw_pii_deep_and_non_mutating() -> None:
    raw = {
        "request_id": "REQ_1",
        "sender_hash": "a" * 64,
        "phone": "+919840011111",
        "phone_number": "+919840022222",
        "sender_phone": "+919840033333",
        "victim_phone": "+919840044444",
        "from_number": "+919840055555",
        "msisdn": "919840066666",
        "raw_phone": "+919840077777",
        "nested": {
            "keep": "ok",
            "sender_phone": "+919840088888",
            "items": [{"msisdn": "919840099999", "label": "entry"}],
        },
    }
    snapshot = copy.deepcopy(raw)
    cleaned = strip_raw_pii(raw)

    assert raw == snapshot
    assert cleaned["sender_hash"] == "a" * 64
    assert cleaned["nested"]["keep"] == "ok"
    assert cleaned["nested"]["items"] == [{"label": "entry"}]
    for field in RAW_PHONE_FIELDS:
        assert field not in cleaned
    assert "sender_phone" not in cleaned["nested"]


def test_mask_coordinates_and_project_record_unrevealed() -> None:
    assert mask_coord(13.08274) == 13.08
    assert mask_coordinates(Decimal("23.25991"), Decimal("77.41263")) == (23.26, 77.41)

    record = {
        "request_id": "REQ_2",
        "sender_hash": "b" * 64,
        "sender_phone": "+919840012345",
        "lat": Decimal("13.08274"),
        "lon": Decimal("80.27076"),
        "exact_lat": Decimal("13.08274"),
        "exact_lon": Decimal("80.27076"),
        "geo": {"lat": 13.08274, "lon": 80.27076, "exact_lat": 13.08274, "exact_lon": 80.27076},
        "location": {"lat": 23.25991, "lon": 77.41263},
    }
    projected = project_record(record, revealed=False)

    assert projected["geo_masked"] is True
    assert projected["lat"] == 13.08
    assert projected["lon"] == 80.27
    assert "exact_lat" not in projected
    assert "exact_lon" not in projected
    assert projected["geo"] == {"lat": 13.08, "lon": 80.27}
    assert projected["location"] == {"lat": 23.26, "lon": 77.41}
    assert "sender_phone" not in projected
    assert projected["sender_hash"] == "b" * 64
    # Input not mutated
    assert "sender_phone" in record
    assert "exact_lat" in record


def test_project_record_revealed_preserves_exact_coords_without_raw_phone() -> None:
    record = {
        "match_id": "M_1",
        "sender_hash": "c" * 64,
        "victim_phone": "+919840099999",
        "lat": Decimal("13.08"),
        "lon": Decimal("80.27"),
        "exact_lat": Decimal("13.08274"),
        "exact_lon": Decimal("80.27076"),
        "location": {"lat": 13.08, "lon": 80.27, "exact_lat": 13.08274, "exact_lon": 80.27076},
    }
    projected = project_record(record, revealed=True)

    assert projected["geo_masked"] is False
    assert projected["lat"] == 13.08274
    assert projected["lon"] == 80.27076
    assert projected["location"]["lat"] == 13.08274
    assert projected["location"]["lon"] == 80.27076
    assert "victim_phone" not in projected
    assert projected["sender_hash"] == "c" * 64


def test_get_hmac_secret_caches_and_respects_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HMAC_SECRET_PARAM_PATH", "/pact-v2/staging/HMAC_SECRET")
    mock_ssm = MagicMock()
    mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "mocked-secret-value"}}

    first = get_hmac_secret(ssm_client=mock_ssm)
    second = get_hmac_secret(ssm_client=mock_ssm)

    assert first == "mocked-secret-value"
    assert second == "mocked-secret-value"
    mock_ssm.get_parameter.assert_called_once_with(
        Name="/pact-v2/staging/HMAC_SECRET",
        WithDecryption=True,
    )

    clear_hmac_cache()
    _ = get_hmac_secret(ssm_client=mock_ssm)
    assert mock_ssm.get_parameter.call_count == 2
