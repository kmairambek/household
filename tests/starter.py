"""Useful household sample data built through the same public contract as AI."""

from datetime import date, timedelta

from household_sdk.contracts import ChangeRequest


def starter_request(version=0, key="household-starter-v1", today=None):
    today = today or date.today()
    definitions = [
        (
            "task",
            "Task",
            "Tasks",
            [
                {"key": "completed", "label": "Completed", "kind": "boolean"},
                {"key": "due", "label": "Due date", "kind": "date"},
                {"key": "assigned", "label": "Who is doing it?", "kind": "text"},
            ],
            [
                {
                    "title": "Water the plants",
                    "completed": False,
                    "due": today.isoformat(),
                    "assigned": "Sam",
                },
                {
                    "title": "Plan the weekend",
                    "completed": False,
                    "due": (today + timedelta(days=2)).isoformat(),
                    "assigned": "Alex",
                },
            ],
        ),
        (
            "grocery",
            "Grocery item",
            "Groceries",
            [
                {"key": "quantity", "label": "Quantity", "kind": "text"},
                {"key": "purchased", "label": "Purchased", "kind": "boolean"},
            ],
            [
                {"title": "Milk", "quantity": "2 litres", "purchased": False},
                {"title": "Apples", "quantity": "1 kilogram", "purchased": False},
            ],
        ),
        (
            "meal",
            "Meal",
            "Meals",
            [
                {"key": "day", "label": "Day", "kind": "date"},
                {"key": "notes", "label": "Ingredients and notes", "kind": "text"},
            ],
            [{"title": "Vegetable pasta", "day": today.isoformat(), "notes": "Pasta, tomatoes, courgette"}],
        ),
        (
            "expense",
            "Expense",
            "Expenses",
            [
                {"key": "amount", "label": "Amount", "kind": "money"},
                {"key": "date", "label": "Date", "kind": "date"},
                {
                    "key": "category",
                    "label": "Category",
                    "kind": "choice",
                    "options": ["Food", "Home", "Transport", "Other"],
                },
            ],
            [{"title": "Weekly groceries", "amount": "62.40", "date": today.isoformat(), "category": "Food"}],
        ),
    ]
    operations = []
    for order, (key_type, label, plural, fields, rows) in enumerate(definitions):
        operations.append(
            {
                "op": "schema.put_type",
                "key": key_type,
                "definition": {
                    "label": label,
                    "plural": plural,
                    "title_field": "title",
                    "policy": {"read": "household", "write": "household"},
                    "fields": [{"key": "title", "label": "Title", "kind": "text", "required": True}, *fields],
                },
            }
        )
        operations.append(
            {
                "op": "ui.put_page",
                "key": plural.lower(),
                "definition": {
                    "title": plural,
                    "order": order,
                    "description": "Shared with your household. Sample entries can be edited or archived.",
                    "components": [
                        {"key": "list", "kind": "table", "title": plural, "type_key": key_type},
                        {
                            "key": "add",
                            "kind": "form",
                            "title": "Add " + label.lower(),
                            "type_key": key_type,
                            "span": "half",
                        },
                    ],
                },
            }
        )
        for index, data in enumerate(rows):
            operations.append(
                {
                    "op": "records.create",
                    "key": f"sample_{key_type}_{index}",
                    "type_key": key_type,
                    "data": data,
                }
            )
    operations.append(
        {
            "op": "workflow.put",
            "key": "task_reminder",
            "definition": {
                "label": "Task due",
                "type_key": "task",
                "date_field": "due",
                "days_before": 1,
                "recipients": "household",
            },
        }
    )
    return ChangeRequest.model_validate(
        {
            "expected_version": version,
            "idempotency_key": key,
            "summary": "Created shared tasks, groceries, meal planning, expenses, and reminders with sample data.",
            "operations": operations,
        }
    )
