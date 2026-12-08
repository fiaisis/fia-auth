# ruff: noqa: D100, D103
from datetime import UTC, datetime, timedelta
from secrets import token_hex
from unittest.mock import Mock, patch

import jwt
import pytest

from fia_auth.exceptions import BadJWTError
from fia_auth.model import Role
from fia_auth.tokens import (
    PRIVATE_KEY,
    REFRESH_SIGNING_KEY,
    AccessToken,
    RefreshToken,
    Token,
    _load_refresh_signing_key,
    generate_access_token,
    generate_refresh_token,
    load_access_token,
    load_refresh_token,
)


def test_refresh_signing_key_uses_configured_secret(monkeypatch):
    key = token_hex(32)
    monkeypatch.setenv("REFRESH_JWT_SECRET", key)
    assert _load_refresh_signing_key() == key


def test_refresh_signing_key_requires_configuration(monkeypatch):
    monkeypatch.delenv("REFRESH_JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="must be set"):
        _load_refresh_signing_key()
    monkeypatch.setenv("REFRESH_JWT_SECRET", "too-short")
    with pytest.raises(RuntimeError, match="at least 32 bytes"):
        _load_refresh_signing_key()


def test_refresh_signing_key_rejects_shared_access_key(monkeypatch):
    key = token_hex(32)
    monkeypatch.setattr("fia_auth.tokens.PRIVATE_KEY", key)
    monkeypatch.setenv("REFRESH_JWT_SECRET", key)
    with pytest.raises(RuntimeError, match="must differ"):
        _load_refresh_signing_key()


@patch("jwt.decode")
@patch("fia_auth.tokens.logger")
def test_verify_success(mock_logger, mock_decode):
    token_instance = Token()
    token_instance.jwt = "valid_jwt_token"
    mock_decode.return_value = {"some": "payload"}

    token_instance.verify()

    mock_decode.assert_called_once_with(
        "valid_jwt_token",
        "shh",
        algorithms=["HS256"],
        options={"verify_signature": True, "require": ["exp"], "verify_exp": True},
    )
    mock_logger.warning.assert_not_called()


@patch("jwt.decode")
@patch("fia_auth.tokens.logger")
def test_verify_invalid_signature(mock_logger, mock_decode):
    token_instance = Token()
    token_instance.jwt = "bad_signature_jwt"
    mock_decode.side_effect = jwt.InvalidSignatureError()

    with pytest.raises(BadJWTError):
        token_instance.verify()
    mock_logger.warning.assert_called_once_with("Token has a bad signature")


@patch("jwt.decode")
@patch("fia_auth.tokens.logger")
def test_verify_expired_signature(mock_logger, mock_decode):
    token_instance = Token()
    token_instance.jwt = "expired_jwt_token"
    mock_decode.side_effect = jwt.ExpiredSignatureError()

    with pytest.raises(BadJWTError):
        token_instance.verify()
    mock_logger.warning.assert_called_once_with("Token signature has expired")


@patch("jwt.decode")
@patch("fia_auth.tokens.logger")
def test_verify_invalid_token(mock_logger, mock_decode):
    token_instance = Token()
    token_instance.jwt = "invalid_jwt_token"
    mock_decode.side_effect = jwt.InvalidTokenError()

    with pytest.raises(BadJWTError):
        token_instance.verify()
    mock_logger.warning.assert_called_once_with("Issue decoding token")


@patch("jwt.decode")
@patch("fia_auth.tokens.logger")
def test_verify_general_exception(mock_logger, mock_decode):
    token_instance = Token()
    token_instance.jwt = "jwt_with_general_issue"
    exception = Exception("Unexpected error")
    mock_decode.side_effect = exception

    with pytest.raises(BadJWTError):
        token_instance.verify()
    mock_logger.exception.assert_called_once_with("JWT verification Failed for unknown reason")


@patch("fia_auth.tokens.datetime")
@patch("jwt.encode")
def test_access_token_with_payload(mock_encode, mock_datetime):
    fixed_time = datetime(2021, 1, 1, 12, 0, 0, tzinfo=UTC)
    mock_datetime.now.return_value = fixed_time
    payload = {"user": "test_user"}

    AccessToken(payload=payload)

    mock_encode.assert_called_once_with(
        {"user": "test_user", "exp": fixed_time + timedelta(minutes=10), "token_type": "access"},
        b"shh",
        algorithm="HS256",
    )


@patch("jwt.decode")
def test_access_token_with_jwt_token(mock_decode):
    jwt_token = "encoded.jwt.token"  # noqa: S105
    expected_payload = {"exp": datetime.now(UTC) + timedelta(minutes=1), "usernumber": 123}
    mock_decode.return_value = expected_payload

    token = AccessToken(jwt_token=jwt_token)

    assert token.jwt == jwt_token
    assert token._payload == expected_payload
    mock_decode.assert_called_once_with(
        jwt_token,
        "shh",
        algorithms=["HS256"],
        options={"verify_signature": True, "require": ["exp"], "verify_exp": False},
    )


def test_access_token_with_both_none():
    with pytest.raises(BadJWTError):
        AccessToken()


@patch("jwt.encode")
@patch("jwt.decode")
def test_access_token_refresh(mock_decode, mock_encode):
    jwt_token = "valid.jwt.token"  # noqa: S105
    user_number = 123
    mock_decode.return_value = {"usernumber": user_number, "exp": datetime.now(UTC)}
    token = AccessToken(jwt_token=jwt_token)

    token.refresh(user_number)

    args, _ = mock_encode.call_args
    assert args[0]["exp"] > datetime.now(UTC)  # checks if the expiration time is extended
    assert args[0]["usernumber"] == user_number


def test_access_token_refresh_rejects_different_account():
    token = AccessToken(payload={"usernumber": 123})
    original_jwt = token.jwt

    with pytest.raises(BadJWTError, match="users do not match"):
        token.refresh(456)

    assert token.jwt == original_jwt


@patch("fia_auth.tokens.datetime")
@patch("jwt.encode")
def test_refresh_token_creation_no_jwt(mock_encode, mock_datetime):
    fixed_time = datetime(2021, 1, 1, 12, 0, 0, tzinfo=UTC)
    mock_datetime.now.return_value = fixed_time

    RefreshToken(user_number=123)

    mock_encode.assert_called_once_with(
        {"exp": fixed_time + timedelta(hours=12), "token_type": "refresh", "usernumber": 123},
        REFRESH_SIGNING_KEY.encode(),
        algorithm="HS256",
    )


@patch("jwt.decode")
def test_refresh_token_creation_with_jwt(mock_decode):
    jwt_token = "encoded.jwt.token"  # noqa: S105
    expected_payload = {"exp": datetime.now(UTC) + timedelta(hours=12), "token_type": "refresh", "usernumber": 123}
    mock_decode.return_value = expected_payload

    token = RefreshToken(jwt_token=jwt_token)

    assert token._payload == expected_payload
    mock_decode.assert_called_once_with(
        jwt_token,
        REFRESH_SIGNING_KEY,
        algorithms=["HS256"],
        options={"verify_signature": True, "require": ["exp"], "verify_exp": True},
    )


@patch("jwt.decode")
def test_refresh_token_with_invalid_jwt(mock_decode):
    mock_decode.side_effect = BadJWTError
    with pytest.raises(BadJWTError):
        RefreshToken(jwt_token="invalid.jwt.token")  # noqa: S106


@pytest.mark.parametrize("user_number", [None, True, "123.0", " 123", "\uff11\uff12\uff13", 123.0])
@pytest.mark.parametrize(
    ("loader", "token_type", "key"),
    [(load_access_token, "access", PRIVATE_KEY), (load_refresh_token, "refresh", REFRESH_SIGNING_KEY)],
)
def test_token_requires_valid_user_number(loader, token_type, key, user_number):
    token = jwt.encode(
        {"exp": datetime.now(UTC) + timedelta(hours=1), "token_type": token_type, "usernumber": user_number},
        key,
        algorithm="HS256",
    )
    with pytest.raises(BadJWTError, match="valid user number"):
        loader(token)


def test_refresh_token_signature_is_invalid_for_access_jwt_consumers():
    token = generate_refresh_token(123)
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token.jwt, PRIVATE_KEY, algorithms=["HS256"])


@patch("fia_auth.tokens.datetime")
def test_generate_access_token(mock_datetime):
    user = Mock()
    user.user_number = 12345
    user.username = "Mr Cool"
    user.role = Role.USER
    user.role = Role.USER
    fixed_time = datetime(2000, 12, 12, 12, 0, tzinfo=UTC)
    mock_datetime.now.return_value = fixed_time
    access_token = generate_access_token(user)

    expected_payload = {
        "usernumber": 12345,
        "role": "user",
        "username": "Mr Cool",
        "token_type": "access",
        "exp": fixed_time + timedelta(minutes=10),
    }

    assert access_token._payload == expected_payload
