# The contract, version 1.0

`household.v1` is the one language for changing a household. The screens, the assistant, Telegram, connected
apps and template files all use it, and `kernel.execute` checks every change against it.

- [`contracts/household.v1.0.schema.json`](../contracts/household.v1.0.schema.json) is version 1.0. It never changes.
- [`contracts/household.v1.schema.json`](../contracts/household.v1.schema.json) is the version in this source code,
  generated from `household_sdk/contracts.py`.

## What you can rely on

A change request that is valid in 1.0 is valid in every later `household.v1`, and means the same. Later versions
may add operations, fields, values and higher limits. They may not remove or rename a word, lower a limit, change
a default, or require something new. `tests/test_contract_one.py` compares the two files and fails otherwise. If
that is ever necessary, it becomes `household.v2`, and `household.v1` keeps working beside it.

So an app you write today should ignore words it does not know in what it reads, and send only words it knows.

What the promise does not cover: the look of pages, the exact text of messages, the order of unsorted entries,
and how the assistant understands a sentence. Let a program look at the *code* of an error, not at its text.

## Before 1.0

`current_month`, `date_field`, `group_by_day` and the block `daily_totals` came from a time when daily spending
was a special case. They are gone. An upgrade rewrites everything a family saved with them, including the history
that undo needs. A program of your own that still sends them gets a validation error; send this instead:

| Before | Now |
| --- | --- |
| `"period": "current_month", "date_field": "day"` | `"period": {"kind": "this_month", "field": "day"}` |
| `"group_by_day": true` | `"group_by": {"field": "day", "bucket": "day"}` |
| `"kind": "daily_totals"` | `"kind": "chart", "chart": {"type": "bar"}` |
