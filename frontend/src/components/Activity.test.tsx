import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Activity } from "./Activity";
import { state } from "../test/fixtures";
import type { Receipt } from "../types";
it("uses server undo eligibility after a later template batch was undone", () => {
  const earlier = {
    id: "first",
    version: 1,
    can_undo: true,
    summary: "Earlier template batch",
    source: "template",
    operation_count: 2,
    created_at: "2026-09-06T00:00:00Z",
  } as Receipt;
  const blocked = { ...earlier, id: "other", version: 4, can_undo: false };
  const revert = vi.fn();
  render(
    <Activity
      state={{ ...state, household: { ...state.household, version: 4 } }}
      history={[earlier, blocked]}
      busy={false}
      revert={revert}
    />,
  );
  const buttons = screen.getAllByRole("button", { name: "Undo" });
  expect(buttons[0]).toBeEnabled();
  expect(buttons[1]).toBeDisabled();
  fireEvent.click(buttons[0]);
  expect(revert).toHaveBeenCalledWith(earlier);
});
