
import os
import secrets

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from dotenv import load_dotenv
from jwt.exceptions import PyJWTError


# ============================================================
# CONFIGURATION
# ============================================================

load_dotenv()

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")

ACCESS_TOKEN_EXPIRE_MINUTES = int(
    os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15")
)

REFRESH_TOKEN_EXPIRE_DAYS = int(
    os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7")
)

if not JWT_SECRET_KEY:
    raise ValueError("JWT_SECRET_KEY is not configured.")

if len(JWT_SECRET_KEY) < 32:
    raise ValueError("JWT_SECRET_KEY must contain at least 32 characters.")

if JWT_ALGORITHM != "HS256":
    raise ValueError("Only HS256 is configured by this module.")


# ============================================================
# CUSTOM EXCEPTION
# ============================================================

class TokenError(Exception):
    """JWT token validation error."""


# ============================================================
# TOKEN GENERATOR
# ============================================================

def create_token(
    user_id: int,
    token_type: str,
    expires_delta: timedelta,
) -> str:
    """Generate JWT token."""

    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id),
        "type": token_type,
        "iat": now,
        "exp": now + expires_delta,
        "jti": secrets.token_urlsafe(16),
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    return token


# ============================================================
# ACCESS TOKEN
# ============================================================

def create_access_token(user_id: int) -> str:
    """Generate access token."""

    return create_token(
        user_id=user_id,
        token_type="access",
        expires_delta=timedelta(
            minutes=ACCESS_TOKEN_EXPIRE_MINUTES
        ),
    )


# ============================================================
# REFRESH TOKEN
# ============================================================

def create_refresh_token(user_id: int) -> str:
    """Generate refresh token."""

    return create_token(
        user_id=user_id,
        token_type="refresh",
        expires_delta=timedelta(
            days=REFRESH_TOKEN_EXPIRE_DAYS
        ),
    )


# ============================================================
# TOKEN PAIR
# ============================================================

def create_token_pair(user_id: int) -> dict[str, Any]:
    """Generate access and refresh tokens."""

    return {
        "access_token": create_access_token(user_id),
        "refresh_token": create_refresh_token(user_id),
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    }


# ============================================================
# DECODE TOKEN
# ============================================================

def decode_token(token: str) -> dict[str, Any]:
    """Decode and validate JWT token."""

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
            options={
                "require": ["sub", "type", "iat", "exp", "jti"],
            },
        )

        return payload

    except PyJWTError as exc:
        raise TokenError("Invalid or expired token.") from exc


# ============================================================
# VERIFY TOKEN
# ============================================================

def verify_token(
    token: str,
    expected_type: str = "access",
) -> dict[str, Any]:
    """Verify token and its type."""

    payload = decode_token(token)

    if payload.get("type") != expected_type:
        raise TokenError("Incorrect token type.")

    try:
        user_id = int(payload["sub"])
        if user_id <= 0:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise TokenError("Invalid user ID in token.")

    return payload


# ============================================================
# GET USER ID FROM TOKEN
# ============================================================

def get_token_subject(
    token: str,
    expected_type: str = "access",
) -> int:
    """Extract user ID from a verified token."""

    payload = verify_token(token, expected_type)

    return int(payload["sub"])


# ============================================================
# REFRESH ACCESS TOKEN
# ============================================================

def refresh_access_token(refresh_token: str) -> str:
    """Generate a new access token using refresh token."""

    user_id = get_token_subject(
        refresh_token,
        expected_type="refresh",
    )

    return create_access_token(user_id)
