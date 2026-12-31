import { t } from "../i18n";
import { useTelegramMainButton } from "../hooks/useTelegramMainButton";
import { watchAgent } from "../agentEvents";
import type { AgentStage } from "../agentEvents";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  ArrowDownLeft,
  MessageSquare,
  Send,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { APIError, api, newKey } from "../api";
import { errorText, formatDate } from "../utils";
import type { CloudRequest, State, Receipt, Resource, TypeDef } from "../types";
import { Icon } from "./ui";
import { VoiceInput } from "./VoiceInput";
import { PolicyNote, SentRequest } from "./SentRequest";

export type AssistantStatus = { busy: boolean; unread: boolean };

type Question = { id: string; text: string };

type Reply = {
  key: string;
  message: string;
  created_at: string;
  change: Receipt | null;
  question?: { id: string } | null;
  provider: string;
  model: string;
};

export function Assistant({
  state,
  open,
  onStatus,
  close,
  onChanged,
  onError,
  currentPageKey = null,
}: {
  state: State;
  open: boolean;
  onStatus: (status: AssistantStatus) => void;
  close: () => void;
  onChanged: () => Promise<void>;
  onError: (s: string) => void;
  currentPageKey?: string | null;
}) {
  const [draft, setDraft] = useState("");
  const formRef = useRef<HTMLFormElement>(null);
  const [messages, setMessages] = useState<
    { role: string; text: string; status?: string }[]
  >([]);
  const [pending, setPending] = useState<{
    key: string;
    text: string;
    page: string | null;
    answers?: string;
  } | null>(null);
  // The assistant asked for something it needs. The next message answers it, unless it is set aside.
  const [question, setQuestion] = useState<Question | null>(null);
  const [waiting, setWaiting] = useState<CloudRequest | null>(null);
  const [stage, setStage] = useState<AgentStage>("waiting");
  const stream = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [unread, setUnread] = useState(false);
  const openRef = useRef(open);
  const draftRef = useRef(draft);
  openRef.current = open;
  draftRef.current = draft;
  const [elapsed, setElapsed] = useState(0);
  const [history, setHistory] = useState<Reply[]>([]);
  const end = useRef<HTMLDivElement>(null);
  const mounted = useRef(false);
  const simulator = state.agent.provider === "mock";
  // Suggestions name the household's own collections, never a fixed subject.
  const collection = (
    state.resources.find((resource) => resource.kind === "type") as
      Resource<TypeDef> | undefined
  )?.body.plural;
  const currentPage = state.resources.find(
    (resource) => resource.kind === "page" && resource.key === currentPageKey,
  );
  useTelegramMainButton({
    visible: open,
    priority: 10,
    text: t("assistant.send_message"),
    enabled: Boolean(
      state.agent.enabled && draft.trim() && !busy && !voiceBusy && !waiting,
    ),
    busy,
    onClick: () => formRef.current?.requestSubmit(),
  });
  useEffect(() => {
    onStatus({ busy, unread });
  }, [busy, unread, onStatus]);
  useEffect(() => {
    if (open) setUnread(false);
  }, [open]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      stream.current?.abort();
    };
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    void api<{ items: Reply[] }>("/agent/history", undefined, abort.signal)
      .then((result) => {
        setHistory(result.items);
        const asked = result.items.find((item) => item.question);
        if (asked?.question)
          setQuestion({ id: asked.question.id, text: asked.message });
      })
      .catch(() => {});
    return () => abort.abort();
  }, [state.household.id, state.member.id]);
  useEffect(() => {
    if (!busy) return;
    const started = Date.now();
    const timer = window.setInterval(
      () => setElapsed(Math.floor((Date.now() - started) / 1000)),
      1000,
    );
    return () => window.clearInterval(timer);
  }, [busy]);
  useEffect(() => {
    if (open) end.current?.scrollIntoView({ block: "nearest" });
  }, [messages, busy, open, waiting]);
  // Approving repeats the same request with the same key, so it can never be applied twice.
  const send = async (approve?: { id: string; rest: boolean }) => {
    const text = draft.trim();
    if (!text || busy || voiceBusy || !state.agent.enabled) return;
    if (waiting && !approve) return;
    const req =
      pending?.text === text
        ? pending
        : {
            key: newKey(),
            text,
            page: currentPageKey,
            answers: question?.id,
          };
    setPending(req);
    setWaiting(null);
    setBusy(true);
    setElapsed(0);
    setStage("waiting");
    stream.current?.abort();
    const progress = new AbortController();
    stream.current = progress;
    void watchAgent(req.key, progress.signal, (stage) => {
      if (mounted.current && !progress.signal.aborted) setStage(stage);
    });
    if (pending?.key !== req.key)
      setMessages((m) => [...m, { role: "user", text }]);
    try {
      const result = await api<{
        message: string;
        change: Receipt | null;
        question?: { id: string };
        approval?: CloudRequest;
      }>("/agent/turn", {
        message: text,
        idempotency_key: req.key,
        current_page_key: req.page,
        ...(req.answers ? { answers: req.answers } : {}),
        ...(approve
          ? { approve_request: approve.id, approve_rest: approve.rest }
          : {}),
      });
      if (!mounted.current) return;
      if (result.approval) {
        setWaiting(result.approval);
        if (!openRef.current) setUnread(true);
        return;
      }
      setMessages((m) => [
        ...m,
        {
          role: "assistant",
          text: result.message,
          status: result.change
            ? t("assistant.applied_change_value", {
                value1: result.change.version,
              })
            : result.question
              ? undefined
              : t("assistant.no_changes"),
        },
      ]);
      setQuestion(
        result.question
          ? { id: result.question.id, text: result.message }
          : null,
      );
      setDraft("");
      setPending(null);
      if (!openRef.current) setUnread(true);
      await onChanged();
    } catch (e) {
      if (!mounted.current) return;
      // A failed transport may follow a committed change. Keep that request key
      // for a retry; known rejected requests can safely start a fresh turn.
      if (
        e instanceof APIError &&
        e.status >= 400 &&
        e.status < 500 &&
        e.status !== 409
      )
        setPending(null);
      if (e instanceof APIError && e.code === "question_expired")
        setQuestion(null);
      const message = errorText(e);
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          text: t("assistant.that_request_did_not_complete_value", {
            value1: message,
          }),
        },
      ]);
      if (!openRef.current) setUnread(true);
      onError(message);
    } finally {
      progress.abort();
      if (mounted.current) setBusy(false);
    }
  };
  return (
    <aside
      className="assistant-panel"
      id="household-assistant"
      aria-label={t("assistant.household_assistant_conversation")}
      hidden={!open}
    >
      <div className="assistant-head">
        <Icon>
          <Sparkles size={18} />
        </Icon>
        <div>
          <strong>{t("assistant.your_household_assistant")}</strong>
          <small>
            <span
              className={`tiny-dot ${state.agent.enabled ? "" : "offline"}`}
            />
            {state.agent.enabled
              ? simulator
                ? t("assistant.scenario_simulator_no_model_required")
                : t("assistant.value_configured", { value1: state.agent.model })
              : t("assistant.choose_a_provider_in_connections")}
          </small>
          {currentPage && (
            <small>
              {t("assistant.current_page", {
                page: String(currentPage.body.title),
              })}
            </small>
          )}
        </div>
        <button
          className="icon-button"
          aria-label={t("assistant.close_assistant")}
          onClick={close}
        >
          <X size={17} />
        </button>
      </div>
      <div className="assistant-messages">
        <div className="assistant-intro">
          <span className="assistant-logo">
            <Sparkles size={25} />
          </span>
          <h3>
            {t("assistant.a_little_help")}
            <br />
            {t("assistant.a_lot_of_possibilities")}
          </h3>
          <p>
            {simulator
              ? t(
                  "assistant.the_simulator_uses_english_examples_try_complete_household",
                )
              : t(
                  "assistant.build_a_space_add_an_entry_or_ask_about_the_records_you_ca",
                )}
          </p>
        </div>
        <div className="assistant-bubble">
          {t("assistant.try_something_like")}
        </div>
        {(simulator
          ? [
              t("assistant.create_a_grocery_list", { lng: "en" }),
              t("assistant.add_milk_to_grocery_list", { lng: "en" }),
              t("assistant.mark_milk_bought_in_groceries", { lng: "en" }),
              t("assistant.show_groceries", { lng: "en" }),
            ]
          : [
              ...(collection
                ? [
                    t("assistant.suggest_count", { collection }),
                    t("assistant.suggest_latest", { collection }),
                  ]
                : []),
              t("assistant.suggest_new_collection"),
            ]
        ).map((text) => (
          <button
            className="suggestion"
            key={text}
            disabled={busy}
            onClick={() => setDraft(text)}
          >
            {text}
            <ArrowDownLeft size={15} />
          </button>
        ))}
        <div className="assistant-hint">
          <ShieldCheck size={16} />
          <p>
            {t(
              "assistant.routine_changes_apply_automatically_you_can_undo_the_lates",
            )}
          </p>
        </div>
        {!state.agent.enabled && (
          <div className="model-offline">
            <MessageSquare size={18} />
            <strong>
              {t("assistant.your_assistant_is_waiting_for_a_model")}
            </strong>
            <p>
              {t(
                "assistant.a_household_owner_can_select_a_local_model_the_scenario_si",
              )}
            </p>
          </div>
        )}
        {history.length > 0 && (
          <details className="assistant-history">
            <summary>
              {t("assistant.history_count", { count: history.length })}
            </summary>
            {history.map((reply) => (
              <div key={reply.key} className="chat-message assistant">
                <small>
                  {formatDate(reply.created_at, state.household, true)}
                </small>
                <p>{reply.message}</p>
                {!reply.change && !reply.question && (
                  <small>{t("assistant.no_changes")}</small>
                )}
              </div>
            ))}
          </details>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`chat-message ${m.role}`}>
            <p>{m.text}</p>
            {m.status && <small>{m.status}</small>}
          </div>
        ))}
        {busy && (
          <div className="chat-message assistant thinking" role="status">
            <span className="tiny-dot" />
            {simulator
              ? t("assistant.running_the_scenario")
              : {
                  waiting: t("assistant.waiting_for_the_model"),
                  planning: t("assistant.planning_your_request"),
                  reading: t("assistant.reading_permitted_records"),
                  committing: t("assistant.applying_checked_changes"),
                  completed: t("assistant.finishing_your_request"),
                  failed: t("assistant.request_failed"),
                  access_changed: t("assistant.household_access_changed"),
                }[stage]}
            {elapsed > 0 ? ` · ${t("voice.seconds", { count: elapsed })}` : ""}
          </div>
        )}
        {waiting && (
          <section
            className="chat-message assistant send-preview"
            aria-label={t("privacy.preview_title")}
          >
            <strong>
              {t("privacy.preview_asks", { name: waiting.policy.name })}
            </strong>
            <p>{t("privacy.preview_nothing_sent")}</p>
            <details>
              <summary>
                {t("privacy.preview_text", {
                  size: Math.max(1, Math.round(waiting.size / 1024)),
                })}
              </summary>
              <SentRequest request={waiting} />
            </details>
            <small>
              <PolicyNote policy={waiting.policy} />
            </small>
            <div className="button-row">
              <button
                type="button"
                className="button primary"
                onClick={() => void send({ id: waiting.id, rest: false })}
              >
                {t("privacy.preview_send")}
              </button>
              <button
                type="button"
                className="button secondary"
                onClick={() => void send({ id: waiting.id, rest: true })}
              >
                {t("privacy.preview_send_rest")}
              </button>
              <button
                type="button"
                className="button text"
                onClick={() => {
                  setWaiting(null);
                  setPending(null);
                  setMessages((current) => [
                    ...current,
                    {
                      role: "assistant",
                      text: t("privacy.preview_cancelled"),
                    },
                  ]);
                }}
              >
                {t("privacy.preview_cancel")}
              </button>
            </div>
          </section>
        )}
        <div ref={end} />
      </div>
      <form
        ref={formRef}
        className="composer"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          void send();
        }}
      >
        {question && (
          <div className="answering">
            <p id="assistant-question">
              {t("assistant.answering", { question: question.text })}
            </p>
            <button
              type="button"
              className="button text"
              disabled={busy || Boolean(waiting)}
              onClick={() => {
                setQuestion(null);
                setPending(null);
              }}
            >
              {t("assistant.something_else")}
            </button>
          </div>
        )}
        <label className="sr-only" htmlFor="assistant-message">
          {t("assistant.message_your_assistant")}
        </label>
        <textarea
          id="assistant-message"
          value={draft}
          disabled={busy || Boolean(waiting)}
          aria-describedby={question ? "assistant-question" : undefined}
          onChange={(e) => setDraft(e.target.value)}
          maxLength={4000}
          placeholder={
            question
              ? t("assistant.your_answer")
              : simulator
                ? t("assistant.try_create_a_grocery_list")
                : t("assistant.what_would_make_life_a_little_easier")
          }
          rows={3}
        />
        <VoiceInput
          enabled={state.agent.enabled}
          open={open}
          disabled={busy}
          onBusyChange={setVoiceBusy}
          onTranscript={(text) => {
            const existing = draftRef.current.trimEnd();
            const next = existing ? `${existing}\n${text}` : text;
            if (next.length > 4000)
              return t(
                "assistant.the_transcript_and_draft_exceed_4_000_characters_shorten_y",
              );
            draftRef.current = next;
            setDraft(next);
            return null;
          }}
        />
        <div className="composer-actions">
          <span>
            {simulator
              ? t("assistant.deterministic_simulator")
              : state.agent.cloud
                ? t("assistant.external_model")
                : t("assistant.local_model")}
          </span>
          <button
            className="composer-send"
            aria-label={t("assistant.send_message")}
            disabled={
              !state.agent.enabled ||
              !draft.trim() ||
              busy ||
              voiceBusy ||
              Boolean(waiting)
            }
          >
            <Send size={16} />
          </button>
        </div>
      </form>
      <p className="assistant-footer">
        {t(
          `disclosure.${state.agent.enabled ? (state.agent.provider === "cloud" && state.household.cloud_records_enabled ? "cloud_records" : state.agent.provider) : "disabled"}`,
          { defaultValue: state.agent.disclosure },
        )}{" "}
        {t(
          "assistant.your_assistant_replies_are_saved_for_this_membership_acros",
        )}
      </p>
    </aside>
  );
}
