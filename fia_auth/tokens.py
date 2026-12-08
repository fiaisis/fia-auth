"""Module containing token classes, creation, and loading functions"""

from __future__ import annotations

import logging
import os
from abc import ABC
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import jwt

from fia_auth.exceptions import BadJWTError
from fia_auth.model import parse_user_number

if TYPE_CHECKING:
    from fia_auth.model import User


PRIVATE_KEY = os.environ.get("JWT_SECRET", "shh")
MIN_REFRESH_KEY_BYTES = 32


def _load_refresh_signing_key() -> str:
    key = os.environ.get("REFRESH_JWT_SECRET", "")
    if not key.strip() or len(key.encode()) < MIN_REFRESH_KEY_BYTES:
        raise RuntimeError("REFRESH_JWT_SECRET must be set to a secret of at least 32 bytes")
    if key == PRIVATE_KEY:
        raise RuntimeError("REFRESH_JWT_SECRET must differ from JWT_SECRET")
    return key


REFRESH_SIGNING_KEY = _load_refresh_signing_key()
ACCESS_TOKEN_LIFETIME_MINUTES = int(os.environ.get("ACCESS_TOKEN_LIFETIME_MINUTES", str(10)))
ACCESS_JWT_TYPE = "access"

logger = logging.getLogger(__name__)


class Token(ABC):
    """Abstract token class defines verify method"""

    jwt: str
    _payload: dict[str, Any]
    _signing_key = PRIVATE_KEY

    @property
    def user_number(self) -> int:
        """Return the authenticated user number from the token payload."""
        try:
            return parse_user_number(self._payload.get("usernumber"))
        except ValueError as exc:
            raise BadJWTError("Token requires a valid user number") from exc

    def verify(self) -> None:
        """
        Verify the token, ensuring that it has a valid format, signature, and has not expired. Will raise a
        BadJWTError if verification fails
        :return: None
        """
        try:
            # class is abstract and all subclasses define payload within the init
            self._payload = jwt.decode(
                self.jwt,
                self._signing_key,
                algorithms=["HS256"],
                options={"verify_signature": True, "require": ["exp"], "verify_exp": True},
            )

            return
        except jwt.InvalidSignatureError:
            logger.warning("Token has a bad signature")
        except jwt.ExpiredSignatureError:
            logger.warning("Token signature has expired")
        except jwt.InvalidTokenError:
            logger.warning("Issue decoding token")
        except Exception:
            logger.exception("JWT verification Failed for unknown reason")

        raise BadJWTError("jwt token verification failed")

    def _encode(self) -> None:
        self.jwt = jwt.encode(self._payload, self._signing_key.encode(), algorithm="HS256")


class AccessToken(Token):
    """Access Token is a short-lived (5 minute) token that stores user information"""

    def __init__(self, jwt_token: str | None = None, payload: dict[str, Any] | None = None) -> None:
        """
        Create AccessToken, requires jwt_token XOR a payload
        :param jwt_token: JWT to populate the payload if JWT provided and no payload.
        :param payload: Payload to encode if no JWT provided
        """
        if payload and not jwt_token:
            self._payload = payload
            self._payload["token_type"] = ACCESS_JWT_TYPE
            self._payload["exp"] = datetime.now(UTC) + timedelta(minutes=float(ACCESS_TOKEN_LIFETIME_MINUTES))
            self._encode()
        elif jwt_token and not payload:
            try:
                self._payload = jwt.decode(
                    jwt_token,
                    self._signing_key,
                    algorithms=["HS256"],
                    options={"verify_signature": True, "require": ["exp"], "verify_exp": False},
                )
                self.jwt = jwt_token
            except (jwt.InvalidTokenError, TypeError, OverflowError) as e:
                raise BadJWTError("Token could not be decoded") from e
            # Existing access tokens had no token type.
            if self._payload.get("token_type", ACCESS_JWT_TYPE) != ACCESS_JWT_TYPE:
                raise BadJWTError("Expected an access token")
            _ = self.user_number
        else:
            raise BadJWTError("Access token creation requires jwt_token string XOR a payload")

    def refresh(self, user_number: int) -> None:
        """
        Renew the access JWT for the user authenticated by the refresh token.
        :param user_number: The user number from the verified refresh credential.
        :return: None
        """
        if self.user_number != user_number:
            raise BadJWTError("Access and refresh token users do not match")
        self._payload["usernumber"] = user_number
        self._payload["token_type"] = ACCESS_JWT_TYPE
        self._payload["exp"] = datetime.now(UTC) + timedelta(minutes=float(ACCESS_TOKEN_LIFETIME_MINUTES))
        self._encode()


class RefreshToken(Token):
    """Refresh token is a long-lived (12 hour) token that is required to refresh an access token"""

    _signing_key = REFRESH_SIGNING_KEY

    def __init__(self, *, jwt_token: str | None = None, user_number: int | None = None) -> None:
        """
        Create the RefreshToken
        :param jwt_token: Existing refresh JWT to verify.
        :param user_number: Authenticated user number when issuing a new refresh token.
        """
        if jwt_token is None and user_number is not None:
            self._payload = {
                "exp": datetime.now(UTC) + timedelta(hours=12),
                "token_type": "refresh",
                "usernumber": user_number,
            }
            self._encode()
        elif jwt_token is not None and user_number is None:
            self.jwt = jwt_token
            self.verify()
            if self._payload.get("token_type") != "refresh":
                raise BadJWTError("Expected an account-bound refresh token")
            # Reading the user_number property runs its validation.
            _ = self.user_number
        else:
            raise BadJWTError("Refresh token creation requires a JWT or a user number")


def generate_access_token(user: User) -> AccessToken:
    """
    Given a user, generate an AccessToken for them
    :param user: The user
    :return: The generated Access Token
    """
    payload = {"usernumber": user.user_number, "role": user.role.value, "username": user.username}
    return AccessToken(payload=payload)


def load_access_token(token: str) -> AccessToken:
    """
    Given a jwt string, return an access token object for it
    :param token: the jwt string
    :return: The access token object
    """
    return AccessToken(jwt_token=token)


def load_refresh_token(token: str | None) -> RefreshToken:
    """
    Given a jwt string, return a refresh token object for it
    :param token: the jwt string
    :return: The refresh token object
    """
    if token is None:
        raise BadJWTError("Token is None")
    return RefreshToken(jwt_token=token)


def generate_refresh_token(user_number: int) -> RefreshToken:
    """
    Generate a new Refresh Token
    :param user_number: The authenticated user's number
    :return: The refresh token object
    """
    return RefreshToken(user_number=user_number)
