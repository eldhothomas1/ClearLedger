from __future__ import annotations

from datetime import date as Date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserResponse(BaseModel):
    id: int
    email: EmailStr
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TransactionBase(BaseModel):
    date: Date
    merchant: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    category: str | None = Field(default=None, max_length=100)
    transaction_type: Literal["expense", "income"] = "expense"

    @field_validator("merchant")
    @classmethod
    def clean_merchant(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("merchant cannot be blank")
        return cleaned

    @field_validator("category")
    @classmethod
    def clean_category(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None


class TransactionCreate(TransactionBase):
    pass


class TransactionUpdate(BaseModel):
    date: Date | None = None
    merchant: str | None = Field(default=None, min_length=1, max_length=255)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    category: str | None = Field(default=None, max_length=100)
    transaction_type: Literal["expense", "income"] | None = None

    @field_validator("merchant")
    @classmethod
    def clean_optional_merchant(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("merchant cannot be blank")
        return cleaned

    @field_validator("category")
    @classmethod
    def clean_optional_category(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None

    @model_validator(mode="after")
    def reject_null_required_fields(self):
        for field in {"date", "merchant", "amount", "transaction_type"} & self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TransactionResponse(TransactionBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class TransactionListResponse(BaseModel):
    items: list[TransactionResponse]
    total: int
    limit: int
    offset: int


class ImportErrorDetail(BaseModel):
    row: int
    message: str


class ImportResponse(BaseModel):
    imported: int
    skipped_duplicates: int
    errors: list[ImportErrorDetail]


class CategorySummary(BaseModel):
    category: str
    transaction_count: int
    total_amount: Decimal


class MonthlySummary(BaseModel):
    month: str
    transaction_count: int
    income: Decimal
    expenses: Decimal
    net_cash_flow: Decimal


class SpendingSummary(BaseModel):
    transaction_count: int
    total_income: Decimal
    total_expenses: Decimal
    net_cash_flow: Decimal
    average_expense: Decimal
    by_category: list[CategorySummary]


class RecurringPayment(BaseModel):
    merchant: str
    category: str
    average_amount: Decimal
    frequency: Literal["weekly", "biweekly", "monthly", "quarterly"]
    occurrences: int
    last_date: Date
    next_expected_date: Date


class MonthlyChange(BaseModel):
    month: str
    total_expenses: Decimal
    previous_month_expenses: Decimal | None
    change_amount: Decimal | None
    change_percent: Decimal | None


class CategoryRank(BaseModel):
    category: str
    total_amount: Decimal
    rank: int
    share_percent: Decimal


class RollingAverage(BaseModel):
    month: str
    total_expenses: Decimal
    rolling_3mo_average: Decimal


class BudgetVariance(BaseModel):
    month: str
    category: str
    budget_amount: Decimal
    actual_spend: Decimal
    variance: Decimal
    percent_used: Decimal


class BudgetInput(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    category: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)

    @field_validator("month")
    @classmethod
    def validate_month(cls, value: str) -> str:
        datetime.strptime(value, "%Y-%m")
        return value

    @field_validator("category")
    @classmethod
    def clean_budget_category(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("category cannot be blank")
        return cleaned.title()


class BudgetResponse(BaseModel):
    id: int
    month: str
    category: str
    amount: Decimal
    spent: Decimal
    remaining: Decimal
    percent_used: Decimal
