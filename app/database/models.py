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


# =========================================================
# USERS
# =========================================================

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        nullable=False
    )

    username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True
    )

    full_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    access: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False
    )

    # Доступный баланс Stars
    balance: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    # Рекламный баланс Stars
    ad_balance: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    # Отдельный баланс Coins
    coin_balance: Mapped[Decimal] = mapped_column(
        Numeric(20, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    pending_withdraw: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    total_withdrawn: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    referrer_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True
    )

    referral_rewarded: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False
    )


# =========================================================
# SUBSCRIPTIONS
# =========================================================

class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        nullable=False
    )

    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    invite_link: Mapped[str | None] = mapped_column(
        Text,
        nullable=True
    )

    type: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )


# =========================================================
# BOT LINKS
# =========================================================

class BotLink(Base):
    __tablename__ = "bots"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    username: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    link: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )


# =========================================================
# JOIN REQUESTS
# =========================================================

class JoinRequest(Base):
    __tablename__ = "join_requests"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(50),
        default="pending",
        server_default="pending",
        nullable=False
    )


# =========================================================
# STARS TASKS
# =========================================================

class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    owner_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    channel_username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True
    )

    channel_title: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    invite_link: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    reward: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.25"),
        server_default="0.25",
        nullable=False
    )

    max_users: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    completed_users: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="active",
        server_default="active",
        nullable=False
    )

    total_budget: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    spent_budget: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )


# =========================================================
# STARS TASK COMPLETIONS
# =========================================================

class TaskCompletion(Base):
    __tablename__ = "task_completions"

    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "user_id",
            name="uq_task_completion_task_user"
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    task_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    reward: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.25"),
        server_default="0.25",
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="frozen",
        server_default="frozen",
        nullable=False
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
        default=False,
        server_default="false",
        nullable=False
    )

    warning_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )


# =========================================================
# COIN TASKS
# =========================================================

class CoinTask(Base):
    __tablename__ = "coin_tasks"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    # Telegram ID владельца задания
    owner_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    # Название задания
    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    # Telegram ID канала или чата
    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    channel_username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True
    )

    channel_title: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    invite_link: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    # channel или chat
    task_type: Mapped[str] = mapped_column(
        String(20),
        default="channel",
        server_default="channel",
        nullable=False
    )

    # Награда одному исполнителю: от 700 до 3000 Coins
    reward: Mapped[Decimal] = mapped_column(
        Numeric(20, 2),
        nullable=False
    )

    # Максимальное количество выполнений
    max_users: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    # Количество успешных выполнений
    completed_users: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False
    )

    # active / paused / finished
    status: Mapped[str] = mapped_column(
        String(30),
        default="active",
        server_default="active",
        nullable=False
    )

    # Полный бюджет задания
    total_budget: Mapped[Decimal] = mapped_column(
        Numeric(20, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    # Сколько Coins уже выдано исполнителям
    spent_budget: Mapped[Decimal] = mapped_column(
        Numeric(20, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )


# =========================================================
# COIN TASK COMPLETIONS
# =========================================================

class CoinTaskCompletion(Base):
    __tablename__ = "coin_task_completions"

    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "user_id",
            name="uq_coin_task_completion_task_user"
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    # ID Coin-задания
    task_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    # Telegram ID исполнителя
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    # Сколько Coins было начислено
    reward: Mapped[Decimal] = mapped_column(
        Numeric(20, 2),
        nullable=False
    )

    # monitoring — награда начислена, идет проверка 7 дней
    # warning — пользователь отписался, дано время вернуться
    # completed — проверка 7 дней завершена
    # cancelled — награда списана за отписку
    status: Mapped[str] = mapped_column(
        String(30),
        default="monitoring",
        server_default="monitoring",
        nullable=False
    )

    # До какой даты проверяем подписку
    monitoring_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    # Время последней проверки подписки
    last_check: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Было ли отправлено предупреждение
    warning_sent: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False
    )

    # До какого времени пользователь может восстановить подписку
    warning_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Была ли награда уже списана
    reward_removed: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )


# =========================================================
# WITHDRAW REQUESTS
# =========================================================

class WithdrawRequest(Base):
    __tablename__ = "withdraw_requests"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False
    )

    target_username: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        server_default="pending",
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )


# =========================================================
# DAILY BONUS
# =========================================================

class DailyBonus(Base):
    __tablename__ = "daily_bonuses"

    id: Mapped[int] = mapped_column(
        primary_key=True
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        nullable=False
    )

    last_claim: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )