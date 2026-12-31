import { isTelegram, telegram } from "./telegram";
import { t } from "./i18n";
export type TelegramSession = {
  linked: boolean;
  token?: string;
  expires_at?: string;
  start_param?: string;
  ticket?: string;
  telegram?: { first_name: string; username: string };
};
const storageKey = "household.telegram.session.v1";
let bearer = "";
let generation = 0;
let exchanging: Promise<TelegramSession> | null = null;
export const telegramBearer = () => (isTelegram() ? bearer : "");
export function clearTelegramSession() {
  generation++;
  bearer = "";
  exchanging = null;
  try {
    sessionStorage.removeItem(storageKey);
  } catch {
    /* Memory remains usable. */
  }
}
async function launchFingerprint() {
  const bytes = new TextEncoder().encode(telegram()?.initData || "");
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hash))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}
export async function saveTelegramSession(result: TelegramSession) {
  if (!result.linked || !result.token?.startsWith("hh_tg_")) return;
  const epoch = generation;
  const launch = await launchFingerprint().catch(() => null);
  if (epoch !== generation) throw new DOMException("Cancelled", "AbortError");
  bearer = result.token;
  try {
    if (launch)
      sessionStorage.setItem(storageKey, JSON.stringify({ ...result, launch }));
  } catch {
    /* Storage may be unavailable inside embedded clients. */
  }
}
export async function exchangeTelegramSession(
  force = false,
): Promise<TelegramSession> {
  if (!isTelegram()) throw new Error(t("telegram.launch_help"));
  if (exchanging) return exchanging;
  const epoch = generation;
  const work = (async () => {
    if (!force) {
      try {
        const cached = JSON.parse(sessionStorage.getItem(storageKey) || "null");
        if (
          cached?.launch === (await launchFingerprint()) &&
          Date.parse(cached.expires_at) > Date.now() + 30_000 &&
          cached.token?.startsWith("hh_tg_")
        ) {
          if (epoch !== generation)
            throw new DOMException("Cancelled", "AbortError");
          bearer = cached.token;
          return cached as TelegramSession;
        }
      } catch {
        /* Validate the launch with the server when storage is unavailable. */
      }
    }
    if (epoch !== generation) throw new DOMException("Cancelled", "AbortError");
    const response = await fetch("/api/telegram/session", {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ init_data: telegram()!.initData }),
    });
    const result = await response.json();
    if (epoch !== generation) throw new DOMException("Cancelled", "AbortError");
    if (!response.ok)
      throw new Error(
        t(`errors.${result?.error?.code || "telegram_init_data"}`, {
          defaultValue: t("errors.telegram_init_data"),
        }),
      );
    await saveTelegramSession(result);
    if (!result.linked) {
      bearer = "";
      try {
        sessionStorage.removeItem(storageKey);
      } catch {
        /* No secret remains in memory. */
      }
    }
    return result as TelegramSession;
  })();
  exchanging = work;
  try {
    return await work;
  } finally {
    if (exchanging === work) exchanging = null;
  }
}

export async function renewTelegramSession() {
  let result: TelegramSession;
  try {
    result = await exchangeTelegramSession(true);
  } catch (error) {
    clearTelegramSession();
    throw error;
  }
  if (!result.linked)
    window.dispatchEvent(
      new CustomEvent("household:telegram-link", { detail: result }),
    );
  return result.linked;
}
