from dataclasses import dataclass, field
from datetime import timedelta
from hmac import compare_digest

from sqlalchemy.orm import Session

from app.database import utc_now
from app.models import StaffSession
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.security import generate_token, hash_password, hash_session_token, verify_password

LOGIN_SESSION_SECONDS = 30 * 60
EMPLOYEE_SESSION_SECONDS = 8 * 60 * 60
DUMMY_PASSWORD_HASH = hash_password(generate_token())


class InvalidCredentials(Exception):
    pass


class InactiveSession(Exception):
    pass


@dataclass(frozen=True)
class IssuedSession:
    token: str = field(repr=False)
    csrf_token: str = field(repr=False)
    max_age: int


def matches_csrf(active_session: StaffSession | None, submitted: str | None) -> bool:
    return (
        active_session is not None
        and submitted is not None
        and compare_digest(active_session.csrf_token.encode(), submitted.encode())
    )


class AuthService:
    def __init__(self, session: Session) -> None:
        self.sessions = SessionRepository(session)
        self.users = UserRepository(session)

    def current_session(self, token: str | None) -> StaffSession | None:
        if token:
            return self.sessions.get_active(hash_session_token(token), utc_now())
        return None

    def create_login_session(self) -> IssuedSession:
        return self._issue_session(user_id=None, max_age=LOGIN_SESSION_SECONDS)

    def login(self, active_session: StaffSession, username: str, password: str) -> IssuedSession:
        user = self.users.get_by_username(username)
        password_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
        if not verify_password(password, password_hash) or user is None:
            raise InvalidCredentials

        if not self.sessions.invalidate(active_session.token_hash, utc_now()):
            raise InactiveSession
        return self._issue_session(user_id=user.id, max_age=EMPLOYEE_SESSION_SECONDS)

    def logout(self, active_session: StaffSession) -> None:
        self.sessions.invalidate(active_session.token_hash, utc_now())

    def _issue_session(self, *, user_id: int | None, max_age: int) -> IssuedSession:
        now = utc_now()
        token, csrf_token = generate_token(), generate_token()
        self.sessions.delete_expired(now)
        self.sessions.create(
            token_hash=hash_session_token(token),
            user_id=user_id,
            csrf_token=csrf_token,
            expires_at=now + timedelta(seconds=max_age),
        )
        return IssuedSession(token=token, csrf_token=csrf_token, max_age=max_age)
