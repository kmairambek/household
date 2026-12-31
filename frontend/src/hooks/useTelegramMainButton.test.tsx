import { afterEach, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";
import { useTelegramMainButton } from "./useTelegramMainButton";
import { mockTelegram } from "../test/telegram";
afterEach(() => {
  delete window.Telegram;
});
function Action({
  priority,
  enabled = true,
  onClick,
}: {
  priority: number;
  enabled?: boolean;
  onClick: () => void;
}) {
  useTelegramMainButton({
    visible: true,
    text: String(priority),
    priority,
    enabled,
    busy: false,
    onClick,
  });
  return null;
}
it("gives the editor priority over Send and cleans up native callbacks", () => {
  const sdk = mockTelegram();
  const send = vi.fn(),
    save = vi.fn();
  const assistant = render(<Action priority={10} onClick={send} />);
  const editor = render(<Action priority={100} onClick={save} />);
  vi.mocked(sdk.MainButton.onClick).mock.calls.at(-1)![0]();
  expect(save).toHaveBeenCalledOnce();
  expect(send).not.toHaveBeenCalled();
  editor.unmount();
  vi.mocked(sdk.MainButton.onClick).mock.calls.at(-1)![0]();
  expect(send).toHaveBeenCalledOnce();
  assistant.unmount();
  expect(sdk.MainButton.hide).toHaveBeenCalled();
  expect(sdk.MainButton.offClick).toHaveBeenCalled();
});
