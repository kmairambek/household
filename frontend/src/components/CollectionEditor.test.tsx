import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { APIError } from "../api";
import { applyLocale } from "../i18n";
import { state, type } from "../test/fixtures";
import { CollectionEditor } from "./CollectionEditor";

type Put = {
  op: string;
  key: string;
  definition: Record<string, unknown> & {
    fields: { label: string; [key: string]: unknown }[];
  };
};
beforeEach(() => applyLocale("en"));
const setup = (props = {}) => {
  const mutate = vi.fn().mockResolvedValue(undefined);
  const onSaved = vi.fn();
  render(
    <CollectionEditor
      state={{ ...state, resources: [type] }}
      mutate={mutate}
      onClose={vi.fn()}
      onSaved={onSaved}
      {...props}
    />,
  );
  return { mutate, onSaved, sent: () => mutate.mock.calls[0][0] as Put[] };
};
const type_ = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("creates a private collection, its page and form in one change", async () => {
  const { mutate, onSaved, sent } = setup();
  type_("What do you want to keep?", "Vaccines");
  type_("What is one entry called?", "Vaccine");
  type_("Who can see and change it", "me");
  fireEvent.click(screen.getByRole("button", { name: "Add a field" }));
  fireEvent.change(screen.getAllByLabelText("Field")[1], {
    target: { value: "Arm" },
  });
  fireEvent.change(screen.getAllByLabelText("Kind of value")[1], {
    target: { value: "choice" },
  });
  type_("Choices, one per line", "Left\n\n Right ");
  fireEvent.click(screen.getByRole("button", { name: "pill" }));
  fireEvent.click(screen.getByRole("button", { name: "Create collection" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
  const [put, page] = sent();
  expect(mutate).toHaveBeenCalledOnce();
  expect(put.key).toMatch(/^vaccines_/);
  expect(put.definition).toMatchObject({
    policy: { read: "private", write: "private" },
    fields: [{ label: "Name", required: true }, { options: ["Left", "Right"] }],
  });
  expect(page).toMatchObject({
    op: "ui.put_page",
    key: put.key,
    definition: {
      icon: "pill",
      policy: { read: "private", write: "private" },
      components: [{ kind: "table" }, { kind: "form" }],
    },
  });
  expect(onSaved).toHaveBeenCalledWith(put.key, put.key);
});
it("edits labels, order and hiding while protecting saved values", async () => {
  const { sent, onSaved } = setup({ type });
  expect(screen.getAllByLabelText("Kind of value")[0]).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Remove field" })).toBeNull();
  fireEvent.change(screen.getAllByLabelText("Field")[1], {
    target: { value: "Stars" },
  });
  fireEvent.click(screen.getAllByLabelText("Stop asking for this")[1]);
  fireEvent.click(screen.getByRole("button", { name: "Move Stars up" }));
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith("books", null));
  const [put] = sent();
  expect(put.key).toBe("books");
  expect(put.definition.policy).toEqual(type.body.policy);
  expect(put.definition.fields.slice(0, 2)).toMatchObject([
    { key: "rating", label: "Stars", hidden: true, required: false },
    { key: "title", label: "Title", required: true },
  ]);
});
it("says why a change is refused and keeps what was typed", async () => {
  setup({
    type,
    mutate: vi.fn().mockRejectedValue(
      new APIError("x", 409, "option_in_use", {
        field: "Shelf",
        options: "Red",
      }),
    ),
  });
  type_("What do you want to keep?", "Novels");
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Saved entries use Red. Keep it among the choices for “Shelf”.",
  );
  expect(screen.getByLabelText("What do you want to keep?")).toHaveValue(
    "Novels",
  );
});
it("names what goes with a collection before removing it", async () => {
  const rule = {
    kind: "workflow",
    key: "due",
    body: { label: "Return books", type_key: "books" },
    owner_id: 1,
  };
  const { mutate } = setup({
    type,
    state: { ...state, resources: [type, rule] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Remove collection" }));
  expect(screen.getByText(/Return books/)).toBeVisible();
  expect(mutate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Remove collection" }));
  await waitFor(() => expect(mutate.mock.calls[0][0]).toHaveLength(2));
});
