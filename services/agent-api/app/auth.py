"""JWT authentication and RBAC authorization helpers."""

from dataclasses import dataclass
import hmac
import time
from typing import FrozenSet

import jwt
from jwt import InvalidTokenError

from app.config import Settings

VALID_ROLES: FrozenSet[str] = frozenset({"viewer", "analyst", "admin", "research"})
USER_LOGIN_ROLES: FrozenSet[str] = frozenset({"viewer", "analyst", "admin"})
APPROVER_ROLES: FrozenSet[str] = frozenset({"analyst", "admin"})

# Exact RBAC matrix from docs/API-SPEC.md
TOOL_ROLES: dict[str, FrozenSet[str]] = {
    "describe_dataset": frozenset({"viewer", "analyst", "admin", "research"}),
    "read_crm": frozenset({"viewer", "analyst", "admin"}),
    "read_erp": frozenset({"analyst", "admin"}),
    "query_gold": frozenset({"viewer", "analyst", "admin"}),
    "get_lineage": frozenset({"viewer", "analyst", "admin"}),
    "search_documents": frozenset({"viewer", "analyst", "admin", "research"}),
    "get_document": frozenset({"viewer", "analyst", "admin", "research"}),
    "create_credit_request": frozenset({"analyst", "admin"}),
    "run_python": frozenset({"viewer", "analyst", "admin"}),
    "ask_research_agent": frozenset({"analyst", "admin"}),
}

KNOWN_TOOLS: FrozenSet[str] = frozenset(TOOL_ROLES.keys())


class AuthError(Exception):
    """Authentication or authorization error mapped to an HTTP status code."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class UserClaims:
    """Validated JWT claims extracted from Bearer token."""

    sub: str
    role: str
    iat: int
    exp: int
    raw_token: str


def is_tool_allowed(role: str, tool_name: str) -> bool:
    """Return True if role is permitted to call tool_name."""
    allowed = TOOL_ROLES.get(tool_name)
    if allowed is None:
        return False
    return role in allowed


def authenticate_user(username: str, password: str, settings: Settings) -> str:
    """Validate username/password against env credentials and return user role."""
    accounts = {
        "analyst": ("analyst", settings.analyst_password),
        "viewer": ("viewer", settings.viewer_password),
        "admin": ("admin", settings.admin_password),
    }
    entry = accounts.get(username.strip())
    if entry is None:
        raise AuthError(401, "Invalid username or password")

    role, expected_password = entry
    if not expected_password or not password:
        raise AuthError(401, "Invalid username or password")

    if not hmac.compare_digest(password.encode("utf-8"), expected_password.encode("utf-8")):
        raise AuthError(401, "Invalid username or password")

    return role


def issue_token(
    sub: str,
    role: str,
    settings: Settings,
    ttl_seconds: int | None = None,
) -> str:
    """Sign an HS256 JWT containing iss, sub, role, iat, and exp."""
    if not settings.jwt_secret:
        raise RuntimeError("JWT_SECRET must be configured")
    if role not in VALID_ROLES:
        raise ValueError(f"Unsupported role: {role}")
    now = int(time.time())
    ttl = ttl_seconds if ttl_seconds is not None else settings.jwt_ttl_seconds
    payload = {
        "iss": settings.jwt_issuer,
        "sub": sub,
        "role": role,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def verify_token(token: str, settings: Settings) -> UserClaims:
    """Verify HS256 JWT strictly (no 'none' algorithm, valid issuer, required claims)."""
    if not settings.jwt_secret:
        raise AuthError(500, "Server JWT configuration missing")
    if not token:
        raise AuthError(401, "Missing Bearer token")

    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError as exc:
        raise AuthError(401, f"Malformed token header: {exc}") from exc

    if header.get("alg") != "HS256":
        raise AuthError(401, "Unsupported JWT algorithm")

    try:
        decoded = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "role"]},
        )
    except InvalidTokenError as exc:
        raise AuthError(401, f"Invalid or expired token: {exc}") from exc

    sub = str(decoded.get("sub", "")).strip()
    role = str(decoded.get("role", "")).strip()
    if not sub:
        raise AuthError(401, "Token missing subject")
    if role not in VALID_ROLES:
        raise AuthError(403, f"Role '{role}' is not recognized")

    return UserClaims(
        sub=sub,
        role=role,
        iat=int(decoded.get("iat", 0)),
        exp=int(decoded["exp"]),
        raw_token=token,
    )


def extract_bearer_token(authorization_header: str | None) -> str:
    """Extract raw JWT token from Authorization: Bearer <token> header."""
    if not authorization_header:
        raise AuthError(401, "Authorization header required")
    parts = authorization_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthError(401, "Authorization header must be 'Bearer <token>'")
    return parts[1].strip()
