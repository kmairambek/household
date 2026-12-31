import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { api } from "../api";
import { TelegramLink } from "./TelegramLink";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
vi.mock("../telegramAuth", () => ({ saveTelegramSession: vi.fn() }));
it("binds a signed ticket to invite join and does not ask an invited member for a password", async () => {
  vi.mocked(api).mockResolvedValue({ linked: true, token: "hh_tg_fixture" });
  const linked = vi.fn();
  render(
    <TelegramLink
      session={{
        linked: false,
        ticket: "signed-ticket",
        telegram: { first_name: "Member", username: "member" },
      }}
      registration={false}
      invite="invite-code"
      onLinked={linked}
    />,
  );
  expect(screen.queryByLabelText("Password", { exact: true })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Join household" }));
  await waitFor(() => expect(linked).toHaveBeenCalledOnce());
  expect(api).toHaveBeenCalledWith("/telegram/join", {
    ticket: "signed-ticket",
    invite_token: "invite-code",
    name: "Member",
  });
});
it("requires a password for a new owner and shows a safe launch help outside Telegram", () => {
  const view = render(
    <TelegramLink
      session={{ linked: false, ticket: "ticket" }}
      registration
      invite=""
      onLinked={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "New household" }));
  expect(screen.getByLabelText("Password", { exact: true })).toHaveAttribute(
    "minlength",
    "12",
  );
  view.rerender(
    <TelegramLink session={null} registration invite="" onLinked={vi.fn()} />,
  );
  expect(
    screen.getByRole("heading", { name: "Open Household from Telegram" }),
  ).toBeVisible();
  expect(screen.queryByLabelText("Password", { exact: true })).toBeNull();
});
