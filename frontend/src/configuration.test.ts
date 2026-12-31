import { expect, it } from "vitest";
import {
  audienceOf,
  makeKey,
  removalPlan,
  restoreOperations,
} from "./configuration";
import { state, type } from "./test/fixtures";
import type { State } from "./types";

const block = (key: string, values = {}) => ({
  key,
  kind: "table",
  title: key,
  type_key: null,
  query_key: null,
  fields: [],
  text: "",
  span: "full",
  ...values,
});
const home: State = {
  ...state,
  resources: [
    type,
    { ...type, key: "films", body: { ...type.body, plural: "Films" } },
    { kind: "query", key: "q_books", body: { type_key: "books" }, owner_id: 1 },
    { kind: "query", key: "q_both", body: { type_key: "books" }, owner_id: 1 },
    {
      kind: "page",
      key: "reading",
      owner_id: 1,
      body: {
        title: "Reading",
        components: [
          block("a", { query_key: "q_books" }),
          block("b", { query_key: "q_both" }),
        ],
      },
    },
    {
      kind: "page",
      key: "home",
      owner_id: 1,
      body: {
        title: "Home",
        components: [
          block("c", { query_key: "q_both", rail: "strip" }),
          block("d", { type_key: "films", rail: "strip" }),
        ],
      },
    },
    {
      kind: "workflow",
      key: "due",
      body: { label: "Return books", type_key: "books" },
      owner_id: 1,
    },
  ],
};

it("makes readable keys from any language and never repeats one", () => {
  expect(makeKey("Été films!")).toMatch(/^ete_films_[a-z0-9]{6}$/);
  expect(makeKey("Фильмы", "collection")).toMatch(/^collection_[a-z0-9]{6}$/);
  expect(makeKey("2026 plans")).toMatch(/^plans_/);
  expect(makeKey("a")).not.toBe(makeKey("a"));
});
it("removes a collection with what depends on it and keeps other blocks", () => {
  const plan = removalPlan(home, "type", "books");
  expect(plan.names).toEqual(["Return books", "Reading", "Home"]);
  expect(plan.operations).toMatchObject([
    { op: "config.archive", kind: "workflow", key: "due" },
    { op: "config.archive", kind: "page", key: "reading" },
    {
      op: "ui.put_page",
      key: "home",
      definition: { components: [{ key: "d", rail: null }] },
    },
    { op: "config.archive", kind: "query", key: "q_books" },
    { op: "config.archive", kind: "query", key: "q_both" },
    { op: "config.archive", kind: "type", key: "books" },
  ]);
});
it("stops asking for entries of a removed collection and keeps what points to them", () => {
  const pointing = { ...type.body.fields[1], key: "book", type_key: "books" };
  const loan = {
    ...type,
    key: "loan",
    body: {
      ...type.body,
      plural: "Loans",
      fields: [
        type.body.fields[0],
        { ...pointing, kind: "record" as const, required: true },
      ],
    },
  };
  const plan = removalPlan(
    { ...state, resources: [type, loan] },
    "type",
    "books",
  );
  expect(plan.names).toEqual(["Loans"]);
  expect(plan.operations).toMatchObject([
    {
      op: "schema.put_type",
      key: "loan",
      definition: {
        fields: [
          { key: "title" },
          { key: "book", hidden: true, required: false },
        ],
      },
    },
    { op: "config.archive", kind: "type", key: "books" },
  ]);
});
it("removes a page with only the queries no other page shows", () => {
  expect(removalPlan(home, "page", "reading").operations).toEqual([
    { op: "config.archive", kind: "page", key: "reading" },
    { op: "config.archive", kind: "query", key: "q_books" },
  ]);
});
it("restores what an item needs before the item", () => {
  const item = { key: "p", label: "P", in: "", removed_at: "" };
  expect(
    restoreOperations({
      ...item,
      kind: "page",
      needs: [{ kind: "type", key: "books", label: "Books" }],
    }),
  ).toEqual([
    { op: "config.restore", kind: "type", key: "books" },
    { op: "config.restore", kind: "page", key: "p" },
  ]);
  expect(restoreOperations({ ...item, kind: "record", needs: [] })).toEqual([
    { op: "records.restore", key: "p" },
  ]);
});
it("names the audience of an existing policy", () => {
  expect(audienceOf({ read: "household", write: "adults" })).toBe(
    "adults_edit",
  );
  expect(audienceOf({ read: "adults", write: "household" })).toBeUndefined();
});
