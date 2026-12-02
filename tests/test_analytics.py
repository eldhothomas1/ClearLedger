def expense(date: str, amount: str, category: str = "Groceries"):
    return {
        "date": date,
        "merchant": "Test Merchant",
        "amount": amount,
        "category": category,
    }


def seed_three_months(client):
    # Monthly expense totals: Aug 100.00, Sep 150.00, Oct 120.00
    client.post("/transactions", json=expense("2026-08-10", "100.00"))
    client.post("/transactions", json=expense("2026-09-05", "90.00"))
    client.post("/transactions", json=expense("2026-09-20", "60.00"))
    client.post("/transactions", json=expense("2026-10-03", "120.00"))
    # Income must not affect the expense-only analyses.
    client.post(
        "/transactions",
        json={
            **expense("2026-10-15", "500.00", category="Income"),
            "merchant": "Paycheck",
            "transaction_type": "income",
        },
    )


def test_monthly_change(client):
    seed_three_months(client)

    response = client.get("/analytics/monthly-change")

    assert response.status_code == 200
    assert response.json() == [
        {
            "month": "2026-08",
            "total_expenses": "100.00",
            "previous_month_expenses": None,
            "change_amount": None,
            "change_percent": None,
        },
        {
            "month": "2026-09",
            "total_expenses": "150.00",
            "previous_month_expenses": "100.00",
            "change_amount": "50.00",
            "change_percent": "50.00",
        },
        {
            "month": "2026-10",
            "total_expenses": "120.00",
            "previous_month_expenses": "150.00",
            "change_amount": "-30.00",
            "change_percent": "-20.00",
        },
    ]


def test_rolling_average(client):
    seed_three_months(client)

    response = client.get("/analytics/rolling-average")

    assert response.status_code == 200
    assert response.json() == [
        {
            "month": "2026-08",
            "total_expenses": "100.00",
            "rolling_3mo_average": "100.00",
        },
        {
            "month": "2026-09",
            "total_expenses": "150.00",
            "rolling_3mo_average": "125.00",
        },
        {
            "month": "2026-10",
            "total_expenses": "120.00",
            "rolling_3mo_average": "123.33",
        },
    ]


def test_category_ranking(client):
    client.post("/transactions", json=expense("2026-10-02", "120.00", "Groceries"))
    client.post("/transactions", json=expense("2026-10-09", "80.00", "Groceries"))
    client.post("/transactions", json=expense("2026-10-11", "100.00", "Dining"))
    client.post(
        "/transactions", json=expense("2026-10-12", "100.00", "Transportation")
    )

    response = client.get("/analytics/category-ranking")
    body = response.json()

    assert response.status_code == 200
    assert body[0]["category"] == "Groceries"
    by_category = {item["category"]: item for item in body}
    assert by_category["Groceries"] == {
        "category": "Groceries",
        "total_amount": "200.00",
        "rank": 1,
        "share_percent": "50.00",
    }
    # Dining and Transportation tie at 100.00, so RANK() gives both rank 2.
    assert by_category["Dining"] == {
        "category": "Dining",
        "total_amount": "100.00",
        "rank": 2,
        "share_percent": "25.00",
    }
    assert by_category["Transportation"] == {
        "category": "Transportation",
        "total_amount": "100.00",
        "rank": 2,
        "share_percent": "25.00",
    }


def test_budget_variance(client):
    client.post("/transactions", json=expense("2026-10-04", "80.00", "Dining"))
    client.post("/transactions", json=expense("2026-10-18", "50.00", "Dining"))
    client.post("/transactions", json=expense("2026-10-07", "50.00", "Groceries"))

    client.put(
        "/budgets",
        json={"month": "2026-10", "category": "Dining", "amount": "100.00"},
    )
    client.put(
        "/budgets",
        json={"month": "2026-10", "category": "Groceries", "amount": "200.00"},
    )
    client.put(
        "/budgets",
        json={"month": "2026-10", "category": "Entertainment", "amount": "50.00"},
    )

    response = client.get("/analytics/budget-variance", params={"month": "2026-10"})

    assert response.status_code == 200
    assert response.json() == [
        {
            "month": "2026-10",
            "category": "Dining",
            "budget_amount": "100.00",
            "actual_spend": "130.00",
            "variance": "30.00",
            "percent_used": "130.00",
        },
        {
            "month": "2026-10",
            "category": "Entertainment",
            "budget_amount": "50.00",
            "actual_spend": "0.00",
            "variance": "-50.00",
            "percent_used": "0.00",
        },
        {
            "month": "2026-10",
            "category": "Groceries",
            "budget_amount": "200.00",
            "actual_spend": "50.00",
            "variance": "-150.00",
            "percent_used": "25.00",
        },
    ]


def test_budget_variance_rejects_invalid_month(client):
    response = client.get("/analytics/budget-variance", params={"month": "Oct-2026"})

    assert response.status_code == 422


def test_advanced_analytics_empty_without_data(client):
    assert client.get("/analytics/monthly-change").json() == []
    assert client.get("/analytics/rolling-average").json() == []
    assert client.get("/analytics/category-ranking").json() == []
    assert client.get("/analytics/budget-variance").json() == []
