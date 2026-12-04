from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import StaffSession


class SessionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self, *, token_hash: str, user_id: int | None, csrf_token: str, expires_at: datetime
    ) -> StaffSession:
        record = StaffSession(
            token_hash=token_hash, user_id=user_id, csrf_token=csrf_token, expires_at=expires_at
        )
        self.session.add(record)
        self.session.flush()
        return record

    def get_active(self, token_hash: str, now: datetime) -> StaffSession | None:
        return self.session.scalar(
            select(StaffSession).where(
                StaffSession.token_hash == token_hash, StaffSession.expires_at > now
            )
        )

    def invalidate(self, token_hash: str, now: datetime) -> bool:
        result = self.session.execute(
            delete(StaffSession).where(
                StaffSession.token_hash == token_hash, StaffSession.expires_at > now
            )
        )
        return result.rowcount == 1

    def delete_expired(self, now: datetime) -> None:
        self.session.execute(delete(StaffSession).where(StaffSession.expires_at <= now))
