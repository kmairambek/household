import { api, APIError, newKey } from "./api";
import { t } from "./i18n";
import i18n from "./i18n";
import { telegram } from "./telegram";
import { telegramBearer } from "./telegramAuth";
import type { FieldDef, FileItem, FileKind, RecordItem } from "./types";

export const fileKinds: FileKind[] = ["image", "video", "audio", "pdf", "text"];
const chooser: Record<FileKind, string> = {
  image: "image/*,.heic,.heif",
  video: "video/*",
  audio: "audio/*",
  pdf: "application/pdf,.pdf",
  text: "text/plain,text/csv,.txt,.csv",
};
/** What the file dialog of the device offers. The server decides by what a file holds. */
export const acceptOf = (kinds: FileKind[] = []) =>
  (kinds.length ? kinds : fileKinds).map((kind) => chooser[kind]).join(",");

export const isPicture = (file: FileItem) =>
  !file.missing && (file.kind === "image" || file.kind === "video");
/** Whether pictures can be in this field, so a gallery or a card can show it. */
export const holdsPictures = (field: FieldDef) =>
  field.kind === "file" &&
  !field.hidden &&
  (!field.accept?.length ||
    field.accept.includes("image") ||
    field.accept.includes("video"));
export const filesOf = (record: RecordItem | undefined, key: string) =>
  record?.files?.[key] ?? [];

// A new ticket comes with every answer. Keeping the first lets the browser reuse the picture.
const tickets = new Map<string, { ticket: string; until: number }>();
function ticketOf(file: FileItem) {
  if (!file.ticket) return "";
  const id = `${telegramBearer()}:${file.key}`;
  let held = tickets.get(id);
  if (!held || held.until < Date.now()) {
    held = { ticket: file.ticket, until: Date.now() + 6 * 3600_000 };
    tickets.set(id, held);
  }
  return `?ticket=${encodeURIComponent(held.ticket)}`;
}
export const fileAddress = (
  file: FileItem,
  variant: "thumb" | "view" | "download",
) => `/api/files/${encodeURIComponent(file.key)}/${variant}${ticketOf(file)}`;

/** Telegram opens no new tabs and saves no files itself, so the phone's own browser does. */
export function openOutside(event: React.MouseEvent, address: string) {
  const app = telegram();
  if (!app?.initData) return;
  event.preventDefault();
  app.openLink(new URL(address, window.location.origin).href);
}

export function fileSize(bytes: number) {
  const units = ["byte", "kilobyte", "megabyte", "gigabyte"];
  let step = 0;
  while (bytes >= 1024 && step < units.length - 1) {
    bytes /= 1024;
    step++;
  }
  return new Intl.NumberFormat(i18n.language, {
    style: "unit",
    unit: units[step],
    unitDisplay: "short",
    maximumFractionDigits: bytes < 10 && step ? 1 : 0,
  }).format(bytes);
}

export type Uploaded = { id: string; file: FileItem };
type Begun = Uploaded | { id: string; received: number; part_bytes: number };

const pause = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const stop = () => reject(new DOMException("Stopped", "AbortError"));
    if (signal.aborted) return stop();
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", stop);
      resolve();
    }, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        stop();
      },
      { once: true },
    );
  });

/** Phones lose their connection in lifts and tunnels. Waiting a little is usually enough. */
export async function patiently<T>(
  request: () => Promise<T>,
  signal: AbortSignal,
  waits = [1000, 3000, 8000, 15000],
): Promise<T> {
  for (let attempt = 0, checks = 0; ;) {
    try {
      return await request();
    } catch (error) {
      if (signal.aborted) throw error;
      const code = error instanceof APIError ? error.code : "";
      // An earlier request for this file is still being checked by the server.
      if (code === "upload_busy" && checks++ < 120) {
        await pause(waits[1] ?? 0, signal);
        continue;
      }
      const passing =
        !(error instanceof APIError) ||
        code === "offline_read_only" ||
        code === "rate_limited" ||
        [502, 504].includes(error.status);
      if (!passing || attempt >= waits.length) throw error;
      await pause(waits[attempt++], signal);
    }
  }
}

/** Sends one file in parts. The same `id` continues where an interrupted upload stopped. */
export async function uploadFile(
  file: File,
  {
    id,
    recordKey,
    signal,
    onProgress,
    waits,
  }: {
    id: string;
    recordKey?: string;
    signal: AbortSignal;
    onProgress: (sent: number, upload: string) => void;
    waits?: number[];
  },
): Promise<Uploaded> {
  const ask = <T>(path: string, data: unknown, headers = {}) =>
    patiently(() => api<T>(path, data, signal, headers), signal, waits);
  const begun = await ask<Begun>("/files/uploads", {
    filename: file.name,
    size: file.size,
    record_key: recordKey ?? null,
    idempotency_key: id,
  });
  if ("file" in begun) return begun;
  const path = `/files/uploads/${begun.id}`;
  let sent = begun.received;
  let corrected = 0;
  onProgress(sent, begun.id);
  while (sent < file.size) {
    try {
      const part = file.slice(sent, sent + begun.part_bytes);
      const answer = await ask<{ received: number }>(`${path}/parts`, part, {
        "X-Upload-Offset": String(sent),
      });
      sent = answer.received;
    } catch (error) {
      // The part arrived and only the answer was lost. The server says where to go on.
      const received =
        error instanceof APIError && error.code === "upload_offset"
          ? error.params.received
          : undefined;
      if (typeof received !== "number" || corrected++ > 20) throw error;
      sent = received;
    }
    onProgress(sent, begun.id);
  }
  return ask<Uploaded>(`${path}/finish`, {});
}

export const newUpload = () => "u_" + newKey().replaceAll("-", "");
export const kindName = (kind: FileKind) => t(`file.kind_${kind}`);
