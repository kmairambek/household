import { useState } from "react";
import { Trash2 } from "lucide-react";
import { t } from "../i18n";

/** Removal is reversible, but it always says what else goes with it first. */
export function ConfirmRemove({
  label,
  names,
  detail,
  busy,
  onConfirm,
}: {
  label: string;
  names: string[];
  detail: string;
  busy: boolean;
  onConfirm: () => void;
}) {
  const [asking, setAsking] = useState(false);
  if (!asking)
    return (
      <button
        type="button"
        className="button text danger"
        disabled={busy}
        onClick={() => setAsking(true)}
      >
        <Trash2 size={15} />
        {label}
      </button>
    );
  return (
    <div className="confirm-remove" role="group" aria-label={label}>
      <p>{detail}</p>
      {names.length > 0 && (
        <p>{t("remove.also", { names: names.join(", ") })}</p>
      )}
      <div className="button-row">
        <button
          type="button"
          className="button secondary danger"
          disabled={busy}
          onClick={onConfirm}
        >
          {label}
        </button>
        <button
          type="button"
          className="button text"
          onClick={() => setAsking(false)}
        >
          {t("editor.cancel")}
        </button>
      </div>
    </div>
  );
}
