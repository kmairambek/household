import { applyLocale } from "../i18n";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { RecordForm } from "./Data";
import { state, type } from "../test/fixtures";
it("coerces numbers and booleans but preserves decimal money and date strings", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  render(<RecordForm type={type} state={state} onSave={save} />);
  fireEvent.change(screen.getByLabelText(/^Title/), {
    target: { value: "The Hobbit" },
  });
  fireEvent.change(screen.getByLabelText("Rating"), {
    target: { value: "4.5" },
  });
  fireEvent.change(screen.getByLabelText("Price"), {
    target: { value: "12.30" },
  });
  fireEvent.click(screen.getByLabelText("Finished"));
  fireEvent.change(screen.getByLabelText("Due"), {
    target: { value: "2026-09-07" },
  });
  fireEvent.submit(
    screen.getByRole("button", { name: "Add book" }).closest("form")!,
  );
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect(save.mock.calls[0][0][0].data).toEqual({
    title: "The Hobbit",
    rating: 4.5,
    price: "12.30",
    finished: true,
    due: "2026-09-07",
  });
});
it("retains create key and values after an uncertain failed write", async () => {
  const save = vi
    .fn()
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockResolvedValue(undefined);
  render(<RecordForm type={type} state={state} onSave={save} />);
  fireEvent.change(screen.getByLabelText(/^Title/), {
    target: { value: "Test" },
  });
  const form = screen
    .getByRole("button", { name: "Add book" })
    .closest("form")!;
  fireEvent.submit(form);
  await screen.findByRole("alert");
  fireEvent.submit(form);
  await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
  expect(save.mock.calls[0][0][0].key).toBe(save.mock.calls[1][0][0].key);
  expect(save.mock.calls[1][0][0].data.rating).toBeNull();
});
it("prevents viewer editing and hides private fields owned by another member", () => {
  render(
    <RecordForm
      type={{
        ...type,
        body: {
          ...type.body,
          fields: [{ ...type.body.fields[0], read: "private" }],
        },
      }}
      record={{
        key: "r",
        kind: "record",
        owner_id: 2,
        body: {
          type_key: type.key,
          data: { title: "private" },
          visibility: "household",
        },
      }}
      state={{ ...state, member: { ...state.member, role: "viewer" } }}
      onSave={vi.fn()}
    />,
  );
  expect(screen.queryByLabelText(/^Title/)).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});

it("accepts a Russian decimal separator while storing an exact decimal string", async () => {
  applyLocale("ru");
  const save = vi.fn().mockResolvedValue(undefined);
  const { container } = render(
    <RecordForm type={type} state={state} onSave={save} />,
  );
  fireEvent.change(screen.getByLabelText(/^Title/), {
    target: { value: "Книга" },
  });
  fireEvent.change(screen.getByLabelText("Price"), {
    target: { value: "12,30" },
  });
  fireEvent.submit(container.querySelector("form")!);
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect(save.mock.calls[0][0][0].data.price).toBe("12.30");
  applyLocale("en");
});

it("saves against the version the form opened with, even when a newer entry arrives behind it", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  const record = (title: string, version: number) => ({
    key: "r",
    kind: "record",
    owner_id: 1,
    version,
    body: {
      type_key: type.key,
      data: { title },
      visibility: "household" as const,
    },
  });
  const props = { type, state, onSave: save };
  const { container, rerender } = render(
    <RecordForm {...props} record={record("Mine", 3)} />,
  );
  rerender(<RecordForm {...props} record={record("Theirs", 8)} />);
  expect(screen.getByLabelText(/^Title/)).toHaveValue("Mine");
  fireEvent.submit(container.querySelector("form")!);
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect(save.mock.calls[0][2]).toBe(3);
});
