import { vi } from "vitest";
import type { TelegramWebApp } from "../telegram";
export function mockTelegram() {
  const action = () => ({
    show: vi.fn(),
    hide: vi.fn(),
    onClick: vi.fn(),
    offClick: vi.fn(),
    setText: vi.fn(),
    enable: vi.fn(),
    disable: vi.fn(),
    showProgress: vi.fn(),
    hideProgress: vi.fn(),
  });
  const app: TelegramWebApp = {
    initData: "signed-fixture",
    colorScheme: "light",
    themeParams: {},
    viewportStableHeight: 844,
    BackButton: action(),
    MainButton: action(),
    HapticFeedback: { notificationOccurred: vi.fn() },
    ready: vi.fn(),
    expand: vi.fn(),
    openLink: vi.fn(),
    setHeaderColor: vi.fn(),
    setBackgroundColor: vi.fn(),
    onEvent: vi.fn(),
    offEvent: vi.fn(),
  };
  window.Telegram = { WebApp: app };
  return app;
}
