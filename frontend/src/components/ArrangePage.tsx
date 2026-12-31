import { useState } from "react";
import { ArrowDown, ArrowUp, Eye, EyeOff, Filter } from "lucide-react";
import { t } from "../i18n";
import { errorText } from "../utils";
import {
  arranged,
  arrangeOperation,
  moved,
  together,
  viewOf,
} from "../personal";
import type { Arranged } from "../personal";
import { FilterRows } from "./QueryControls";
import type { Mutate, PageDef, Resource, State, TypeDef } from "../types";

/** How one person sees a shared page. Open to everyone, because nobody else is affected. */
export function ArrangePage({
  page: whole,
  state,
  mutate,
  onClose,
}: {
  page: Resource<PageDef>;
  state: State;
  mutate: Mutate;
  onClose: () => void;
}) {
  // People who may only look never see an entry form, so there is nothing to arrange.
  const page = {
    ...whole,
    body: {
      ...whole.body,
      components: whole.body.components.filter(
        (c) => c.kind !== "form" || state.member.role !== "viewer",
      ),
    },
  };
  const view = viewOf(state, page.key);
  const [seen] = useState(state.household.version);
  const [items, setItems] = useState(() => together(arranged(page, view)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const change = (key: string, values: Partial<Arranged>) =>
    setItems((all) =>
      all.map((i) => (i.component.key === key ? { ...i, ...values } : i)),
    );
  const save = async (operation: unknown) => {
    setBusy(true);
    setError("");
    try {
      await mutate(
        [operation],
        t("view.saved", { title: page.body.title }).slice(0, 240),
        seen,
      );
      onClose();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <section className="page-editor panel" aria-label={t("view.arrange")}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save(arrangeOperation(page, items));
        }}
      >
        <div className="editor-toolbar">
          <h2>{t("view.arrange")}</h2>
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={onClose}
          >
            {t("editor.cancel")}
          </button>
          <button className="button primary" disabled={busy}>
            {t("view.save")}
          </button>
        </div>
        <p className="subtle">{t("view.help")}</p>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <ol className="arrange-blocks">
          {items.map((item, index) => {
            const { component: c, hidden, where } = item;
            const query = state.resources.find(
              (r) => r.kind === "query" && r.key === c.query_key,
            )?.body;
            const type = state.resources.find(
              (r) =>
                r.kind === "type" && r.key === (c.type_key ?? query?.type_key),
            ) as Resource<TypeDef> | undefined;
            const fields =
              type?.body.fields.filter(
                (f) => f.read !== "private" && !f.hidden,
              ) ?? [];
            const used = (query?.where as unknown[] | undefined)?.length ?? 0;
            return (
              <li key={c.key} className={hidden ? "is-hidden" : ""}>
                <div className="arrange-row">
                  <strong>{c.title}</strong>
                  <button
                    type="button"
                    className="button secondary"
                    disabled={!index}
                    onClick={() => setItems(moved(items, c.key, -1))}
                    aria-label={t("view.move_up", { title: c.title })}
                  >
                    <ArrowUp size={16} />
                  </button>
                  <button
                    type="button"
                    className="button secondary"
                    disabled={index === items.length - 1}
                    onClick={() => setItems(moved(items, c.key, 1))}
                    aria-label={t("view.move_down", { title: c.title })}
                  >
                    <ArrowDown size={16} />
                  </button>
                  <button
                    type="button"
                    className="button secondary"
                    aria-pressed={hidden}
                    onClick={() => change(c.key, { hidden: !hidden })}
                    aria-label={t(
                      hidden ? "view.show_named" : "view.hide_named",
                      {
                        title: c.title,
                      },
                    )}
                  >
                    {hidden ? <Eye size={16} /> : <EyeOff size={16} />}
                    {t(hidden ? "view.show" : "view.hide")}
                  </button>
                </div>
                {!hidden &&
                  !["text", "form"].includes(c.kind) &&
                  fields.length > 0 && (
                    <details open={where.length > 0 || undefined}>
                      <summary>
                        <Filter size={14} />{" "}
                        {t("view.filter_named", { title: c.title })}
                      </summary>
                      <FilterRows
                        where={where}
                        fields={fields}
                        state={state}
                        max={Math.min(4, 8 - used)}
                        onChange={(next) => change(c.key, { where: next })}
                      />
                    </details>
                  )}
              </li>
            );
          })}
        </ol>
        {view && (
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={() =>
              void save({
                op: "ui.arrange_page",
                key: page.key,
                components: [],
              })
            }
          >
            {t("view.reset")}
          </button>
        )}
      </form>
    </section>
  );
}
