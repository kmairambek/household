import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
