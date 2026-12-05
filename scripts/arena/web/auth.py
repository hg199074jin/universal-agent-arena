"""One-time local exchange-code handshake (R16). PoC for G1.

- code: >=128-bit random, 60s TTL, single consumption, atomically consumed.
- Cookie: HttpOnly, SameSite=Strict, Path=/, instance-specific name.
- Instance binding: a session minted on instance A is rejected by B.
- Origin/Host strictly same-origin; CSRF token bound per session.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field


def validate_landing_path(path: str) -> str:
    """Same-origin relative landing only: no scheme, no //, no backslash, no control chars."""
    if not isinstance(path, str) or not path.startswith("/"):
        raise ExchangeError("origin", "landing path must be origin-relative")
    if path.startswith("//") or "\\" in path or "#" in path:
        raise ExchangeError("origin", "landing path rejected")
    if any(ord(char) < 32 for char in path):
        raise ExchangeError("origin", "landing path control characters rejected")
    return path

EXCHANGE_TTL_SECONDS = 60
SESSION_TTL_SECONDS = 3600
CODE_BYTES = 16  # 128-bit minimum

EXCHANGE_ERRORS = {
    "missing": "CODE_INVALID",
    "unknown": "CODE_INVALID",
    "expired": "CODE_EXPIRED",
    "replayed": "CODE_REPLAYED",
    "instance": "INSTANCE_MISMATCH",
    "unauthorized": "RUN_UNAUTHORIZED",
    "origin": "ORIGIN_DENIED",
}


class ExchangeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.error_code = EXCHANGE_ERRORS.get(code, "CODE_INVALID")
        self.http_status = 401 if self.error_code in {"CODE_INVALID", "CODE_EXPIRED"} else (
            409 if self.error_code == "CODE_REPLAYED" else 403
        )


@dataclass
class Session:
    session_token: str
    instance_id: str
    csrf_token: str
    run_ids: set[str] = field(default_factory=set)
    # R13 (ADR-R01): CLI-issued scoped grants are READ-ONLY by default —
    # writes need explicit approval (R-T42 "read-only write refused").
    readonly_runs: set[str] = field(default_factory=set)
    # A scoped session may not perform INSTANCE-level writes either (create
    # runs, import packs, propose golden cases): "creation source must not
    # decide permission" (06 §R13) — otherwise a read-only session could
    # self-grant full access through create_run.
    scoped_readonly: bool = False
    created_at: float = field(default_factory=time.time)

    @property
    def mode(self) -> str:
        """Explicit capability: never inferred from ``run_ids`` truthiness."""
        return "SCOPED_READ_ONLY" if self.scoped_readonly else "FULL_OPERATOR"

    @property
    def namespace(self) -> str:
        """Non-secret, stable idempotency namespace (never the bearer token)."""
        return hashlib.sha256(
            f"{self.instance_id}:{self.session_token}".encode("utf-8")
        ).hexdigest()[:32]

    def is_valid(self) -> bool:
        return time.time() - self.created_at < SESSION_TTL_SECONDS

    def authorize(self, run_id: str) -> bool:
        return run_id in self.run_ids


class SessionRegistry:
    """In-memory single-use code store + live sessions (PoC scale)."""

    def __init__(self, instance_id: str):
        self.instance_id = instance_id
        self._codes: dict[str, float] = {}
        self._consumed: set[str] = set()
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def issue_code(self) -> str:
        code = secrets.token_hex(CODE_BYTES)
        with self._lock:
            self._codes[code] = time.time()
        return code

    def _consume(self, code: str) -> None:
        with self._lock:
            if code in self._consumed:
                raise ExchangeError("replayed", "code already consumed")
            if code not in self._codes:
                raise ExchangeError("unknown", "unknown code")
            issued = self._codes.pop(code)
            if time.time() - issued > EXCHANGE_TTL_SECONDS:
                raise ExchangeError("expired", "code expired")
            self._consumed.add(code)

    def exchange(
        self,
        code: str,
        *,
        origin: str,
        expected_origin: str,
        landing_path: str,
    ) -> tuple[Session, str]:
        if origin != expected_origin:
            raise ExchangeError("origin", "origin denied")
        if "#" in code or "\n" in code or " " in code:
            raise ExchangeError("missing", "malformed code")
        landing = validate_landing_path(landing_path)
        self._consume(code)
        session = Session(
            session_token=secrets.token_hex(32),
            instance_id=self.instance_id,
            csrf_token=secrets.token_hex(16),
        )
        with self._lock:
            self._sessions[session.session_token] = session
        return session, landing

    def session_by_token(self, cookie_value: str) -> Session:
        with self._lock:
            session = self._sessions.get(cookie_value)
        if session is None or not session.is_valid():
            raise ExchangeError("unknown", "no live session")
        return session

    def grant_run(self, cookie_value: str, run_id: str, *, readonly: bool = False) -> None:
        session = self.session_by_token(cookie_value)
        session.run_ids.add(run_id)
        if readonly:
            session.readonly_runs.add(run_id)
            # A CLI-issued read-only grant is a MINIMAL session: no instance writes.
            session.scoped_readonly = True

    def is_readonly_grant(self, cookie_value: str, run_id: str) -> bool:
        session = self.session_by_token(cookie_value)
        return run_id in session.readonly_runs

    def authorize_run(self, cookie_value: str, run_id: str) -> None:
        session = self.session_by_token(cookie_value)
        if not session.authorize(run_id):
            raise ExchangeError("unauthorized", "session not authorized for run")

    def check_csrf(self, cookie_value: str, csrf_header: str) -> None:
        session = self.session_by_token(cookie_value)
        if not hmac.compare_digest(session.csrf_token, csrf_header or ""):
            raise ExchangeError("origin", "csrf denied")

    def logout(self, cookie_value: str) -> None:
        with self._lock:
            self._sessions.pop(cookie_value, None)


def cookie_name(instance_id: str) -> str:
    digest = hmac.new(instance_id.encode(), b"cookie-name", hashlib.sha256).hexdigest()[:12]
    return f"arena-session-{digest}"


def cookie_header(instance_id: str, session_token: str, *, secure: bool = False) -> str:
    attributes = f"{cookie_name(instance_id)}={session_token}; HttpOnly; SameSite=Strict; Path=/"
    if secure:
        attributes += "; Secure"
    return attributes
