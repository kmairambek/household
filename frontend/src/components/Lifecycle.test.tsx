import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { api } from "../api";
import { state } from "../test/fixtures";
import { HouseholdLifecycle } from "./Lifecycle";
import { SensitiveProof } from "./SensitiveProof";
import type { Account } from "../types";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
const account: Account = {
  user: { id: 1, username: "test", name: "Test", has_password: true },
  active_household_id: state.household.id,
  households: [],
};
it("requires both the exact household name and password before deletion", async () => {
  vi.mocked(api).mockResolvedValue({ ok: true });
  const change = vi.fn(async (action: () => Promise<unknown>) => {
    await action();
  });
  render(
    <HouseholdLifecycle state={state} account={account} onChange={change} />,
  );
  fireEvent.click(screen.getByText("Delete this household"));
  const remove = screen.getByRole("button", {
    name: "Delete household",
  });
  expect(remove).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Current password"), {
    target: { value: "fixture-password" },
  });
  fireEvent.change(screen.getByLabelText("Type “Test home” to confirm"), {
    target: { value: "wrong" },
  });
  expect(remove).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Type “Test home” to confirm"), {
    target: { value: "Test home" },
  });
  fireEvent.click(remove);
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith("/household/delete", {
      name: "Test home",
      current_password: "fixture-password",
    }),
  );
});
it("does not grant passwordless proof until the bot confirmation is observed", async () => {
  vi.useFakeTimers();
  try {
    const proof = vi.fn();
    vi.mocked(api)
      .mockResolvedValueOnce({
        token: "confirmation-token",
        expires_at: new Date(Date.now() + 60_000).toISOString(),
        confirmed: false,
      })
      .mockResolvedValueOnce({
        confirmed: true,
        expires_at: new Date(Date.now() + 60_000).toISOString(),
      });
    render(
      <SensitiveProof
        account={{
          ...account,
          user: { ...account.user, has_password: false },
          telegram: {
            linked: true,
            username: "test",
            notifications_enabled: true,
            dm_ready: true,
            bot_username: "testbot",
          },
        }}
        purpose="account_delete"
        onProof={proof}
      />,
    );
    await act(async () =>
      fireEvent.click(
        screen.getByRole("button", { name: "Request Telegram confirmation" }),
      ),
    );
    expect(proof.mock.calls.every(([value]) => value === null)).toBe(true);
    await act(async () => vi.advanceTimersByTime(1500));
    expect(proof).toHaveBeenLastCalledWith({
      confirmation_token: "confirmation-token",
      current_password: "",
    });
  } finally {
    vi.useRealTimers();
  }
});
