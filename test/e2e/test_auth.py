# ruff: noqa: D100, D103

from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from unittest.mock import Mock, patch

import jwt
import pytest
from starlette.testclient import TestClient

from fia_auth.fia_auth import app
from fia_auth.model import User
from fia_auth.tokens import (
    PRIVATE_KEY,
    REFRESH_SIGNING_KEY,
    generate_access_token,
    load_refresh_token,
)

client = TestClient(app)


@patch("fia_auth.model.is_instrument_scientist")
@patch("fia_auth.auth.requests")
def test_successful_login(mock_auth_requests, is_instrument_scientist):
    user_number = 1234
    mock_post_auth_response = Mock()
    mock_post_auth_response.status_code = HTTPStatus.CREATED
    mock_post_auth_response.json.return_value = {"userId": str(user_number), "displayName": "Mr Cool"}
    mock_get_auth_response = Mock()
    mock_get_auth_response.status_code = HTTPStatus.OK
    mock_get_auth_response.json.return_value = [{"displayName": "Mr Cool"}]
    mock_auth_requests.post.return_value = mock_post_auth_response
    mock_auth_requests.get.return_value = mock_get_auth_response
    is_instrument_scientist.return_value = False

    with TestClient(app, base_url="https://testserver") as browser:
        response = browser.post("/login", json={"username": "foo", "password": "foo"})
        verified = browser.post("/verify", json={"token": response.json()})
        renewed = browser.post("/refresh", json={"token": response.json()})
    assert response.status_code == HTTPStatus.OK
    assert verified.status_code == HTTPStatus.OK
    assert renewed.status_code == HTTPStatus.OK
    assert jwt.decode(response.json(), PRIVATE_KEY, algorithms=["HS256"])["usernumber"] == user_number
    assert (
        jwt.decode(response.cookies["refresh_token"], REFRESH_SIGNING_KEY, algorithms=["HS256"])["usernumber"]
        == user_number
    )
    assert load_refresh_token(response.cookies["refresh_token"]).user_number == user_number
    cookie = response.headers["set-cookie"].lower()
    assert all(attribute in cookie for attribute in ("httponly", "secure", "samesite=lax", "max-age=43200"))
    is_instrument_scientist.assert_called_once_with(user_number)


@patch("fia_auth.auth.requests.post")
def test_unsuccessful_login(mock_post):
    mock_response = Mock()
    mock_post.return_value = mock_response

    mock_response.status_code = HTTPStatus.UNAUTHORIZED

    response = client.post("/login", json={"username": "foo", "password": "foo"})
    assert response.status_code == HTTPStatus.FORBIDDEN


@patch("fia_auth.auth.requests.post")
def test_login_rejects_invalid_uows_user_number(mock_post):
    mock_post.return_value = Mock(status_code=HTTPStatus.CREATED, json=lambda: {"userId": True})

    response = client.post("/login", json={"username": "foo", "password": "foo"})

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert "refresh_token" not in response.cookies


@patch("fia_auth.auth.requests.post")
def test_unsuccessful_login_uows_failure(mock_post):
    mock_response = Mock()
    mock_post.return_value = mock_response

    mock_response.status_code = HTTPStatus.UNAUTHORIZED.INTERNAL_SERVER_ERROR

    response = client.post("/login", json={"username": "foo", "password": "foo"})
    assert response.status_code == HTTPStatus.FORBIDDEN


@patch("fia_auth.model.is_instrument_scientist")
def test_verify_success(is_instrument_scientist):
    is_instrument_scientist.return_value = False
    user = User(123, str(Mock()))
    access_token = generate_access_token(user)
    response = client.post("/verify", json={"token": access_token.jwt})

    assert response.status_code == HTTPStatus.OK
    is_instrument_scientist.assert_called_once_with(123)


def test_verify_fail_badly_formed_token():
    response = client.post("/verify", json={"token": "foo"})
    assert response.status_code == HTTPStatus.FORBIDDEN


