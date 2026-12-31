import { t } from "../i18n";
import { agendaRows } from "../agenda";
import { format, formatDate } from "../utils";
import type { RecordItem, State, Resource, TypeDef, Component } from "../types";
export function Agenda({
  rows,
  component,
  state,
  type,
  onEdit,
}: {
  rows: RecordItem[];
  component: Component;
  state: State;
  type: Resource<TypeDef>;
  onEdit: (type: Resource<TypeDef>, record: RecordItem) => void;
}) {
  const upcoming = agendaRows(
    rows,
    component.fields[0],
    state.household.timezone || "UTC",
    component.date_mode === "yearly",
  );
  const days = [...new Set(upcoming.map((item) => item.date))];
  return (
    <div className="agenda">
      <p className="panel-footnote">{t("agenda.window")}</p>
      {!days.length && <p>{t("agenda.empty")}</p>}
      {days.map((day) => (
        <section className="agenda-day" key={day}>
          <h4>
            <time dateTime={day}>{formatDate(day, state.household)}</time>
          </h4>
          <ul>
            {upcoming
              .filter((item) => item.date === day)
              .map(({ record }) => (
                <li key={record.key}>
                  <button
                    className="agenda-record"
                    onClick={() => onEdit(type, record)}
                  >
                    {format(record.body.data[type.body.title_field])}
                  </button>
                </li>
              ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
