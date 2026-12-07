"""Page packs (LIB-PRT-27, LIB-PRT-28)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.fines.service import create_fee
from lms.members.models import Member
from lms.printing import common, quota
from lms.printing.models import FEE_KIND_PRINT_PACK, PrintPack
from lms.printing.rules import PACK_LIMIT, PACK_PAGES, PACK_PRICE


def pack_list_stmt(member_id: int, with_pages_left: bool | None) -> sa.Select[tuple[PrintPack]]:
    conditions: list[sa.ColumnElement[bool]] = [PrintPack.member_id == member_id]
    if with_pages_left is not None:
        conditions.append(PrintPack.pages_left > 0 if with_pages_left else PrintPack.pages_left == 0)
    return sa.select(PrintPack).where(*conditions).order_by(PrintPack.bought_on, PrintPack.id)


def buy_pack(db: Session, now: datetime.datetime, actor: User, member: Member) -> PrintPack:
    """LIB-PRT-27."""
    today = now.date()
    common.require_member_may_print(member, today)
    if quota.pack_count_with_pages(db, member.id) >= PACK_LIMIT:
        raise Conflict(
            "The member already has the most page packs allowed",
            code="PACK_LIMIT_REACHED",
            details={"limit": PACK_LIMIT},
        )
    pack = PrintPack(member_id=member.id, pages=PACK_PAGES, pages_left=PACK_PAGES, bought_on=today)
    db.add(pack)
    db.flush()
    fee = create_fee(db, now, actor, member_id=member.id, loan_id=None, kind=FEE_KIND_PRINT_PACK, amount=PACK_PRICE)
    pack.fee_id = fee.id
    common.audit(
        db,
        now,
        actor.id,
        "print_pack_bought",
        "print_pack",
        pack.id,
        {"member_id": member.id, "pages": pack.pages, "fee_id": fee.id, "amount": format_amount(PACK_PRICE)},
    )
    return pack
