import { t } from "../i18n";
import { useState } from "react";
import { enableOffline, clearOffline, offlineEnabled } from "../offline";
import type { Account, State } from "../types";
export function OfflineSettings({
  account,
  state,
  reload,
}: {
  account: Account | null;
  state: State;
  reload: () => Promise<void>;
}) {
  const [enabled, setEnabled] = useState(() =>
    account ? offlineEnabled(account, state) : false,
  );
  return (
    <section className="offline-settings">
      <hr />
      <h3>{t("offlinesettings.offline_access_on_this_device")}</h3>
      <p>
        {t(
          "offlinesettings.save_a_private_copy_of_recently_viewed_records_for_up_to_2",
        )}
      </p>
      <label className="field checkbox-field">
        <input
          type="checkbox"
          checked={enabled}
          disabled={!account}
          onChange={async (event) => {
            if (!account) return;
            setEnabled(event.target.checked);
            if (event.target.checked) {
              setEnabled(enableOffline(account, state));
              await reload();
            } else clearOffline();
          }}
        />
        {t("offlinesettings.keep_a_recent_read_only_copy_on_this_device")}
      </label>
    </section>
  );
}
