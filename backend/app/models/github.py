from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin
from app.models.user import User


class GitHubAccount(IdMixin, TimestampMixin, Base):
    """A PWeb user's link to GitHub through the GitHub App.

    The user access token and refresh token are sealed together with AES-256-GCM, bound to
    this row. GitHub App user tokens expire after hours, and the refresh token after months,
    so a stolen database copy holds nothing that lasts. No password is ever involved.
    """

    __tablename__ = "github_accounts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    github_user_id: Mapped[int] = mapped_column(BigInteger)
    login: Mapped[str] = mapped_column(String(100))
    tokens_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str] = mapped_column(String(12), index=True)
    access_expires_at: Mapped[datetime | None]
    refresh_expires_at: Mapped[datetime | None]

    user: Mapped[User] = relationship()

    @property
    def encryption_context(self) -> str:
        return f"github_account:{self.id}"
