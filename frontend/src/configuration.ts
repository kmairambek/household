import { newKey } from "./keys";
import type { Component, PageDef, Resource, State, TypeDef } from "./types";

/** A readable, unused technical key. People see labels, never keys. */
export function makeKey(label: string, fallback = "entry") {
  const slug = label
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+|_+$/g, "")
    .slice(0, 48);
  return `${slug || fallback}_${newKey().replaceAll("-", "").slice(0, 6)}`;
}

/** Who can see and change something. Fixed once a collection or page exists. */
export const audiences = {
  everyone: { read: "household", write: "household" },
  adults_edit: { read: "household", write: "adults" },
  adults: { read: "adults", write: "adults" },
  me: { read: "private", write: "private" },
} as const;
export type Audience = keyof typeof audiences;
export const audienceOf = (policy?: { read: string; write: string }) =>
  (Object.keys(audiences) as Audience[]).find(
    (name) =>
      audiences[name].read === policy?.read &&
      audiences[name].write === policy?.write,
  );

type ConfigKind = "type" | "page" | "query" | "relation" | "workflow";
const archive = (kind: ConfigKind, key: string) => ({
  op: "config.archive",
  kind,
  key,
});

/** Everything to remove together, and the names a person should see first. */
export function removalPlan(state: State, kind: ConfigKind, key: string) {
  const live = (wanted: string) =>
    state.resources.filter((r) => r.kind === wanted);
  const pages = live("page") as Resource<PageDef>[];
  if (kind === "page") {
    const own = pages.find((p) => p.key === key);
    const elsewhere = new Set(
      pages
        .filter((p) => p.key !== key)
        .flatMap((p) => p.body.components.map((c) => c.query_key)),
    );
    const queries = new Set(
      (own?.body.components ?? [])
        .map((c) => c.query_key)
        .filter((q): q is string => Boolean(q) && !elsewhere.has(q)),
    );
    return {
      names: [] as string[],
      operations: [
        archive("page", key),
        ...[...queries].map((q) => archive("query", q)),
      ] as unknown[],
    };
  }
  if (kind !== "type")
    return { names: [] as string[], operations: [archive(kind, key)] };
  const names: string[] = [];
  const operations: unknown[] = [];
  const queries = live("query").filter((q) => q.body.type_key === key);
  const queryKeys = new Set(queries.map((q) => q.key));
  for (const rule of live("workflow").filter((w) => w.body.type_key === key)) {
    names.push(String(rule.body.label));
    operations.push(archive("workflow", rule.key));
  }
  for (const page of pages) {
    const rest = page.body.components.filter(
      (c) => c.type_key !== key && !queryKeys.has(c.query_key ?? ""),
    );
    if (rest.length === page.body.components.length) continue;
    names.push(page.body.title);
    operations.push(
      rest.length
        ? {
            op: "ui.put_page",
            key: page.key,
            definition: { ...page.body, components: withoutLoneRails(rest) },
          }
        : archive("page", page.key),
    );
  }
  operations.push(...queries.map((q) => archive("query", q.key)));
  for (const link of live("relation").filter((r) =>
    [r.body.from_type, r.body.to_type].includes(key),
  )) {
    names.push(String(link.body.label));
    operations.push(archive("relation", link.key));
  }
  // Other collections keep what they saved. They only stop asking for an entry of this one.
  for (const other of live("type") as Resource<TypeDef>[]) {
    if (
      other.key === key ||
      !other.body.fields.some((f) => f.type_key === key && !f.hidden)
    )
      continue;
    names.push(other.body.plural);
    operations.push({
      op: "schema.put_type",
      key: other.key,
      definition: {
        ...other.body,
        fields: other.body.fields.map((f) =>
          f.type_key === key ? { ...f, hidden: true, required: false } : f,
        ),
      },
    });
  }
  operations.push(archive("type", key));
  return { names, operations };
}

/** A swipe strip needs two blocks; a single survivor becomes an ordinary block. */
export function withoutLoneRails<T extends Component>(components: T[]): T[] {
  return components.map((c) =>
    c.rail && components.filter((other) => other.rail === c.rail).length < 2
      ? { ...c, rail: null }
      : c,
  );
}

export type RemovedItem = {
  kind: ConfigKind | "record";
  key: string;
  label: string;
  in: string;
  removed_at: string;
  needs: { kind: ConfigKind; key: string; label: string }[];
};

export function restoreOperations(item: RemovedItem) {
  return [
    ...item.needs.map(({ kind, key }) => ({ op: "config.restore", kind, key })),
    item.kind === "record"
      ? { op: "records.restore", key: item.key }
      : { op: "config.restore", kind: item.kind, key: item.key },
  ];
}
