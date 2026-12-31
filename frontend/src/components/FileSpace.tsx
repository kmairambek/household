import { useEffect, useState } from "react";
import { t } from "../i18n";
import { api } from "../api";
import { fileSize } from "../files";
import { errorText } from "../utils";
import { ConfirmRemove } from "./ConfirmRemove";
import type { State } from "../types";

type Space = {
  used_bytes: number;
  quota_bytes: number;
  /** Only an owner may delete files for good, so only an owner is told. */
  removed?: { count: number; bytes: number };
};

/** How much room files take, and what an owner can do when it runs out. */
export function FileSpace({ state }: { state: State }) {
  const [space, setSpace] = useState<Space | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);
  const enabled = Boolean(state.files?.enabled);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void api<Space>("/files", undefined, controller.signal)
      .then(setSpace)
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [enabled, round, state.household.id, state.household.version]);
  if (!enabled || (!space && !error)) return null;
  const removed = space?.removed;
  return (
    <section className="panel settings-panel file-space">
      <h3>{t("space.title")}</h3>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {space && (
        <>
          <p>
            {t("space.used", {
              used: fileSize(space.used_bytes),
              quota: fileSize(space.quota_bytes),
            })}
          </p>
          <progress
            aria-label={t("space.title")}
            max={space.quota_bytes}
            value={space.used_bytes}
          />
        </>
      )}
      {removed && removed.count > 0 && (
        <>
          <p className="subtle">
            {t("space.removed", {
              count: removed.count,
              size: fileSize(removed.bytes),
            })}
          </p>
          <ConfirmRemove
            label={t("space.empty")}
            detail={t("space.empty_detail")}
            names={[]}
            busy={busy}
            onConfirm={() => {
              setBusy(true);
              setError("");
              void api<Space>("/files/empty", { count: removed.count })
                .then(setSpace)
                .catch((e) => {
                  setError(errorText(e));
                  setRound((now) => now + 1);
                })
                .finally(() => setBusy(false));
            }}
          />
        </>
      )}
    </section>
  );
}
