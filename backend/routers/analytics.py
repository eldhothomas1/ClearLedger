from collections import defaultdict
from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Integer, and_, case, cast, extract, func, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Budget, Transaction, User
from backend.schemas import (
    BudgetVariance,
    CategoryRank,
    CategorySummary,
    MonthlyChange,
    MonthlySummary,
    RecurringPayment,
    RollingAverage,
    SpendingSummary,
)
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


def monthly_expense_totals(user_id: int, date_from: date | None, date_to: date | None):
    """Subquery of total expenses per calendar month: (year, month, total_expenses)."""
    year = cast(extract("year", Transaction.date), Integer).label("year")
    month = cast(extract("month", Transaction.date), Integer).label("month")
    filters = [
        Transaction.user_id == user_id,
        Transaction.transaction_type == "expense",
    ]
    if date_from:
        filters.append(Transaction.date >= date_from)
    if date_to:
        filters.append(Transaction.date <= date_to)
    return (
        select(year, month, func.sum(Transaction.amount).label("total_expenses"))
        .where(*filters)
        .group_by(year, month)
        .subquery()
    )


def month_label(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


@router.get("/monthly-change", response_model=list[MonthlyChange])
def monthly_change(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    monthly = monthly_expense_totals(current_user.id, date_from, date_to)
    previous = func.lag(monthly.c.total_expenses).over(
        order_by=[monthly.c.year, monthly.c.month]
    )
    statement = select(
        monthly.c.year,
        monthly.c.month,
        monthly.c.total_expenses,
        previous.label("previous_month_expenses"),
        (monthly.c.total_expenses - previous).label("change_amount"),
        (
            (monthly.c.total_expenses - previous) * 100.0 / func.nullif(previous, 0)
        ).label("change_percent"),
    ).order_by(monthly.c.year, monthly.c.month)

    rows = db.execute(statement).all()
    return [
        MonthlyChange(
            month=month_label(row.year, row.month),
            total_expenses=as_money(row.total_expenses),
            previous_month_expenses=(
                as_money(row.previous_month_expenses)
                if row.previous_month_expenses is not None
                else None
            ),
            change_amount=(
                as_money(row.change_amount) if row.change_amount is not None else None
            ),
            change_percent=(
                as_money(row.change_percent) if row.change_percent is not None else None
            ),
        )
        for row in rows
    ]


@router.get("/rolling-average", response_model=list[RollingAverage])
def rolling_average(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    monthly = monthly_expense_totals(current_user.id, date_from, date_to)
    statement = select(
        monthly.c.year,
        monthly.c.month,
        monthly.c.total_expenses,
        func.avg(monthly.c.total_expenses)
        .over(order_by=[monthly.c.year, monthly.c.month], rows=(-2, 0))
        .label("rolling_3mo_average"),
    ).order_by(monthly.c.year, monthly.c.month)

    rows = db.execute(statement).all()
    return [
        RollingAverage(
            month=month_label(row.year, row.month),
            total_expenses=as_money(row.total_expenses),
            rolling_3mo_average=as_money(row.rolling_3mo_average),
        )
        for row in rows
    ]


@router.get("/category-ranking", response_model=list[CategoryRank])
def category_ranking(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    filters = [
        Transaction.user_id == current_user.id,
        Transaction.transaction_type == "expense",
    ]
    if date_from:
        filters.append(Transaction.date >= date_from)
    if date_to:
        filters.append(Transaction.date <= date_to)

    category_name = func.coalesce(Transaction.category, "Uncategorized")
    totals = (
        select(
            category_name.label("category"),
            func.sum(Transaction.amount).label("total_amount"),
        )
        .where(*filters)
        .group_by(category_name)
        .subquery()
    )
    statement = select(
        totals.c.category,
        totals.c.total_amount,
        func.rank().over(order_by=totals.c.total_amount.desc()).label("rank"),
        (
            totals.c.total_amount * 100.0 / func.sum(totals.c.total_amount).over()
        ).label("share_percent"),
    ).order_by(totals.c.total_amount.desc())

    rows = db.execute(statement).all()
    return [
        CategoryRank(
            category=row.category,
            total_amount=as_money(row.total_amount),
            rank=row.rank,
            share_percent=as_money(row.share_percent),
        )
        for row in rows
    ]


@router.get("/budget-variance", response_model=list[BudgetVariance])
def budget_variance(
    month: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    spend_year = cast(extract("year", Transaction.date), Integer).label("year")
    spend_month = cast(extract("month", Transaction.date), Integer).label("month")
    category_spend = (
        select(
            spend_year,
            spend_month,
            func.lower(Transaction.category).label("category"),
            func.sum(Transaction.amount).label("actual_spend"),
        )
        .where(
            Transaction.user_id == current_user.id,
            Transaction.transaction_type == "expense",
            Transaction.category.is_not(None),
        )
        .group_by(spend_year, spend_month, func.lower(Transaction.category))
        .cte("category_spend")
    )

    budget_year = cast(extract("year", Budget.month), Integer)
    budget_month = cast(extract("month", Budget.month), Integer)
    actual = func.coalesce(category_spend.c.actual_spend, 0)
    statement = (
        select(
            Budget.month,
            Budget.category,
            Budget.amount.label("budget_amount"),
            actual.label("actual_spend"),
            (actual - Budget.amount).label("variance"),
            (actual * 100.0 / Budget.amount).label("percent_used"),
        )
        .select_from(Budget)
        .outerjoin(
            category_spend,
            and_(
                category_spend.c.year == budget_year,
                category_spend.c.month == budget_month,
                category_spend.c.category == func.lower(Budget.category),
            ),
        )
        .where(Budget.user_id == current_user.id)
        .order_by(Budget.month, Budget.category)
    )
    if month:
        try:
            selected_month = datetime.strptime(month, "%Y-%m").date().replace(day=1)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail="Month must use YYYY-MM format"
            ) from exc
        statement = statement.where(Budget.month == selected_month)

    rows = db.execute(statement).all()
    return [
        BudgetVariance(
            month=row.month.strftime("%Y-%m"),
            category=row.category,
            budget_amount=as_money(row.budget_amount),
            actual_spend=as_money(row.actual_spend),
            variance=as_money(row.variance),
            percent_used=as_money(row.percent_used),
        )
        for row in rows
    ]
