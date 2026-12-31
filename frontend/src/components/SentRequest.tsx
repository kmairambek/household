import { t } from "../i18n";
import { formatDate } from "../utils";
import type { CloudRequest, ProviderPolicy, State } from "../types";

/** What the provider says about the text it receives, and when somebody last checked. */
export function PolicyNote({ policy }: { policy: ProviderPolicy }) {
  if (!policy.known)
    return <span>{t("privacy.policy_unknown", { name: policy.name })}</span>;
  return (
    <span>
      {t("privacy.policy_opt_in", {
        name: policy.name,
        days: policy.retention_days,
        date: formatDate(policy.checked!),
      })}{" "}
      <a href={policy.url} target="_blank" rel="noreferrer">
        {t("privacy.policy_link")}
      </a>
    </span>
  );
}

/** The exact words of one request, part by part, in the order the provider reads them. */
export function SentRequest({ request }: { request: CloudRequest }) {
  return (
    <div className="sent-request">
      {request.parts.map((part, index) => (
        <div key={index}>
          <strong>
            {t(`privacy.part_${part.role}`, { defaultValue: part.role })}
          </strong>
          <pre tabIndex={0}>{part.text}</pre>
        </div>
      ))}
      {request.answer && (
        <div>
          <strong>{t("privacy.part_answer")}</strong>
          <pre tabIndex={0}>{request.answer}</pre>
        </div>
      )}
    </div>
  );
}

export function sentLabel(
  request: Pick<CloudRequest, "policy" | "model" | "sent_at" | "sends">,
  household: State["household"],
) {
  const when = request.sent_at
    ? formatDate(request.sent_at, household, true)
    : "";
  const parts = [request.policy.name, request.model, when];
  if (request.sends > 1)
    parts.push(t("privacy.sent_times", { count: request.sends }));
  return parts.filter(Boolean).join(" · ");
}
