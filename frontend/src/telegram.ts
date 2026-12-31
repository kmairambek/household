export type TelegramTheme = Partial<
  Record<
    | "bg_color"
    | "secondary_bg_color"
    | "text_color"
    | "hint_color"
    | "button_color"
    | "button_text_color"
    | "section_bg_color",
    string
  >
>;
type Insets = { top: number; right: number; bottom: number; left: number };
type TelegramButton = {
  show: () => void;
  hide: () => void;
  onClick: (callback: () => void) => void;
  offClick: (callback: () => void) => void;
  setText?: (text: string) => void;
  enable?: () => void;
  disable?: () => void;
  showProgress?: () => void;
  hideProgress?: () => void;
};
export type TelegramWebApp = {
  initData: string;
  colorScheme: "light" | "dark";
  themeParams: TelegramTheme;
  viewportStableHeight: number;
  safeAreaInset?: Insets;
  contentSafeAreaInset?: Insets;
  BackButton: TelegramButton;
  MainButton: TelegramButton;
  HapticFeedback?: {
    notificationOccurred: (type: "success" | "error" | "warning") => void;
  };
  ready: () => void;
  expand: () => void;
  openLink: (url: string) => void;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  onEvent: (event: string, callback: () => void) => void;
  offEvent: (event: string, callback: () => void) => void;
};
declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
  }
}

export const telegram = () => window.Telegram?.WebApp;
export const isTelegram = () => Boolean(telegram()?.initData);
export const isTelegramEntry = () =>
  /^\/tg(?:\/|$)/.test(window.location.pathname);
export function telegramInsets() {
  const app = telegram();
  const viewport = app?.viewportStableHeight;
  const style = document.documentElement.style;
  if (viewport && viewport > 0)
    style.setProperty("--tg-height", `${viewport}px`);
  for (const side of ["top", "right", "bottom", "left"] as const) {
    const value =
      Math.max(0, app?.safeAreaInset?.[side] || 0) +
      Math.max(0, app?.contentSafeAreaInset?.[side] || 0);
    style.setProperty(`--tg-safe-${side}`, `${value}px`);
  }
}

export type TelegramStart = {
  householdId?: string;
  view?: string;
  invite?: string;
};
export function parseTelegramStart(value: string): TelegramStart {
  if (!/^[A-Za-z0-9_-]{1,512}$/.test(value)) return {};
  if (value === "tpl") return { view: "templates" };
  if (value.startsWith("inv_")) return { invite: value.slice(4) };
  // Link tokens are consumed only by /start in the bot; opening a Mini App
  // must never consume a web account's linking authorization implicitly.
  if (value.startsWith("link_")) return {};
  const match =
    /^(h|rec|rem)_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:_([a-z][a-z0-9_]{0,63}))?$/.exec(
      value,
    );
  if (!match || (match[1] === "rec" ? !match[3] : Boolean(match[3]))) return {};
  return {
    householdId: match[2],
    view:
      match[1] === "rec"
        ? `record:${match[3]}`
        : match[1] === "rem"
          ? "reminders"
          : "home",
  };
}

export function telegramLink(bot: string, app: string, start: string) {
  if (
    !/^[A-Za-z0-9_]{5,32}$/.test(bot) ||
    !/^[A-Za-z0-9_]{1,64}$/.test(app) ||
    !/^[A-Za-z0-9_-]{1,512}$/.test(start)
  )
    return "";
  return `https://t.me/${bot}/${app}?startapp=${start}`;
}
