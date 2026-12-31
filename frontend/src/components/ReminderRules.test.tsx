import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { applyLocale } from "../i18n";
import { state, type } from "../test/fixtures";
import { ReminderRules } from "./ReminderRules";
import { RemovedItems } from "./RemovedItems";
import type { Resource, TypeDef } from "../types";
vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()),
  api: vi.fn(),
}));
beforeEach(() => applyLocale("en"));
const undated: Resource<TypeDef> = {
  ...type,
  body: {
    ...type.body,
    fields: type.body.fields.filter((f) => f.kind !== "date"),
  },
};
const dated: Resource<TypeDef> = {
  ...type,
  body: {
    ...type.body,
    fields: [
      ...type.body.fields,
      { ...type.body.fields[0], key: "due", label: "Due", kind: "date" },
    ],
  },
};

it("creates a reminder before a date without the assistant", async () => {
  const mutate = vi.fn().mockResolvedValue(undefined);
  render(
    <ReminderRules state={{ ...state, resources: [dated] }} mutate={mutate} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "New reminder" }));
  fireEvent.change(screen.getByLabelText("Name"), {
    target: { value: "Return it" },
  });
  fireEvent.change(screen.getByLabelText("Days of notice"), {
    target: { value: "3" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save reminder" }));
  await waitFor(() => expect(mutate).toHaveBeenCalledOnce());
  expect(mutate.mock.calls[0][0]).toMatchObject([
    {
      op: "workflow.put",
      definition: {
        label: "Return it",
        type_key: "books",
        schedule: "date",
        date_field: "due",
        days_before: 3,
        weekdays: [],
      },
    },
  ]);
});
it("repeats every few days from the last time, and by the hour only with a clock", async () => {
  const timed: Resource<TypeDef> = {
    ...dated,
    body: {
      ...dated.body,
      fields: [
        ...dated.body.fields,
        { ...type.body.fields[0], key: "last", label: "Last", kind: "date" },
        {
          ...type.body.fields[0],
          key: "taken",
          label: "Taken",
          kind: "datetime",
        },
      ],
    },
  };
  const mutate = vi.fn().mockResolvedValue(undefined);
  render(
    <ReminderRules state={{ ...state, resources: [timed] }} mutate={mutate} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "New reminder" }));
  const set = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  const definition = () => mutate.mock.calls.at(-1)![0][0].definition;
  set("Name", "Water");
  set("When", "every");
  set("Repeat every", "3");
  set("Hours, days or longer", "day");
  set("Which date", "last");
  set("Time of day (optional)", "20:00");
  set("Until", "due");
  // Notice that is as long as the pause itself would never stop.
  expect(screen.getByLabelText("Days of notice")).toHaveAttribute("max", "2");
  fireEvent.click(screen.getByRole("button", { name: "Save reminder" }));
  await waitFor(() => expect(mutate).toHaveBeenCalledOnce());
  expect(definition()).toMatchObject({
    schedule: "every",
    date_field: "last",
    days_before: 0,
    every: {
      count: 3,
      unit: "day",
      time: "20:00",
      date_means: "last",
      entries: "each",
      until_field: "due",
    },
  });

  fireEvent.click(screen.getByRole("button", { name: "New reminder" }));
  set("Name", "Pill");
  set("When", "every");
  set("Repeat every", "8");
  set("Hours, days or longer", "hour");
  expect(screen.getByLabelText("Which date")).toHaveValue("taken");
  expect(
    within(screen.getByLabelText("Which date")).queryByText("Last"),
  ).toBeNull();
  expect(screen.queryByLabelText("Time of day (optional)")).toBeNull();
  expect(screen.queryByLabelText("Days of notice")).toBeNull();
  set("Which entries", "newest");
  expect(screen.queryByLabelText("This date says")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save reminder" }));
  await waitFor(() => expect(mutate).toHaveBeenCalledTimes(2));
  expect(definition()).toMatchObject({
    date_field: "taken",
    every: { count: 8, unit: "hour", time: null, entries: "newest" },
  });

  // Back to an ordinary reminder, nothing of the repetition stays behind.
  fireEvent.click(screen.getByRole("button", { name: "New reminder" }));
  set("Name", "Return it");
  set("When", "every");
  set("When", "date");
  fireEvent.click(screen.getByRole("button", { name: "Save reminder" }));
  await waitFor(() => expect(mutate).toHaveBeenCalledTimes(3));
  expect(definition()).toMatchObject({ schedule: "date", every: null });
});
it("says in words how a reminder repeats", () => {
  const every = {
    count: 1,
    unit: "week",
    time: null,
    date_means: "next",
    entries: "each",
    until_field: null,
  };
  const rule = (key: string, values: object) => ({
    kind: "workflow",
    key,
    owner_id: 1,
    body: {
      label: key,
      type_key: "books",
      schedule: "every",
      date_field: "due",
      days_before: 0,
      offset_days: 0,
      weekdays: [],
      recipients: "household",
      enabled: true,
      every: { ...every, ...values },
    },
  });
  render(
    <ReminderRules
      state={{
        ...state,
        resources: [
          dated,
          rule("a", {}),
          rule("b", {
            count: 3,
            unit: "day",
            date_means: "last",
            time: "20:00",
          }),
          rule("c", { entries: "newest", date_means: "last" }),
        ],
      }}
      mutate={vi.fn()}
    />,
  );
  expect(screen.getByText(/· every week from Due on ·/)).toBeVisible();
  expect(screen.getByText(/· every 3 days at 20:00 after Due ·/)).toBeVisible();
  expect(
    screen.getByText(/· every week when nothing new was added ·/),
  ).toBeVisible();
});
it("offers only weekdays for a collection without dates, and pauses a rule", async () => {
  const mutate = vi.fn().mockResolvedValue(undefined);
  const rule = {
    kind: "workflow",
    key: "tidy",
    owner_id: 1,
    body: {
      label: "Tidy shelf",
      type_key: "books",
      schedule: "weekly",
      date_field: null,
      days_before: 0,
      offset_days: 0,
      weekdays: [5],
      recipients: "household",
      enabled: true,
    },
  };
  render(
    <ReminderRules
      state={{ ...state, resources: [undated, rule] }}
      mutate={mutate}
    />,
  );
  expect(screen.getByText(/every Sat/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("On"));
  await waitFor(() =>
    expect(mutate.mock.calls[0][0][0].definition.enabled).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "New reminder" }));
  expect(screen.getByLabelText("When")).toHaveValue("weekly");
  expect(screen.getByLabelText("When").children).toHaveLength(1);
});
it("brings back a page together with the collection it needs", async () => {
  vi.mocked(api).mockResolvedValue({
    truncated: false,
    items: [
      {
        kind: "page",
        key: "reading",
        label: "Reading",
        in: "",
        removed_at: "2026-12-30T10:00:00Z",
        needs: [
          { kind: "type", key: "books", label: "Books" },
          { kind: "query", key: "q_1", label: "q_1" },
        ],
      },
    ],
  });
  const mutate = vi.fn().mockResolvedValue(undefined);
  render(<RemovedItems state={state} mutate={mutate} />);
  expect(await screen.findByText(/also brings back Books/)).toBeVisible();
  expect(screen.queryByText(/q_1/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Bring back Reading" }));
  await waitFor(() =>
    expect(
      mutate.mock.calls[0][0].map((op: { key: string }) => op.key),
    ).toEqual(["books", "q_1", "reading"]),
  );
});
