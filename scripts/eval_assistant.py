#!/usr/bin/env python3
"""Live model evaluation in a disposable database; never touches an existing household.

uv run python scripts/eval_assistant.py --model qwen3:4b                    # dashboards
uv run python scripts/eval_assistant.py --model qwen3:4b --suite purposes   # new collections
uv run python scripts/eval_assistant.py --model qwen3:4b --suite fields     # people, links, tags, limits, files
uv run python scripts/eval_assistant.py --model qwen3:4b --suite reminders
uv run python scripts/eval_assistant.py --model qwen3:4b --suite spaces     # page and reminder at once, one question back
Uses the production intent, model, compiler, and kernel path. No model responses are mocked.
"""

import argparse
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--endpoint", default="http://127.0.0.1:11434/v1")
    parser.add_argument(
        "--suite",
        default="dashboards",
        choices=["dashboards", "purposes", "unseen", "fields", "reminders", "spaces"],
    )
    parser.add_argument("--case", type=int, action="append")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="household-dashboard-eval-") as folder:
        os.environ.update(
            DJANGO_SETTINGS_MODULE="config.settings",
            DJANGO_DEBUG="true",
            HOUSEHOLD_TESTING="1",
            DJANGO_SECRET_KEY=secrets.token_urlsafe(64),
            DATABASE_URL="sqlite:///" + folder + "/eval.sqlite3",
            AI_PROVIDER="local",
            AI_MODEL=args.model,
            AI_LOCAL_BASE_URL=args.endpoint,
            AI_BASE_URL="",
            AI_LOCAL_MODELS=args.model,
            TELEGRAM_MODE="off",
        )
        import django

        django.setup()
        from django.contrib.auth import get_user_model
        from django.core.management import call_command

        import household.agent as agent
        from household.agent import run_turn

        provider_call = agent.call_model
        responses = []

        def observe(messages, config=None):
            raw = provider_call(messages, config)
            responses.append(json.loads(raw))
            return raw

        agent.call_model = observe
        from household.kernel import describe, execute, query_rows
        from household.models import ChangeSet, Household, Member
        from household_sdk.contracts import ChangeRequest, Query

        if args.suite == "fields":
            from tests.evals.field_support import CASES, PEOPLE, assert_shape, seed_operations
        elif args.suite == "reminders":
            from tests.evals.reminder_support import CASES, assert_shape, seed_operations
        elif args.suite == "spaces":
            from tests.evals.space_support import CASES, assert_shape, seed_operations
        elif args.suite != "dashboards":
            from tests.evals.purpose_support import CASES, UNSEEN, assert_shape, seed_operations

            CASES = UNSEEN if args.suite == "unseen" else CASES
        else:
            from tests.evals.dashboard_support import CASES, assert_shape, seed_operations

        call_command("migrate", verbosity=0)
        results = []
        for case in CASES:
            if args.case and case["id"] not in args.case:
                continue
            user = get_user_model().objects.create_user("eval_" + str(case["id"]))
            actor = Member.objects.create(
                user=user,
                role="owner",
                household=Household.objects.create(
                    name="Synthetic evaluation",
                    locale=case["locale"],
                    timezone="Asia/Bishkek",
                    currency="KGS",
                ),
            )
            people = {}
            if args.suite == "fields":
                for name in PEOPLE:
                    other = get_user_model().objects.create_user(f"{name}_{case['id']}", first_name=name)
                    member = Member.objects.create(user=other, role="adult", household=actor.household)
                    people[name] = f"member_{member.pk}"
            seed = seed_operations(case, people) if people else seed_operations(case)
            if seed:
                execute(
                    actor,
                    ChangeRequest(
                        expected_version=0,
                        idempotency_key="eval-seed",
                        summary="Synthetic fixtures",
                        operations=seed,
                    ),
                )
            responses.clear()
            started, result = time.monotonic(), None
            row = {"case": case["id"], "valid": False, "shape": False}
            try:
                result = run_turn(
                    actor,
                    case["request"],
                    "evaluation",
                    locale=case["locale"],
                    current_page_key=case.get("page"),
                )
                if "answer" in case:
                    assert result.get("question") and not result["change"], "Did not ask back"
                    result = run_turn(
                        actor,
                        case["answer"],
                        "evaluation-answer",
                        locale=case["locale"],
                        answers=result["question"]["id"],
                    )
                if case.get("expect") == "nothing":
                    assert not result.get("change"), "Changed something for a message that asked for nothing"
                    row["valid"] = True
                    if people:
                        assert_shape(case, [], None, result["message"], people)
                    row["shape"] = True
                else:
                    assert result.get("change"), "No ChangeSet"
                    assert ChangeSet.objects.filter(household=actor.household).count() == bool(seed) + 1, (
                        "Expected one atomic model change"
                    )
                    context = describe(actor)
                    for resource in context["resources"]:
                        if resource["kind"] == "query":
                            query_rows(actor, Query.model_validate(resource["body"]))
                    row["valid"] = True
                    if people:

                        def rows(type_key, actor=actor):
                            return query_rows(actor, Query(type_key=type_key))["rows"]

                        assert_shape(case, context["resources"], rows, result["message"], people)
                    else:
                        assert_shape(case, context["resources"])
                    row["shape"] = True
                    row["operations"] = result["change"]["operation_count"]
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"[:600]
            row["reply"] = (result or {}).get("message", "")[:300]
            row["seconds"] = round(time.monotonic() - started, 2)
            row["model_calls"] = len(responses)
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.with_name(args.output.stem + f"-case-{case['id']}-responses.json").write_text(
                    json.dumps(responses, ensure_ascii=False, indent=2) + "\n"
                )
                args.output.write_text(json.dumps({"model": args.model, "cases": results}, indent=2) + "\n")
        valid = sum(r["valid"] for r in results)
        shaped = sum(r["shape"] for r in results)
        print(
            f"Valid applied plans: {valid}/{len(results)}; requested shapes: {shaped}/{len(results)}",
            flush=True,
        )
        return 0 if valid >= len(results) * 0.8 and shaped >= len(results) * 0.8 else 1


if __name__ == "__main__":
    raise SystemExit(main())
