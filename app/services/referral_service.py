from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from aiogram import Bot
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database.db import async_session
from app.database.models import User
from app.database.referral_models import (
    ActiveReferral,
    ReferralEarning,
    ReferralProfile,
)


MONEY_STEP = Decimal("0.01")

# level:
# (
#     required active referrals,
#     percent from Coins spending,
#     activation bonus Coins
# )
LEVELS = {
    1: (
        0,
        Decimal("1.00"),
        Decimal("500.00"),
    ),
    2: (
        5,
        Decimal("2.00"),
        Decimal("700.00"),
    ),
    3: (
        15,
        Decimal("3.00"),
        Decimal("900.00"),
    ),
    4: (
        30,
        Decimal("4.00"),
        Decimal("1200.00"),
    ),
    5: (
        50,
        Decimal("5.00"),
        Decimal("1500.00"),
    ),
    6: (
        100,
        Decimal("6.00"),
        Decimal("2000.00"),
    ),
    7: (
        200,
        Decimal("7.00"),
        Decimal("2500.00"),
    ),
    8: (
        400,
        Decimal("9.00"),
        Decimal("3000.00"),
    ),
    9: (
        700,
        Decimal("10.00"),
        Decimal("4000.00"),
    ),
    10: (
        1000,
        Decimal("12.00"),
        Decimal("5000.00"),
    ),
}


PARTNER_LEVEL = 13
PARTNER_PERCENT = Decimal("30.00")

PARTNER_REFERRAL_COINS = Decimal(
    "10000.00"
)

PARTNER_REFERRAL_STARS = Decimal(
    "0.50"
)


# =========================================================
# HELPERS
# =========================================================

def utcnow() -> datetime:
    return datetime.now(
        timezone.utc
    )


def money(
    value,
) -> Decimal:
    return Decimal(
        str(value or 0)
    ).quantize(
        MONEY_STEP,
        rounding=ROUND_HALF_UP,
    )


def format_amount(
    value,
) -> str:
    value = money(
        value
    )

    if value == value.to_integral():
        return str(
            int(value)
        )

    return (
        format(
            value,
            "f",
        )
        .rstrip("0")
        .rstrip(".")
    )


def calculate_level(
    active_referrals: int,
) -> int:
    result = 1

    for level, (
        required,
        _,
        _,
    ) in LEVELS.items():
        if active_referrals >= required:
            result = level

    return result


def get_level_percent(
    level: int,
) -> Decimal:
    safe_level = max(
        1,
        min(
            int(level or 1),
            10,
        ),
    )

    return LEVELS[
        safe_level
    ][1]


def get_referral_bonus(
    level: int,
) -> Decimal:
    safe_level = max(
        1,
        min(
            int(level or 1),
            10,
        ),
    )

    return LEVELS[
        safe_level
    ][2]


async def ensure_profile(
    session,
    user_id: int,
) -> ReferralProfile:
    profile = await session.scalar(
        select(
            ReferralProfile
        )
        .where(
            ReferralProfile.user_id
            == user_id
        )
        .with_for_update()
    )

    if profile is None:
        profile = ReferralProfile(
            user_id=user_id,
            level=1,
            active_referrals=0,
            total_referrals=0,
            earned_coins=Decimal(
                "0.00"
            ),
            earned_stars=Decimal(
                "0.00"
            ),
            referral_spend_coins=Decimal(
                "0.00"
            ),
            partner_status="regular",
        )

        session.add(
            profile
        )

        await session.flush()

    return profile


async def ensure_referral_relation(
    session,
    referred_user_id: int,
) -> ActiveReferral | None:
    """
    Находит связь реферала.

    Если старый start.py сохранил только
    User.referrer_id, функция сама создаёт
    недостающую запись ActiveReferral.
    """

    relation = await session.scalar(
        select(
            ActiveReferral
        )
        .where(
            ActiveReferral.referred_user_id
            == referred_user_id
        )
        .with_for_update()
    )

    if relation is not None:
        return relation

    referred_user = await session.scalar(
        select(
            User
        )
        .where(
            User.telegram_id
            == referred_user_id
        )
        .with_for_update()
    )

    if (
        referred_user is None
        or referred_user.referrer_id is None
        or referred_user.referrer_id
        == referred_user_id
    ):
        return None

    referrer = await session.scalar(
        select(
            User
        ).where(
            User.telegram_id
            == referred_user.referrer_id
        )
    )

    if referrer is None:
        return None

    relation = ActiveReferral(
        referrer_id=(
            referred_user.referrer_id
        ),
        referred_user_id=(
            referred_user_id
        ),
        activated=False,
        first_bonus_paid=False,
    )

    session.add(
        relation
    )

    profile = await ensure_profile(
        session,
        referred_user.referrer_id,
    )

    profile.total_referrals = (
        int(
            profile.total_referrals
            or 0
        )
        + 1
    )

    await session.flush()

    return relation


