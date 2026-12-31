import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import * as client from "../api";
import { applyLocale } from "../i18n";
import type { Filter } from "../queryGrammar";
import { state as home, type as books } from "../test/fixtures";
import type { FieldDef, RecordItem, Resource, State, TypeDef } from "../types";
import { entryText } from "../utils";
import { RecordForm } from "./Data";
import { FieldValue } from "./Fields";
import { FilterRows } from "./QueryControls";

const field = (kind: FieldDef["kind"], extra = {}): FieldDef => ({
  key: kind,
  label: kind[0].toUpperCase() + kind.slice(1),
  kind,
  required: false,
  options: [],
  read: "household",
  sealed: false,
  ...extra,
});
const title = books.body.fields[0];
const collection = (key: string, ...fields: FieldDef[]) =>
  ({
    ...books,
    key,
    body: {
      ...books.body,
      label: key,
      plural: key,
      fields: [title, ...fields],
    },
  }) as Resource<TypeDef>;
const link = field("record", { type_key: "places" });
const things = collection(
  "things",
  field("tags"),
  field("link"),
  field("member"),
  link,
  field("number", { min: 1, max: 5 }),
);
const state: State = {
  ...home,
  members: [
    { key: "member_1", name: "Alex", role: "owner", is_active: true },
    { key: "member_2", name: "Robin", role: "adult", is_active: false },
    { key: "member_3", name: "", role: "adult", is_active: false },
  ],
  resources: [things, collection("places")],
};
const thing = (data = {}, extra = {}): RecordItem => ({
  key: "lamp",
  kind: "record",
  owner_id: 1,
  version: 4,
  body: {
    type_key: "things",
    data: { title: "Lamp", ...data },
    visibility: "household",
  },
  ...extra,
});
const places = (truncated = false) => ({
  rows: [
    ["loft", "Loft"],
    ["attic", "Attic"],
  ].map(([key, name]) => ({ ...thing({ title: name }), key })),
  total: 2,
  truncated,
  value: null,
});
const sent = vi.fn<(path: string, body?: unknown) => Promise<unknown>>();
beforeEach(() => {
  applyLocale("en");
  sent.mockReset().mockResolvedValue(places());
  vi.spyOn(client, "api").mockImplementation(
    (path, body) => sent(path, body) as never,
  );
});
const open = (record?: RecordItem) => {
  const save = vi.fn().mockResolvedValue(undefined);
  const { container } = render(
    <RecordForm type={things} record={record} state={state} onSave={save} />,
  );
  return {
    save,
    submit: () => fireEvent.submit(container.querySelector("form")!),
    data: () => save.mock.calls[0][0][0].data as Record<string, unknown>,
  };
};
const write = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("saves a person, a linked entry, tags, a web address and a bounded number", async () => {
  const form = open();
  await screen.findByRole("option", { name: "Loft" });
  write(/^Title/, "Lamp");
  write(/^Tags/, "old, two   words,OLD,");
  write(/^Tags/, "blue");
  fireEvent.keyDown(screen.getByLabelText(/^Tags/), { key: "Enter" });
  // Pressing it once more does not send the form.
  expect(
    fireEvent.keyDown(screen.getByLabelText(/^Tags/), { key: "Enter" }),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Remove old" }));
  write("Link", "https://example.org/lamp");
  write("Member", "member_1");
  write("Record", "loft");
  write("Number", "4");
  // Only people who are here now can be chosen.
  expect(screen.queryByRole("option", { name: "Robin" })).toBeNull();
  expect(screen.getByLabelText("Number")).toHaveAttribute("max", "5");
  form.submit();
  await waitFor(() => expect(form.save).toHaveBeenCalled());
  expect(form.data()).toEqual({
    title: "Lamp",
    tags: ["two words", "blue"],
    link: "https://example.org/lamp",
    member: "member_1",
    record: "loft",
    number: 4,
  });
  // The next entry starts empty.
  await waitFor(() =>
    expect(screen.queryByText("two words")).not.toBeInTheDocument(),
  );
});

it("leaves a link alone when its entry cannot be seen, and can still replace it", async () => {
  const hidden = thing({}, { unseen: ["record"] });
  const kept = open(hidden);
  await screen.findByRole("option", { name: "Loft" });
  expect(screen.getByLabelText("Record")).toHaveDisplayValue(
    "Something you cannot see",
  );
  kept.submit();
  await waitFor(() => expect(kept.save).toHaveBeenCalled());
  expect(kept.data()).not.toHaveProperty("record");
  document.body.innerHTML = "";
  const cleared = open(hidden);
  await screen.findByRole("option", { name: "Loft" });
  write("Record", "");
  cleared.submit();
  await waitFor(() => expect(cleared.save).toHaveBeenCalled());
  expect(cleared.data().record).toBeNull();
});

it("keeps someone who left and an entry beyond the first list", async () => {
  sent.mockResolvedValue(places(true));
  const form = open(
    thing(
      { member: "member_2", record: "cellar" },
      { titles: { record: "Cellar" } },
    ),
  );
  const find = await screen.findByLabelText("Find in places");
  expect(screen.getByLabelText("Member")).toHaveDisplayValue("Robin");
  expect(screen.getByLabelText("Record")).toHaveDisplayValue("Cellar");
  fireEvent.change(find, { target: { value: "att" } });
  await waitFor(() =>
    expect(sent).toHaveBeenLastCalledWith(
      "/query",
      expect.objectContaining({
        where: [{ field: "title", op: "contains", value: "att" }],
      }),
    ),
  );
  form.submit();
  await waitFor(() => expect(form.save).toHaveBeenCalled());
  expect(form.data()).toMatchObject({ member: "member_2", record: "cellar" });
});

it("shows names and titles, never keys", () => {
  const known = thing(
    { member: "member_3", record: "loft", tags: ["a", "b"] },
    { titles: { record: "Loft" } },
  );
  const text = (kind: FieldDef["kind"], record = known) =>
    entryText(field(kind), record, state);
  expect(text("member")).toBe("Former member");
  expect(text("record")).toBe("Loft");
  expect(text("tags")).toBe("a, b");
  expect(text("record", thing({}, { unseen: ["record"] }))).toBe(
    "Something you cannot see",
  );
  expect(text("link", thing({ link: "https://www.example.org/" }))).toBe(
    "example.org",
  );
});

it("opens a web address in a new tab, and nothing else", () => {
  const show = (address: string) =>
    render(
      <FieldValue
        field={field("link")}
        record={thing({ link: address })}
        state={state}
      />,
    );
  show("https://example.org/a");
  const anchor = screen.getByRole("link", { name: "example.org/a" });
  expect(anchor).toHaveAttribute("target", "_blank");
  expect(anchor).toHaveAttribute("rel", "noopener noreferrer");
  show("javascript:alert(1)");
  expect(screen.getAllByRole("link")).toHaveLength(1);
});

it("filters by people and entries with a choice instead of a key", async () => {
  let current: Filter[] = [];
  function Rows() {
    const [where, setWhere] = useState<Filter[]>([
      { field: "record", op: "eq", value: "cellar" },
    ]);
    current = where;
    return (
      <FilterRows
        where={where}
        fields={things.body.fields}
        state={state}
        max={4}
        onChange={setWhere}
      />
    );
  }
  render(<Rows />);
  await screen.findByRole("option", { name: "Attic" });
  // A choice that is gone or out of reach is not silently replaced.
  expect(screen.getByLabelText(/^Value/)).toHaveDisplayValue(
    "Not in this list",
  );
  write(/^Value/, "attic");
  expect(current[0].value).toBe("attic");
  write("Condition", "in");
  await screen.findByRole("option", { name: "Attic" });
  const several = screen.getByLabelText(/^Value/) as HTMLSelectElement;
  for (const option of several.options) option.selected = true;
  fireEvent.change(several);
  expect(current[0].value).toEqual(["loft", "attic"]);
  write("Field", "member");
  const names = Array.from(
    (screen.getByLabelText("Condition") as HTMLSelectElement).options,
  ).map((option) => option.value);
  expect(names).toEqual(["eq", "ne", "in", "is_empty"]);
});
