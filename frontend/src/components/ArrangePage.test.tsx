import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ArrangePage } from "./ArrangePage";
import { APIError } from "../api";
import { applyLocale } from "../i18n";
import { state, type } from "../test/fixtures";
import type { PageDef, Resource, State } from "../types";

beforeEach(() => applyLocale("en"));
const block = (key: string, values = {}) => ({
  key,
  kind: "table",
  title: key,
  type_key: "books",
  query_key: null,
  fields: [],
  text: "",
  span: "full",
  ...values,
});
const page = {
  kind: "page",
  key: "reading",
  owner_id: 1,
  version: 4,
  body: {
    title: "Reading",
    components: [
      block("Shelf"),
      block("Tips", { kind: "text", type_key: null, text: "Hi" }),
      block("Add one", { kind: "form" }),
    ],
  },
} as unknown as Resource<PageDef>;
const setup = (values: Partial<State> = {}, mutate = vi.fn()) => {
  const onClose = vi.fn();
  const home: State = { ...state, resources: [type, page], ...values };
  const props = { page, mutate: mutate.mockResolvedValue(undefined), onClose };
  const { rerender } = render(<ArrangePage {...props} state={home} />);
  return {
    mutate,
    onClose,
    poll: (version: number) =>
      rerender(
        <ArrangePage
          {...props}
          state={{ ...home, household: { ...home.household, version } }}
        />,
      ),
  };
};
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

it("saves hidden, moved and filtered blocks as one personal change", async () => {
  const { mutate, onClose, poll } = setup();
  click("Hide Tips");
  click("Move Tips up");
  fireEvent.click(screen.getByText("Filter Shelf"));
  click("Add filter");
  poll(9);
  click("Save my view");
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  const [operations, summary, seen] = mutate.mock.calls[0];
  expect(operations).toEqual([
    {
      op: "ui.arrange_page",
      key: "reading",
      components: [
        { key: "Tips", hidden: true, where: [] },
        {
          key: "Shelf",
          hidden: false,
          where: [{ field: "title", op: "is_empty", value: false }],
        },
        { key: "Add one", hidden: false, where: [] },
      ],
    },
  ]);
  expect(summary).toBe("Your view of Reading is saved.");
  expect(seen).toBe(1);
});
it("lets someone who may only look arrange, without blocks they never see", () => {
  setup({ member: { ...state.member, role: "viewer" } });
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  expect(screen.queryByText("Add one")).toBeNull();
  expect(screen.getByRole("button", { name: "Move Tips down" })).toBeDisabled();
  expect(screen.queryByText("Filter Tips")).toBeNull();
});
it("goes back to the shared page", async () => {
  const mine = {
    kind: "view",
    key: "v1",
    owner_id: 1,
    body: {
      page_key: "reading",
      components: [{ key: "Tips", hidden: true, where: [] }],
    },
  };
  const { mutate, onClose } = setup({ resources: [type, page, mine] });
  expect(screen.getByRole("button", { name: "Show Tips" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  click("Go back to the shared page");
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(mutate.mock.calls[0][0][0].components).toEqual([]);
});
it("keeps the work and says what happened when saving fails", async () => {
  const mutate = vi.fn();
  const { onClose } = setup({}, mutate);
  mutate.mockRejectedValue(
    new APIError("The page changed", 409, "unknown_block"),
  );
  click("Hide Shelf");
  click("Save my view");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Open it again and arrange it once more",
  );
  expect(onClose).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Show Shelf" })).toBeEnabled();
});
