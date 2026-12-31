import { renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockTelegram } from "../test/telegram";
import { useTelegramNavigation } from "./useTelegramNavigation";
afterEach(() => {
  delete window.Telegram;
});
it("wires native Back to the topmost UI and removes its exact handlers", () => {
  const app = mockTelegram();
  const back = vi.spyOn(window.history, "back").mockImplementation(() => {});
  const closeEditor = vi.fn(),
    closeAssistant = vi.fn();
  const props = {
    view: "home",
    assistant: false,
    editing: false,
    closeEditor,
    closeAssistant,
  };
  const hook = renderHook((p) => useTelegramNavigation(p), {
    initialProps: props,
  });
  expect(app.BackButton.hide).toHaveBeenCalled();
  const first = vi.mocked(app.BackButton.onClick).mock.calls.at(-1)![0];
  hook.rerender({ ...props, assistant: true });
  expect(app.BackButton.offClick).toHaveBeenCalledWith(first);
  vi.mocked(app.BackButton.onClick).mock.calls.at(-1)![0]();
  expect(closeAssistant).toHaveBeenCalledOnce();
  expect(back).not.toHaveBeenCalled();
  hook.rerender({
    ...props,
    view: "record:milk",
    editing: true,
    assistant: true,
  });
  vi.mocked(app.BackButton.onClick).mock.calls.at(-1)![0]();
  expect(closeEditor).toHaveBeenCalledOnce();
  expect(back).toHaveBeenCalledOnce();
  const last = vi.mocked(app.BackButton.onClick).mock.calls.at(-1)![0];
  hook.unmount();
  expect(app.BackButton.offClick).toHaveBeenCalledWith(last);
  expect(app.offEvent).toHaveBeenCalledWith(
    "viewportChanged",
    expect.any(Function),
  );
});
