import { t } from "./i18n";
import i18n from "./i18n";
import { offlineRecord } from "./offline";
import { isTelegram, isTelegramEntry } from "./telegram";
import { renewTelegramSession, telegramBearer } from "./telegramAuth";
export class APIError extends Error {
  constructor(
    message: string,
    public status: number,
    public code = "request_failed",
    public params: Record<string, unknown> = {},
  ) {
    super(message);
  }
}
let activeHousehold: string | null = null;
let scopeRevision = 0;
export const setActiveHousehold = (id: string | null) => {
  if (activeHousehold !== id) scopeRevision++;
  activeHousehold = id;
};
export function requestHeaders(
  data?: unknown,
  extra: Record<string, string> = {},
) {
  const token =
    document.cookie
      .split("; ")
      .find((c) => c.startsWith("csrftoken="))
      ?.slice(10) ?? "";
  return {
    "Content-Type":
      data instanceof Blob
        ? data.type || "application/octet-stream"
        : "application/json",
    ...(isTelegram() || isTelegramEntry() ? {} : { "X-CSRFToken": token }),
    ...(telegramBearer()
      ? { Authorization: `Bearer ${telegramBearer()}` }
      : {}),
    "X-Household-Locale": i18n.language || "en",
    ...(activeHousehold ? { "X-Household-ID": activeHousehold } : {}),
    ...extra,
  };
}
export const requestCredentials = (): RequestCredentials =>
  isTelegram() || isTelegramEntry() ? "omit" : "same-origin";
export async function apiFetch(path: string, init: RequestInit = {}) {
  const make = () =>
    fetch(`/api${path}`, {
      ...init,
      credentials: requestCredentials(),
      headers: {
        ...requestHeaders(),
        ...init.headers,
        ...(telegramBearer()
          ? { Authorization: `Bearer ${telegramBearer()}` }
          : {}),
      },
    });
  const response = await make();
  if (
    response.status === 401 &&
    telegramBearer() &&
    !path.startsWith("/telegram/") &&
    path !== "/auth/logout"
  ) {
    try {
      if (await renewTelegramSession()) return await make();
    } catch {
      /* The original unauthorized response remains authoritative. */
    }
  }
  return response;
}
export async function api<T>(
  path: string,
  data?: unknown,
  signal?: AbortSignal,
  headers: Record<string, string> = {},
): Promise<T> {
  if (navigator.onLine === false) {
    if (
      data === undefined &&
      path.startsWith("/records/") &&
      !path.endsWith("/attachments")
    ) {
      const record = offlineRecord(decodeURIComponent(path.slice(9)));
      if (record) return { record } as T;
    }
    throw new APIError(
      t("api.this_action_needs_a_connection_your_offline_copy_is_read_o"),
      0,
      "offline_read_only",
    );
  }
  const requestScope = scopeRevision;
  const response = await apiFetch(path, {
    method: data === undefined ? "GET" : "POST",
    headers: requestHeaders(data, headers),
    body:
      data === undefined
        ? undefined
        : data instanceof Blob
          ? data
          : JSON.stringify(data),
    signal,
  });
  if (requestScope !== scopeRevision)
    throw new APIError("Household access changed.", 409, "household_changed");
  const result = await response.json().catch(() => null);
  if (!response.ok)
    throw new APIError(
      result?.error?.message ??
        result?.detail ??
        t("api.request_failed_value", { value1: response.status }),
      response.status,
      // The limiter in front of the app answers without a code of its own.
      result?.error?.code ??
        (response.status === 429 ? "rate_limited" : "request_failed"),
      result?.error?.params ?? {},
    );
  return result as T;
}
export async function downloadAttachment(key: string, filename: string) {
  const requestScope = scopeRevision;
  const response = await apiFetch(
    `/attachments/${encodeURIComponent(key)}/download`,
  );
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new APIError(
      result?.error?.message ?? t("api.download_failed"),
      response.status,
      result?.error?.code,
    );
  }
  const blob = await response.blob();
  if (requestScope !== scopeRevision)
    throw new APIError("Household access changed.", 409, "household_changed");
  downloadBlob(blob, filename);
}
export async function downloadAccountExport() {
  const requestScope = scopeRevision;
  const response = await apiFetch("/account/export");
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new APIError(
      result?.error?.message || t("api.download_failed"),
      response.status,
      result?.error?.code,
    );
  }
  const blob = await response.blob();
  if (requestScope !== scopeRevision)
    throw new APIError("Household access changed.", 409, "household_changed");
  downloadBlob(blob, "household-account-export.zip");
}
export function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export { newKey } from "./keys";
