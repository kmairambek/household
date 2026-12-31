import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import { t } from "../i18n";
import { api } from "../api";
import { fileSize } from "../files";
import { errorText, formatDate } from "../utils";
import type { State } from "../types";

type Service = { state: string; last_success_at: string | null };
export type Overview = {
  version: string;
  protocol: string;
  households: number;
  people: number;
  assistant: {
    provider: string;
    offered: string[];
    small: string;
    missing: string[];
    state: string;
    cloud: boolean;
  };
  speech: { state: string; model: string };
  storage: {
    database_bytes: number;
    file_bytes: number;
    free_bytes: number | null;
    quota_bytes: number;
    antivirus: string;
  };
  worker: Service;
  backup: Service & {
    bytes: number | null;
    files: number | null;
    kept: number | null;
    offsite: boolean | null;
  };
  telegram: {
    state: string;
    mode: string;
    bot?: string;
    linked?: number;
    last_message_at?: string | null;
    failed_today?: number;
  };
};

/** States somebody chose, or that settle by themselves. */
const fine = new Set(["ok", "off", "quiet", "unchecked"]);

function Part({
  title,
  state,
  help,
  command,
  children,
}: {
  title: string;
  state: string;
  /** What to do, shown only when something needs doing. */
  help?: string;
  command?: string;
  children?: ReactNode;
}) {
  return (
    <section className="panel settings-panel installation-part">
      <div className="block-title">
        <h2>{title}</h2>
        <span
          className={`service-state ${fine.has(state) ? state : "problem"}`}
        >
          {t(`installation.state_${state}`)}
        </span>
      </div>
      {children}
      {help && (
        <p className="installation-help">
          {help} {command && <code>{command}</code>}
        </p>
      )}
    </section>
  );
}

/** How the server is doing, for the person who runs it. It shows sizes and states, never entries or names. */
export function Installation({ state }: { state: State }) {
  const [shown, setShown] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [round, setRound] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    void api<Overview>("/installation", undefined, controller.signal)
      .then(setShown)
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [round]);
  const when = (value: string | null | undefined) =>
    value ? formatDate(value, state.household, true) : t("installation.never");
  if (!shown)
    return error ? (
      <p className="error" role="alert">
        {error}
      </p>
    ) : (
      <p>{t("installation.checking")}</p>
    );
  const { assistant, backup, speech, storage, telegram, worker } = shown;
  const low = storage.free_bytes !== null && storage.free_bytes < 2 * 1024 ** 3;
  return (
    <>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <section className="panel settings-panel installation-part">
        <div className="block-title">
          <h2>{t("installation.version", { version: shown.version })}</h2>
          <button
            className="button secondary"
            onClick={() => setRound((now) => now + 1)}
          >
            <RefreshCw size={16} />
            {t("installation.refresh")}
          </button>
        </div>
        <p>
          {t("installation.counts", {
            households: shown.households,
            people: shown.people,
          })}
        </p>
      </section>
      <Part
        title={t("installation.backups")}
        state={backup.state}
        help={
          backup.state === "never"
            ? t("installation.backup_start")
            : backup.state === "ok"
              ? undefined
              : t("installation.look_at_log")
        }
        command={
          backup.state === "never"
            ? "docker compose --profile production up -d backup"
            : "docker compose logs backup"
        }
      >
        <p>{t("installation.last", { when: when(backup.last_success_at) })}</p>
        {backup.bytes !== null && (
          <p>
            {t("installation.backup_size", {
              size: fileSize(backup.bytes),
              files: backup.files ?? 0,
              kept: backup.kept ?? 0,
            })}{" "}
            {backup.offsite
              ? t("installation.backup_offsite")
              : t("installation.backup_same_computer")}
          </p>
        )}
      </Part>
      <Part
        title={t("installation.storage")}
        state={low ? "low" : storage.antivirus}
        help={
          low
            ? t("installation.low_space")
            : storage.antivirus === "off"
              ? t("installation.files_off")
              : storage.antivirus === "unchecked"
                ? t("installation.files_unchecked")
                : storage.antivirus === "unavailable"
                  ? t("installation.antivirus_silent")
                  : undefined
        }
        command={
          storage.antivirus === "unavailable" && !low
            ? "docker compose logs clamav"
            : undefined
        }
      >
        <p>
          {t("installation.sizes", {
            database: fileSize(storage.database_bytes),
            files: fileSize(storage.file_bytes),
            quota: fileSize(storage.quota_bytes),
          })}
        </p>
        {storage.free_bytes !== null && (
          <p>
            {t("installation.free", { size: fileSize(storage.free_bytes) })}
          </p>
        )}
      </Part>
      <Part
        title={t("installation.assistant")}
        state={assistant.state}
        help={
          assistant.state === "off"
            ? t("installation.models_off")
            : assistant.state === "unavailable"
              ? t("installation.models_silent")
              : assistant.missing.length
                ? t("installation.models_missing")
                : undefined
        }
        command={
          assistant.missing.length
            ? assistant.missing
                .map((name) => `ollama pull ${name}`)
                .join(" && ")
            : undefined
        }
      >
        {assistant.offered.length > 0 && (
          <p>
            {t("installation.models", { names: assistant.offered.join(", ") })}
          </p>
        )}
        {assistant.small && (
          <p>{t("installation.small_model", { name: assistant.small })}</p>
        )}
        <p>
          {assistant.cloud
            ? t("installation.cloud_on")
            : t("installation.cloud_off")}
        </p>
      </Part>
      <Part
        title={t("installation.speech")}
        state={speech.state}
        help={
          speech.state === "off"
            ? t("installation.speech_off")
            : speech.state === "unavailable"
              ? t("installation.look_at_log")
              : undefined
        }
        command={
          speech.state === "unavailable"
            ? "docker compose logs speech"
            : undefined
        }
      >
        {speech.model && (
          <p>{t("installation.speech_model", { name: speech.model })}</p>
        )}
      </Part>
      <Part
        title={t("installation.telegram")}
        state={telegram.state}
        help={
          telegram.state === "off"
            ? t("installation.telegram_off")
            : telegram.state === "failed"
              ? t("installation.look_at_log")
              : undefined
        }
        command={
          telegram.state === "failed" ? "docker compose logs worker" : undefined
        }
      >
        {telegram.mode !== "off" && (
          <p>
            {t("installation.telegram_use", {
              bot: "@" + (telegram.bot ?? ""),
              people: telegram.linked ?? 0,
              when: when(telegram.last_message_at),
            })}
          </p>
        )}
      </Part>
      <Part
        title={t("installation.worker")}
        state={worker.state}
        help={worker.state === "ok" ? undefined : t("installation.look_at_log")}
        command="docker compose logs worker"
      >
        <p>{t("installation.last", { when: when(worker.last_success_at) })}</p>
      </Part>
    </>
  );
}
