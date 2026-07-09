from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import (
    BigInteger,
    String,
    Boolean,
    DateTime,
    Text,
    Integer,
    Numeric,
    func,
    UniqueConstraint
)


class Base(DeclarativeBase):
    pass


# ---------------- USERS ----------------

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True
    )

    username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True
    )

    full_name: Mapped[str] = mapped_column(
        String(255)
    )

    access: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )

    balance: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    ad_balance: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    pending_withdraw: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    total_withdrawn: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    referrer_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True
    )

    referral_rewarded: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )
# ---------------- SUBSCRIPTIONS ----------------

class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)

    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True
    )

    title: Mapped[str] = mapped_column(
        String(255)
    )

    invite_link: Mapped[str | None] = mapped_column(
        Text,
        nullable=True
    )

    type: Mapped[str] = mapped_column(
        String(20)
    )


# ---------------- BOT LINKS ----------------

class BotLink(Base):
    __tablename__ = "bots"

    id: Mapped[int] = mapped_column(primary_key=True)

    username: Mapped[str] = mapped_column(
        String(255)
    )

    link: Mapped[str] = mapped_column(
        Text
    )


# ---------------- JOIN REQUESTS ----------------

class JoinRequest(Base):
    __tablename__ = "join_requests"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        BigInteger
    )

    chat_id: Mapped[int] = mapped_column(
        BigInteger
    )

    status: Mapped[str] = mapped_column(
        String(50),
        default="pending"
    )


# ---------------- TASKS ----------------

class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)

    owner_id: Mapped[int] = mapped_column(
        BigInteger
    )

    chat_id: Mapped[int] = mapped_column(
        BigInteger
    )

    channel_username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True
    )

    channel_title: Mapped[str] = mapped_column(
        String(255)
    )

    invite_link: Mapped[str] = mapped_column(
        Text
    )

    reward: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.25")
    )

    max_users: Mapped[int] = mapped_column(
        Integer
    )

    completed_users: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="active"
    )

    total_budget: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    spent_budget: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True)
    )


# ---------------- TASK COMPLETIONS ----------------

class TaskCompletion(Base):
    __tablename__ = "task_completions"

    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "user_id"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    task_id: Mapped[int] = mapped_column(
        Integer
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger
    )

    reward: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.25")
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="frozen"
    )

    freeze_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    last_check: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    warning_sent: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )

    warning_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )
# ---------------- WITHDRAW REQUESTS ----------------

class WithdrawRequest(Base):
    __tablename__ = "withdraw_requests"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(BigInteger)

    target_username: Mapped[str] = mapped_column(String(255))

    amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00")
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="pending"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )
class DailyBonus(Base):
    __tablename__ = "daily_bonuses"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True
    )

    last_claim: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )