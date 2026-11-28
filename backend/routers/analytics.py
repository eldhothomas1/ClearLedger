from collections import defaultdict
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Transaction, User
from backend.schemas import CategorySummary, MonthlySummary, RecurringPayment, SpendingSummary
from backend.security import get_current_user


router = APIRouter(prefix="/analytics", tags=["Analytics"])
CENT = Decimal("0.01")


def as_money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


def recurring_frequency(interval: float) -> str | None:
    if 5 <= interval <= 9:
        return "weekly"
    if 11 <= interval <= 17:
        return "biweekly"
    if 25 <= interval <= 35:
        return "monthly"
    if 80 <= interval <= 100:
        return "quarterly"
    return None


def expected_date(last_date: date, frequency: str, interval: float) -> date:
    months = 1 if frequency == "monthly" else 3 if frequency == "quarterly" else 0
    if not months:
        return last_date + timedelta(days=round(interval))

    month_index = last_date.month - 1 + months
    year = last_date.year + month_index // 12
    month = month_index % 12 + 1
    day = min(last_date.day, monthrange(year, month)[1])
    return date(year, month, day)


@router.get("/summary", response_model=SpendingSummary)
def spending_summary(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    filters = [Transaction.user_id == current_user.id]
    if date_from:
        filters.append(Transaction.date >= date_from)
    if date_to:
        filters.append(Transaction.date <= date_to)

    income_amount = case(
        (Transaction.transaction_type == "income", Transaction.amount),
        else_=0,
    )
    expense_amount = case(
        (Transaction.transaction_type == "expense", Transaction.amount),
        else_=0,
    )
    expense_average = case(
        (Transaction.transaction_type == "expense", Transaction.amount),
        else_=None,
    )
    totals = db.execute(
        select(
            func.count(Transaction.id),
            func.coalesce(func.sum(income_amount), 0),
            func.coalesce(func.sum(expense_amount), 0),
            func.coalesce(func.avg(expense_average), 0),
        ).where(*filters)
    ).one()

    category_name = func.coalesce(Transaction.category, "Uncategorized")
    category_rows = db.execute(
        select(
            category_name.label("category"),
            func.count(Transaction.id).label("transaction_count"),
            func.sum(Transaction.amount).label("total_amount"),
        )
        .where(*filters, Transaction.transaction_type == "expense")
        .group_by(category_name)
        .order_by(func.sum(Transaction.amount).desc())
    ).all()

    return SpendingSummary(
        transaction_count=totals[0],
        total_income=as_money(totals[1]),
        total_expenses=as_money(totals[2]),
        net_cash_flow=as_money(totals[1] - totals[2]),
        average_expense=as_money(totals[3]),
        by_category=[
            CategorySummary(
                category=row.category,
                transaction_count=row.transaction_count,
                total_amount=as_money(row.total_amount),
            )
            for row in category_rows
        ],
    )


@router.get("/monthly", response_model=list[MonthlySummary])
def monthly_spending(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    filters = [Transaction.user_id == current_user.id]
    if date_from:
        filters.append(Transaction.date >= date_from)
    if date_to:
        filters.append(Transaction.date <= date_to)

    rows = db.execute(
        select(Transaction.date, Transaction.amount, Transaction.transaction_type)
        .where(*filters)
        .order_by(Transaction.date)
    ).all()

    months: dict[str, dict[str, int | Decimal]] = {}
    for row in rows:
        month = row.date.strftime("%Y-%m")
        if month not in months:
            months[month] = {
                "transaction_count": 0,
                "income": Decimal("0"),
                "expenses": Decimal("0"),
            }
        months[month]["transaction_count"] += 1
        months[month]["income" if row.transaction_type == "income" else "expenses"] += row.amount

    return [
        MonthlySummary(
            month=month,
            transaction_count=values["transaction_count"],
            income=as_money(values["income"]),
            expenses=as_money(values["expenses"]),
            net_cash_flow=as_money(values["income"] - values["expenses"]),
        )
        for month, values in months.items()
    ]


@router.get("/recurring", response_model=list[RecurringPayment])
def recurring_payments(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.scalars(
        select(Transaction)
        .where(
            Transaction.user_id == current_user.id,
            Transaction.transaction_type == "expense",
        )
        .order_by(Transaction.merchant, Transaction.date)
    ).all()

    groups: dict[str, list[Transaction]] = defaultdict(list)
    for transaction in rows:
        groups[transaction.merchant.lower()].append(transaction)

    recurring = []
    for transactions in groups.values():
        if len(transactions) < 3:
            continue

        transactions.sort(key=lambda transaction: (transaction.date, transaction.id))

        intervals = [
            (current.date - previous.date).days
            for previous, current in zip(transactions, transactions[1:])
            if current.date > previous.date
        ]
        if len(intervals) < 2:
            continue

        typical_interval = median(intervals)
        frequency = recurring_frequency(typical_interval)
        if frequency is None:
            continue

        amounts = [transaction.amount for transaction in transactions]
        typical_amount = Decimal(str(median(amounts)))
        tolerance = max(Decimal("2.00"), typical_amount * Decimal("0.10"))
        if any(abs(amount - typical_amount) > tolerance for amount in amounts):
            continue

        latest = transactions[-1]
        recurring.append(
            RecurringPayment(
                merchant=latest.merchant,
                category=latest.category or "Uncategorized",
                average_amount=as_money(sum(amounts) / len(amounts)),
                frequency=frequency,
                occurrences=len(transactions),
                last_date=latest.date,
                next_expected_date=expected_date(latest.date, frequency, typical_interval),
            )
        )

    return sorted(recurring, key=lambda item: item.average_amount, reverse=True)
