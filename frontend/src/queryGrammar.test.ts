import { expect, it } from "vitest";
import { normalizeQuery, pageOperations, queryKey } from "./queryGrammar";
import { state } from "./test/fixtures";
it("reads legacy queries without modifying stored input", () => {
  const old = {
    type_key: "expenses",
    period: "current_month",
    date_field: "date",
    group_by_day: true,
    aggregate: "sum",
    aggregate_field: "amount",
  };
  const q = normalizeQuery(old);
  expect(q.period).toEqual({ kind: "this_month", field: "date" });
  expect(q.group_by?.bucket).toBe("day");
  expect(old.period).toBe("current_month");
});
it("bounds deterministic keys and rejects overwriting an unrelated saved query", () => {
  expect(queryKey("a".repeat(64), "b".repeat(64))).toHaveLength(63);
  expect(() =>
    pageOperations(
      "home",
      { title: "Home", description: "", order: 0 },
      [
        {
          component: {
            key: "metric",
            kind: "metric",
            title: "Count",
            fields: [],
            span: "half",
            text: "",
            type_key: "expense",
            query_key: null,
          },
          query: normalizeQuery({ type_key: "expense", aggregate: "count" }),
        },
      ],
      {
        ...state,
        resources: [
          {
            key: "q_home_metric",
            kind: "query",
            owner_id: 1,
            body: { type_key: "expense" },
          },
        ],
      },
    ),
  ).toThrow("used elsewhere");
});