# =========================================================
# REGISTER REFERRAL
# =========================================================

async def register_referral_relation(
    referred_user_id: int,
    referrer_id: int,
) -> bool:
    if (
        referred_user_id <= 0
        or referrer_id <= 0
        or referred_user_id
        == referrer_id
    ):
        return False

    async with async_session() as session:
        referred_user = await session.scalar(
            select(
                User
            )
            .where(
                User.telegram_id
                == referred_user_id
            )
            .with_for_update()
        )

        referrer = await session.scalar(
            select(
                User
            ).where(
                User.telegram_id
                == referrer_id
            )
        )

        if (
            referred_user is None
            or referrer is None
        ):
            return False

        existing = await session.scalar(
            select(
                ActiveReferral
            ).where(
                ActiveReferral.referred_user_id
                == referred_user_id
            )
        )

        if existing is not None:
            return False

        if (
            referred_user.referrer_id
            is not None
            and referred_user.referrer_id
            != referrer_id
        ):
            return False

        referred_user.referrer_id = (
            referrer_id
        )

        session.add(
            ActiveReferral(
                referrer_id=referrer_id,
                referred_user_id=(
                    referred_user_id
                ),
                activated=False,
                first_bonus_paid=False,
            )
        )

        profile = await ensure_profile(
            session,
            referrer_id,
        )

        profile.total_referrals = (
            int(
                profile.total_referrals
                or 0
            )
            + 1
        )

        try:
            await session.commit()

        except IntegrityError:
            await session.rollback()
            return False

        return True


# =========================================================
# FIRST COMPLETED TASK
# =========================================================

async def activate_referral(
    bot: Bot,
    referred_user_id: int,
    source_type: str = "task",
) -> bool:
    """
    Вызывается после первого успешно выполненного
    Stars- или Coins-задания.

    Награда выдаётся только один раз.
    """

    async with async_session() as session:
        relation = await ensure_referral_relation(
            session=session,
            referred_user_id=(
                referred_user_id
            ),
        )

        if relation is None:
            await session.rollback()
            return False

        if (
            relation.activated
            or relation.first_bonus_paid
        ):
            await session.rollback()
            return False

        referrer = await session.scalar(
            select(
                User
            )
            .where(
                User.telegram_id
                == relation.referrer_id
            )
            .with_for_update()
        )

        if referrer is None:
            await session.rollback()
            return False

        profile = await ensure_profile(
            session,
            relation.referrer_id,
        )

        relation.activated = True
        relation.first_bonus_paid = True
        relation.activated_at = utcnow()

        profile.active_referrals = (
            int(
                profile.active_referrals
                or 0
            )
            + 1
        )

        if (
            profile.partner_status
            == "approved"
        ):
            profile.level = (
                PARTNER_LEVEL
            )

            bonus_coins = (
                PARTNER_REFERRAL_COINS
            )

            bonus_stars = (
                PARTNER_REFERRAL_STARS
            )

            display_level = (
                PARTNER_LEVEL
            )

            status_text = (
                "🤝 Партнёр"
            )

        else:
            profile.level = (
                calculate_level(
                    profile.active_referrals
                )
            )

            bonus_coins = (
                get_referral_bonus(
                    profile.level
                )
            )

            bonus_stars = Decimal(
                "0.00"
            )

            display_level = (
                profile.level
            )

            status_text = (
                "Обычный пользователь"
            )

        referrer.coin_balance = (
            money(
                referrer.coin_balance
            )
            + bonus_coins
        )

        if bonus_stars > 0:
            referrer.balance = (
                money(
                    referrer.balance
                )
                + bonus_stars
            )

        profile.earned_coins = (
            money(
                profile.earned_coins
            )
            + bonus_coins
        )

        profile.earned_stars = (
            money(
                profile.earned_stars
            )
            + bonus_stars
        )

        session.add(
            ReferralEarning(
                referrer_id=(
                    relation.referrer_id
                ),
                referred_user_id=(
                    referred_user_id
                ),
                earning_type=(
                    "activation_bonus"
                ),
                source_type=(
                    source_type
                ),
                source_amount=Decimal(
                    "0.00"
                ),
                reward_coins=(
                    bonus_coins
                ),
                reward_stars=(
                    bonus_stars
                ),
                percent_rate=Decimal(
                    "0.00"
                ),
            )
        )

        referrer_id = (
            relation.referrer_id
        )

        active_referrals = (
            profile.active_referrals
        )

        try:
            await session.commit()

        except IntegrityError:
            await session.rollback()
            return False

    notification = (
        "<b>🎉 Новый активный реферал!</b>\n\n"

        "Ваш реферал успешно выполнил "
        "первое задание.\n\n"

        f"Статус: "
        f"<b>{status_text}</b>\n"

        f"Уровень: "
        f"<b>{display_level}</b>\n"

        f"Активных рефералов: "
        f"<b>{active_referrals}</b>\n\n"

        f"Начислено: "
        f"<b>+{format_amount(bonus_coins)} "
        f"Coins</b>"
    )

    if bonus_stars > 0:
        notification += (
            "\nДополнительно: "
            f"<b>+{format_amount(bonus_stars)}⭐</b>"
        )

    try:
        await bot.send_message(
            chat_id=referrer_id,
            text=notification,
            parse_mode="HTML",
        )

    except Exception:
        pass

    return True