def test_verify_fail_bad_signature():
    response = client.post("/verify", json={"token": jwt.encode({"foo": "bar"}, key="foo")})
    assert response.status_code == HTTPStatus.FORBIDDEN


def test_token_refresh_success():
    user_number = 123
    access_token = jwt.encode(
        {
            "usernumber": str(user_number),
            "username": "user",
            "role": "user",
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        PRIVATE_KEY,
        algorithm="HS256",
    )
    refresh_token = jwt.encode(
        {"usernumber": str(user_number), "exp": datetime.now(UTC) + timedelta(hours=1), "token_type": "refresh"},
        REFRESH_SIGNING_KEY,
        algorithm="HS256",
    )
    with TestClient(app, base_url="https://testserver", cookies={"refresh_token": refresh_token}) as browser:
        assert browser.post("/verify", json={"token": access_token}).status_code == HTTPStatus.FORBIDDEN
        response = browser.post("/refresh", json={"token": access_token})
        assert response.status_code == HTTPStatus.OK
        assert browser.post("/verify", json={"token": response.json()}).status_code == HTTPStatus.OK
    renewed_payload = jwt.decode(response.json(), PRIVATE_KEY, algorithms=["HS256"])
    assert renewed_payload["usernumber"] == user_number
    assert renewed_payload["role"] == "user"


def test_refresh_requires_access_token_string():
    response = client.post("/refresh", json={})
    assert response.status_code == HTTPStatus.FORBIDDEN


@patch("fia_auth.model.is_instrument_scientist")
def test_token_refresh_no_refresh_token_given(is_instrument_scientist):
    is_instrument_scientist.return_value = False
    user = User(123, str(Mock()))
    access_token = generate_access_token(user)
    response = client.post(
        "/refresh",
        json={"token": access_token.jwt},
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    is_instrument_scientist.assert_called_once_with(123)


@pytest.mark.parametrize(
    ("cookie_claims", "access_claims", "cookie_key", "access_key"),
    [
        ({"usernumber": "456"}, {"usernumber": "123"}, REFRESH_SIGNING_KEY, PRIVATE_KEY),
        ({"usernumber": True}, {}, REFRESH_SIGNING_KEY, PRIVATE_KEY),
        ({"token_type": None, "usernumber": None}, {}, PRIVATE_KEY, PRIVATE_KEY),
        ({"exp": datetime(2000, 1, 1, tzinfo=UTC)}, {}, REFRESH_SIGNING_KEY, PRIVATE_KEY),
        ({}, {}, PRIVATE_KEY, PRIVATE_KEY),
        ({}, {}, REFRESH_SIGNING_KEY, REFRESH_SIGNING_KEY),
        ({"token_type": "access"}, {}, REFRESH_SIGNING_KEY, PRIVATE_KEY),
        ({}, {"token_type": "refresh"}, REFRESH_SIGNING_KEY, PRIVATE_KEY),
    ],
    ids=[
        "other-account",
        "invalid-user-number",
        "legacy-cookie",
        "expired-cookie",
        "wrong-cookie-key",
        "wrong-access-key",
        "access-type-as-cookie",
        "refresh-type-as-access",
    ],
)
def test_refresh_rejects_invalid_credentials(cookie_claims, access_claims, cookie_key, access_key):
    expiry = datetime.now(UTC) + timedelta(minutes=5)
    access_token = jwt.encode(
        {"usernumber": 123, "role": "user", "username": "user", "exp": expiry, "token_type": "access", **access_claims},
        access_key,
        algorithm="HS256",
    )
    cookie_payload = {"usernumber": 123, "exp": expiry, "token_type": "refresh", **cookie_claims}
    refresh_token = jwt.encode(
        {claim: value for claim, value in cookie_payload.items() if value is not None},
        cookie_key,
        algorithm="HS256",
    )
    with TestClient(app, base_url="https://testserver", cookies={"refresh_token": refresh_token}) as browser:
        response = browser.post("/refresh", json={"token": access_token})
    assert response.status_code == HTTPStatus.FORBIDDEN
