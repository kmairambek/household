import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { api } from "../api";
import { state } from "../test/fixtures";
import { TemplateGallery } from "./TemplateGallery";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
const template = {
  key: "shopping",
  label: "Shopping list",
  description: "Everyday items",
  icon: "shopping-cart",
  tags: [],
  applied: false,
  type_keys: ["item"],
  page_keys: ["shopping"],
};
it("retries an uncertain template application with the original version and key", async () => {
  let attempts = 0;
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/templates") return { items: [template] };
    if (path === "/templates/apply" && attempts++ === 0)
      throw new TypeError("connection lost");
    return {
      applied_keys: ["shopping"],
      page_keys: ["shopping"],
      type_keys: ["item"],
      changes: [],
      version: 2,
    };
  });
  const changed = vi.fn().mockResolvedValue(undefined);
  render(<TemplateGallery state={state} onApplied={changed} />);
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "Shopping list" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Add selected spaces" }));
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Add selected spaces" }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  const requests = vi
    .mocked(api)
    .mock.calls.filter(([path]) => path === "/templates/apply");
  expect(requests[0][1]).toEqual(requests[1][1]);
});
it("disables templates already applied and keeps samples opt-in", async () => {
  vi.mocked(api).mockResolvedValue({ items: [{ ...template, applied: true }] });
  render(<TemplateGallery state={state} onApplied={vi.fn()} />);
  expect(
    await screen.findByRole("checkbox", { name: "Shopping list" }),
  ).toBeDisabled();
  expect(
    screen.getByRole("checkbox", { name: "Include example records" }),
  ).not.toBeChecked();
});
