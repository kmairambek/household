import { expect, it } from "vitest";
import {
  arranged,
  arrangeOperation,
  moved,
  shownBlocks,
  together,
  viewOf,
} from "./personal";
import type { BlockView, PageView } from "./personal";
import { state } from "./test/fixtures";
import type { PageDef, Resource } from "./types";

const block = (key: string, rail?: string) => ({
  key,
  kind: "table",
  title: key,
  type_key: "books",
  query_key: null,
  fields: [],
  text: "",
  span: "full",
  rail: rail ?? null,
});
const page = (...components: ReturnType<typeof block>[]) =>
  ({
    kind: "page",
    key: "reading",
    owner_id: 1,
    body: { title: "Reading", components },
  }) as unknown as Resource<PageDef>;
const view = (...components: Partial<BlockView>[]): PageView => ({
  kind: "view",
  key: "v1",
  owner_id: 1,
  body: {
    page_key: "reading",
    components: components.map((c) => ({
      key: "",
      hidden: false,
      where: [],
      ...c,
    })),
  },
});
const keys = (items: { component: { key: string } }[]) =>
  items.map((i) => i.component.key);
const rating = { field: "rating", op: "gt" as const, value: 3 };

it("finds only the view of the open page", () => {
  const mine = view({ key: "a" });
  const home = { ...state, resources: [mine] };
  expect(viewOf(home, "reading")).toBe(mine);
  expect(viewOf(home, "home")).toBeUndefined();
});
it("keeps a personal order, places a new shared block after its neighbour and ignores removed ones", () => {
  const shared = page(block("a"), block("new"), block("b"), block("c"));
  const items = arranged(
    shared,
    view({ key: "c" }, { key: "gone" }, { key: "a" }, { key: "b" }),
  );
  expect(keys(items)).toEqual(["c", "a", "new", "b"]);
  expect(keys(arranged(page(block("first"), block("a")), view({ key: "a" })))) //
    .toEqual(["first", "a"]);
});
it("hides blocks, carries personal filters and never leaves a strip with one block", () => {
  const shared = page(block("a", "strip"), block("b", "strip"), block("c"));
  const shown = shownBlocks(
    arranged(
      shared,
      view({ key: "a", hidden: true }, { key: "c", where: [rating] }),
    ),
  );
  expect(shown.map((c) => [c.key, c.rail, c.where])).toEqual([
    ["b", null, []],
    ["c", null, [rating]],
  ]);
});
it("moves a strip as one thing and a block inside its strip", () => {
  const items = arranged(
    page(block("a"), block("b", "s"), block("c", "s"), block("d")),
  );
  expect(keys(moved(items, "a", 1))).toEqual(["b", "c", "a", "d"]);
  expect(keys(moved(items, "c", -1))).toEqual(["a", "c", "b", "d"]);
  expect(keys(moved(items, "b", -1))).toEqual(["b", "c", "a", "d"]);
  expect(keys(moved(items, "a", -1))).toEqual(["a", "b", "c", "d"]);
  expect(keys(moved(items, "d", 1))).toEqual(["a", "b", "c", "d"]);
});
it("saves nothing personal as a return to the shared page", () => {
  const shared = page(block("a", "s"), block("b"), block("c", "s"));
  const plain = together(arranged(shared));
  expect(keys(plain)).toEqual(["a", "c", "b"]);
  expect(arrangeOperation(shared, plain)).toEqual({
    op: "ui.arrange_page",
    key: "reading",
    components: [],
  });
  const there = moved(plain, "b", -1);
  expect(arrangeOperation(shared, there).components).toHaveLength(3);
  expect(arrangeOperation(shared, moved(there, "b", 1)).components).toEqual([]);
  const filtered = plain.map((i, n) => (n ? i : { ...i, where: [rating] }));
  expect(arrangeOperation(shared, filtered).components[0]).toEqual({
    key: "a",
    hidden: false,
    where: [rating],
  });
});
