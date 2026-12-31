import type { Component, FieldDef, PageDef, Resource, State } from "./types";

export const periods = [
  "this_week",
  "last_week",
  "this_month",
  "last_month",
  "last_7_days",
  "last_30_days",
  "last_90_days",
  "this_year",
  "last_12_months",
  "all_time",
] as const;
export type PeriodKind = (typeof periods)[number];
export type Scalar = string | number | boolean | null;
export type Filter = {
  field: string;
  op:
    "eq" | "ne" | "lt" | "lte" | "gt" | "gte" | "contains" | "in" | "is_empty";
  value: Scalar | Scalar[];
};
const equal: Filter["op"][] = ["eq", "ne"];
const ordered: Filter["op"][] = ["lt", "lte", "gt", "gte"];
/** The comparisons that make sense for a kind of field. The server refuses the others. */
export function operators(kind: FieldDef["kind"]): Filter["op"][] {
  if (kind === "file") return ["is_empty"];
  const middle: Filter["op"][] =
    kind === "text"
      ? [...ordered, "contains"]
      : ["tags", "link", "record"].includes(kind)
        ? ["contains"]
        : ["member", "boolean"].includes(kind)
          ? []
          : ordered;
  return [...equal, ...middle, "in", "is_empty"];
}
export const groupable: FieldDef["kind"][] = [
  "date",
  "datetime",
  "text",
  "choice",
  "boolean",
  "tags",
  "member",
  "record",
];
export type QuerySpec = {
  type_key: string;
  where: Filter[];
  period: { kind: PeriodKind; field: string } | null;
  aggregate: "count" | "sum" | "avg" | "min" | "max" | null;
  aggregate_field: string | null;
  group_by: {
    field: string;
    bucket: "day" | "week" | "month" | "year" | null;
    top: number;
    others: boolean;
  } | null;
  compare: "previous_period" | null;
  order_by: string | null;
  descending: boolean;
  limit: number;
};
export function normalizeQuery(input: Record<string, unknown>): QuerySpec {
  const period =
    input.period === "current_month"
      ? { kind: "this_month", field: input.date_field }
      : input.period;
  const group = input.group_by_day
    ? { field: input.date_field, bucket: "day", top: 12, others: true }
    : input.group_by;
  return {
    type_key: String(input.type_key ?? ""),
    where: (input.where ?? []) as Filter[],
    period: (period ?? null) as QuerySpec["period"],
    aggregate: (input.aggregate ?? null) as QuerySpec["aggregate"],
    aggregate_field: (input.aggregate_field ?? null) as string | null,
    group_by: group
      ? {
          top: 12,
          others: true,
          bucket: null,
          ...(group as Pick<NonNullable<QuerySpec["group_by"]>, "field"> &
            Partial<NonNullable<QuerySpec["group_by"]>>),
        }
      : null,
    compare: (input.compare ?? null) as QuerySpec["compare"],
    order_by: (input.order_by ?? null) as string | null,
    descending: Boolean(input.descending),
    limit: Number(input.limit ?? 100),
  };
}
export type EditorBlock = { component: Component; query: QuerySpec };
export function editableBlocks(
  page: Resource<PageDef> | undefined,
  state: State,
): EditorBlock[] {
  return (page?.body.components ?? []).map((original) => {
    const saved = state.resources.find(
      (r) => r.kind === "query" && r.key === original.query_key,
    );
    const component =
      original.kind === "daily_totals"
        ? {
            ...original,
            kind: "chart" as const,
            chart: { type: "bar" as const, show_values: true },
          }
        : { ...original };
    return {
      component,
      query: normalizeQuery(
        saved?.body ?? {
          type_key: original.type_key,
          aggregate: original.kind === "metric" ? "count" : null,
        },
      ),
    };
  });
}
export function queryKey(page: string, block: string) {
  const full = `q_${page}_${block}`;
  if (full.length <= 64) return full;
  let hash = 2166136261;
  for (const ch of full) hash = Math.imul(hash ^ ch.charCodeAt(0), 16777619);
  return full.slice(0, 54) + "_" + (hash >>> 0).toString(16).padStart(8, "0");
}
export function pageOperations(
  pageKey: string,
  definition: Omit<PageDef, "components">,
  blocks: EditorBlock[],
  state: State,
) {
  const operations: unknown[] = [];
  const keys = new Set<string>();
  const components = blocks.map(({ component, query }) => {
    const c = {
      ...component,
      type_key: component.kind === "text" ? null : query.type_key,
      query_key: null as string | null,
    };
    if (c.kind !== "text" && c.kind !== "form") {
      const key = queryKey(pageKey, c.key);
      if (keys.has(key)) throw new Error("Duplicate block query key");
      keys.add(key);
      const previous = state.resources.find(
        (r) => r.kind === "query" && r.key === key,
      );
      const oldPage = state.resources.find(
        (r) => r.kind === "page" && r.key === pageKey,
      ) as Resource<PageDef> | undefined;
      if (
        previous &&
        !oldPage?.body.components.some((b) => b.query_key === key)
      )
        throw new Error("Query key is used elsewhere; rename this block");
      if (
        !previous ||
        JSON.stringify(normalizeQuery(previous.body)) !== JSON.stringify(query)
      )
        operations.push({ op: "query.save", key, definition: query });
      c.query_key = key;
    }
    return c;
  });
  operations.push({
    op: "ui.put_page",
    key: pageKey,
    definition: { ...definition, components },
  });
  return operations;
}
