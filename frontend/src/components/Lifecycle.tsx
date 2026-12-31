import { useState } from "react";
import { Download, RotateCcw, Trash2 } from "lucide-react";
import { api, downloadAccountExport } from "../api";
import { t } from "../i18n";
import { errorText, formatDate } from "../utils";
import { SensitiveProof } from "./SensitiveProof";
import type { Proof } from "./SensitiveProof";
import type { Account, State } from "../types";
export function DeletedHouseholds({
  account,
  onChange,
}: {
  account: Account;
  onChange: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const [selected, setSelected] = useState("");
  const [proof, setProof] = useState<Proof>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!account.deleted_households?.length) return null;
  return (
    <section className="panel settings-panel">
      <h2>{t("lifecycle.deleted_households")}</h2>
      <p>{t("lifecycle.restore_detail")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {account.deleted_households.map((home) => (
        <div key={home.id} className="management-row">
          <div className="grow">
            <strong>{home.name}</strong>
            <small>
              {t("lifecycle.purge_date", {
                date: formatDate(home.purge_at, undefined, true),
              })}
            </small>
          </div>
          <button
            className="button secondary"
            disabled={busy}
            onClick={() => {
              setSelected(home.id);
              setProof(null);
            }}
          >
            <RotateCcw size={15} />
            {t("lifecycle.restore")}
          </button>
        </div>
      ))}
      {selected && (
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (!proof) return;
            setBusy(true);
            setError("");
            try {
              await onChange(() =>
                api("/household/restore", { household_id: selected, ...proof }),
              );
              setSelected("");
            } catch (error) {
              setError(errorText(error));
            } finally {
              setBusy(false);
            }
          }}
        >
          <SensitiveProof
            key={selected}
            account={account}
            purpose="household_restore"
            householdId={selected}
            onProof={setProof}
          />
          <button className="button primary" disabled={busy || !proof}>
            {t("lifecycle.confirm_restore")}
          </button>
        </form>
      )}
    </section>
  );
}
export function AccountLifecycle({
  account,
  onSignOut,
}: {
  account: Account;
  onSignOut: () => void;
}) {
  const [proof, setProof] = useState<Proof>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <section className="panel settings-panel">
      <h2>{t("lifecycle.your_data")}</h2>
      <p>{t("lifecycle.export_detail")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <button
        className="button secondary"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setError("");
          try {
            await downloadAccountExport();
          } catch (error) {
            setError(errorText(error));
          } finally {
            setBusy(false);
          }
        }}
      >
        <Download size={16} />
        {t("lifecycle.export")}
      </button>
      <details className="danger-zone">
        <summary>{t("lifecycle.delete_account")}</summary>
        <p>{t("lifecycle.delete_account_detail")}</p>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (!proof) return;
            setBusy(true);
            setError("");
            try {
              await api("/account/delete", proof);
              onSignOut();
            } catch (error) {
              setError(errorText(error));
            } finally {
              setBusy(false);
            }
          }}
        >
          <SensitiveProof
            account={account}
            purpose="account_delete"
            onProof={setProof}
          />
          <button className="button danger secondary" disabled={busy || !proof}>
            <Trash2 size={16} />
            {t("lifecycle.confirm_delete_account")}
          </button>
        </form>
      </details>
    </section>
  );
}
export function HouseholdLifecycle({
  state,
  account,
  onChange,
}: {
  state: State;
  account: Account;
  onChange: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const [proof, setProof] = useState<Proof>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (state.member.role !== "owner") return null;
  return (
    <section className="panel settings-panel">
      <details className="danger-zone">
        <summary>{t("lifecycle.delete_household")}</summary>
        <p>{t("lifecycle.delete_household_detail")}</p>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (!proof || name !== state.household.name) return;
            setBusy(true);
            setError("");
            try {
              await onChange(() =>
                api("/household/delete", { ...proof, name }),
              );
            } catch (error) {
              setError(errorText(error));
            } finally {
              setBusy(false);
            }
          }}
        >
          <label className="field">
            {t("lifecycle.type_name", { name: state.household.name })}
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              required
              autoComplete="off"
            />
          </label>
          <SensitiveProof
            account={account}
            purpose="household_delete"
            householdId={state.household.id}
            onProof={setProof}
          />
          <button
            className="button secondary danger"
            disabled={busy || !proof || name !== state.household.name}
          >
            <Trash2 size={16} />
            {t("lifecycle.confirm_delete_household")}
          </button>
        </form>
      </details>
    </section>
  );
}
