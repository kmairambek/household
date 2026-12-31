import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { applyLocale } from "../i18n";
import { state } from "../test/fixtures";
import type { Notice } from "../types";
import { Reminders } from "./Reminders";
vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()),
  api: vi.fn(),
}));
beforeEach(() => {
  applyLocale("en");
  vi.mocked(api).mockReset();
});
const notice = (id: number, values: Partial<Notice>): Notice => ({
  id,
  title: "Fern",
  label: "Water",
  due: "2026-01-04",
  read: false,
  created_at: "2026-01-04T00:00:00Z",
  type_key: "books",
  record_key: "r_fern",
  action: null,
  ...values,
});
const show = (notices: Notice[]) => {
  const calls = {
    refresh: vi.fn().mockResolvedValue(undefined),
    setError: vi.fn(),
    navigate: vi.fn(),
    mutate: vi.fn(),
    notify: vi.fn(),
    onAdd: vi.fn(),
  };
  render(<Reminders notices={notices} state={state} {...calls} />);
  return calls;
};

it("marks a repeating reminder as done and says when the next one comes", async () => {
  vi.mocked(api).mockResolvedValue({ next: "2026-01-07" });
  const calls = show([notice(7, { action: "done" })]);
  expect(screen.getByText(/^Water · Jan 4, 2026/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Done: Fern" }));
  await waitFor(() => expect(calls.refresh).toHaveBeenCalledOnce());
  expect(api).toHaveBeenCalledWith("/notifications/7/done", {});
  expect(calls.notify).toHaveBeenCalledWith(
    "Done. Next reminder: Jan 7, 2026.",
  );
});

it("shows what is there now when someone else was faster", async () => {
  vi.mocked(api).mockRejectedValue(new Error("already done"));
  const calls = show([notice(7, { action: "done" })]);
  fireEvent.click(screen.getByRole("button", { name: "Done: Fern" }));
  await waitFor(() => expect(calls.setError).toHaveBeenCalledOnce());
  expect(calls.refresh).toHaveBeenCalledOnce();
  expect(calls.notify).not.toHaveBeenCalled();
});

it("opens the form for a diary, and offers nothing to someone who may only read", () => {
  const calls = show([
    notice(1, { action: "add", title: "Weigh in", label: "Weigh in" }),
    notice(2, {}),
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Add: Weigh in" }));
  expect(calls.onAdd).toHaveBeenCalledWith("books");
  expect(screen.queryByRole("button", { name: "Done: Fern" })).toBeNull();
  expect(screen.getAllByRole("button", { name: "Mark read" })).toHaveLength(2);
});
