import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Login } from "./Login";
import { api } from "../api";
import { applyLocale, defaultConfig } from "../i18n";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
beforeEach(() => {
  applyLocale("en");
  vi.mocked(api).mockResolvedValue({});
});
afterEach(() => applyLocale("en"));
it("persists an explicitly selected login language after authentication", async () => {
  const login = vi.fn();
  const { container } = render(
    <Login
      config={defaultConfig}
      registration
      invite=""
      onLogin={login}
      onDismissInvite={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("Username"), {
    target: { value: "test" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "secure-password" },
  });
  fireEvent.change(screen.getByLabelText("Language"), {
    target: { value: "ru" },
  });
  fireEvent.submit(container.querySelector("form")!);
  await waitFor(() => expect(login).toHaveBeenCalled());
  expect(vi.mocked(api).mock.calls.map((call) => call[0])).toEqual([
    "/auth/login",
    "/account/preferences",
  ]);
  expect(api).toHaveBeenCalledWith("/account/preferences", { locale: "ru" });
});
it("does not overwrite an existing preference with the automatic browser language", async () => {
  const login = vi.fn();
  const { container } = render(
    <Login
      config={defaultConfig}
      registration
      invite=""
      onLogin={login}
      onDismissInvite={vi.fn()}
    />,
  );
  fireEvent.submit(container.querySelector("form")!);
  await waitFor(() => expect(login).toHaveBeenCalled());
  expect(vi.mocked(api).mock.calls.map((call) => call[0])).toEqual([
    "/auth/login",
  ]);
});