# =========================================================
# PERCENT FROM COINS SPENDING
# =========================================================

async def pay_referral_spend_reward(
    bot: Bot,
    referred_user_id: int,
    spent_coins,
    source_type: str,
) -> Decimal:
    spent = money(
        spent_coins
    )

    if spent <= 0:
        return Decimal(
            "0.00"
        )

    async with async_session() as session:
        relation = await ensure_referral_relation(
            session=session,
            referred_user_id=(
                referred_user_id
            ),
        )

        if relation is None:
            await session.rollback()

            return Decimal(
                "0.00"
            )

        referrer = await session.scalar(
            select(
                User
            )
            .where(
                User.telegram_id
                == relation.referrer_id
            )
            .with_for_update()
        )

        if referrer is None:
            await session.rollback()

            return Decimal(
                "0.00"
            )

        profile = await ensure_profile(
            session,
            relation.referrer_id,
        )

        # Если процент начисляется раньше первого
        # выполненного задания, активируем связь,
        # но первый бонус здесь не выдаём.
        if not relation.activated:
            relation.activated = True
            relation.activated_at = utcnow()

            profile.active_referrals = (
                int(
                    profile.active_referrals
                    or 0
                )
                + 1
            )

        if (
            profile.partner_status
            == "approved"
        ):
            profile.level = (
                PARTNER_LEVEL
            )

            percent = (
                PARTNER_PERCENT
            )

        else:
            profile.level = (
                calculate_level(
                    profile.active_referrals
                )
            )

            percent = (
                get_level_percent(
                    profile.level
                )
            )

        reward = (
            spent
            * percent
            / Decimal("100")
        ).quantize(
            MONEY_STEP,
            rounding=ROUND_HALF_UP,
        )

        if reward <= 0:
            await session.rollback()

            return Decimal(
                "0.00"
            )

        referrer.coin_balance = (
            money(
                referrer.coin_balance
            )
            + reward
        )

        profile.earned_coins = (
            money(
                profile.earned_coins
            )
            + reward
        )

        profile.referral_spend_coins = (
            money(
                profile.referral_spend_coins
            )
            + spent
        )

        session.add(
            ReferralEarning(
                referrer_id=(
                    relation.referrer_id
                ),
                referred_user_id=(
                    referred_user_id
                ),
                earning_type=(
                    "spend_percent"
                ),
                source_type=(
                    source_type
                ),
                source_amount=spent,
                reward_coins=reward,
                reward_stars=Decimal(
                    "0.00"
                ),
                percent_rate=percent,
            )
        )

        referrer_id = (
            relation.referrer_id
        )

        await session.commit()

    try:
        await bot.send_message(
            chat_id=referrer_id,
            text=(
                "<b>💰 Доход от трат реферала</b>\n\n"

                f"Потрачено: "
                f"<b>{format_amount(spent)} Coins</b>\n"

                f"Ваш процент: "
                f"<b>{format_amount(percent)}%</b>\n"

                f"Начислено: "
                f"<b>+{format_amount(reward)} Coins</b>"
            ),
            parse_mode="HTML",
        )

    except Exception:
        pass

    return reward