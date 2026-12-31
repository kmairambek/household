import { Plug } from "lucide-react";
import { t } from "../i18n";
import { SecretReveal } from "./HouseholdSettings";

/** How to connect Claude, ChatGPT or a desktop program to this household. */
export function OutsideAssistants({
  owner,
  allowed,
  busy,
  onAllow,
}: {
  owner: boolean;
  allowed: boolean;
  busy: boolean;
  onAllow: (allowed: boolean) => void;
}) {
  const address = `${window.location.origin}/mcp`;
  const reachable =
    window.location.protocol === "https:" &&
    window.location.hostname !== "localhost";
  return (
    <section className="panel settings-panel" aria-labelledby="outside-title">
      <div className="settings-title">
        <Plug size={22} />
        <div>
          <h2 id="outside-title">{t("outside.title")}</h2>
          <p>{t("outside.detail")}</p>
        </div>
      </div>
      <label className="field checkbox-field consent-field">
        <input
          type="checkbox"
          checked={allowed}
          disabled={!owner || busy}
          onChange={(e) => onAllow(e.target.checked)}
        />
        <span>{t("outside.allow")}</span>
      </label>
      {!owner && !allowed && (
        <p className="panel-footnote">{t("outside.ask_owner")}</p>
      )}
      {allowed && (
        <>
          <SecretReveal
            title={t("outside.address")}
            value={address}
            detail={
              reachable ? t("outside.address_detail") : t("outside.not_public")
            }
          />
          <ul className="how-to">
            <li>{t("outside.claude")}</li>
            <li>{t("outside.chatgpt")}</li>
            <li>{t("outside.desktop")}</li>
          </ul>
          <p className="subtle">{t("outside.leaves")}</p>
        </>
      )}
    </section>
  );
}
