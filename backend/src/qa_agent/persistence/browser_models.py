from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from qa_agent.persistence.models import Base, Record


class PendingLogin(Record, Base):
    __tablename__ = "browser_login_flows"
    __table_args__ = (Index("ix_browser_flow_expiry", "expires_at"),)

    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    verifier: Mapped[str] = mapped_column(String(128))
    nonce: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BrowserSession(Record, Base):
    __tablename__ = "browser_sessions"
    __table_args__ = (Index("ix_browser_session_expiry", "expires_at"),)

    session_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
