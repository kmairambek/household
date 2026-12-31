import { flushQueuedLogout } from "../logout";
import { isTelegram, isTelegramEntry, parseTelegramStart } from "../telegram";
import {
  clearTelegramSession,
  exchangeTelegramSession,
  renewTelegramSession,
  telegramBearer,
} from "../telegramAuth";
import type { TelegramSession } from "../telegramAuth";
import { t } from "../i18n";
import {
  clearOffline,
  readOffline,
  saveOffline,
  queueLogout,
  logoutPending,
} from "../offline";
import { parseRoute, writeRoute } from "../routing";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, APIError, newKey, setActiveHousehold } from "../api";
import { errorText } from "../utils";
import type {
  Account,
  Notice,
  Receipt,
  State,
  InstallationConfig,
  Mutate,
} from "../types";
import { applyLocale, defaultConfig, resolveLocale } from "../i18n";
type AuthSession = {
  authenticated: boolean;
  registration_enabled: boolean;
  first_visit?: boolean;
  config?: InstallationConfig;
  preferences?: { locale: string };
};
async function readAuthSession() {
  let result = await api<AuthSession>("/auth/session");
  if (!result.authenticated && telegramBearer()) {
    if (await renewTelegramSession())
      result = await api<AuthSession>("/auth/session");
  }
  return result;
}
export function useHouseholdSession(onReset: () => void) {
  const reset = useRef(onReset);
  reset.current = onReset;
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [offlineAt, setOfflineAt] = useState<number | null>(null);
  const [config, setConfig] = useState<InstallationConfig>(defaultConfig);
  const [registration, setRegistration] = useState(false);
  const [firstVisit, setFirstVisit] = useState(false);
  const [telegramLink, setTelegramLink] = useState<TelegramSession | null>(
    null,
  );
  const startView = useRef<string | null>(null);
  const launchHint = useRef(
    new URLSearchParams(window.location.search).get("startapp") || "",
  );
  const [state, setState] = useState<State | null>(null);
  const [account, setAccount] = useState<Account | null>(null);
  const generation = useRef(0);
  const tenantId = useRef<string | null>(null);
  const authority = useRef("");
  const reloadRunning = useRef<Promise<void> | null>(null);
  const changingHousehold = useRef(false);
  const refreshRunning = useRef<Promise<void> | null>(null);
  const readController = useRef<AbortController | null>(null);
  const [invite, setInvite] = useState(
    () => new URLSearchParams(window.location.search).get("invite") || "",
  );

  const [history, setHistory] = useState<Receipt[]>([]);
  const [notices, setNotices] = useState<Notice[]>([]);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [busy, setBusy] = useState(false);

  const pendingMutation = useRef<{
    fingerprint: string;
    request: Record<string, unknown>;
  } | null>(null);
  const clearTenant = useCallback(() => {
    generation.current += 1;
    clearOffline();
    setOfflineAt(null);
    readController.current?.abort();
    refreshRunning.current = null;
    setActiveHousehold(null);
    tenantId.current = null;
    setState(null);
    setHistory([]);
    setNotices([]);
    reset.current();
    setError("");
    setToast("");
    setBusy(false);
    pendingMutation.current = null;
  }, []);
  const signOut = useCallback(() => {
    if (navigator.onLine === false && !isTelegram()) queueLogout();
    clearTelegramSession();
    setTelegramLink(null);
    clearTenant();
    setAccount(null);
    setAuthenticated(false);
    // Whoever signs out has an account, so nobody needs the setup code again.
    setFirstVisit(false);
    window.history.replaceState({}, "", isTelegramEntry() ? "/tg/" : "/");
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, [clearTenant]);
  const reloadAccount = useCallback(async () => {
    if (changingHousehold.current) return;
    let epoch = generation.current;
    let next = await api<Account>("/account");
    if (epoch !== generation.current || changingHousehold.current) return;
    const requested = parseRoute().householdId;
    if (requested && requested !== next.active_household_id) {
      if (next.households.some((h) => h.id === requested)) {
        clearTenant();
        epoch = generation.current;
        next = await api<Account>("/households/switch", {
          household_id: requested,
        });
        if (
          epoch !== generation.current ||
          parseRoute().householdId !== requested
        )
          return;
      } else {
        if (next.active_household_id)
          writeRoute(next.active_household_id, "home", true);
        setError(
          t("householdsession.this_household_is_not_available_to_your_account"),
        );
      }
    }
    if (!parseRoute().householdId && next.active_household_id)
      writeRoute(next.active_household_id, startView.current || "home", true);
    startView.current = null;
    if (tenantId.current && tenantId.current !== next.active_household_id)
      clearTenant();
    tenantId.current = next.active_household_id;
    setAccount(next);
    if (next.config) setConfig(next.config);
    setActiveHousehold(next.active_household_id);
    return next;
  }, [clearTenant]);
  const refresh = useCallback(async () => {
    while (refreshRunning.current) await refreshRunning.current;
    if (changingHousehold.current) return;
    const epoch = generation.current;
    const controller = new AbortController();
    readController.current = controller;
    const work = (async () => {
      try {
        const [next, log, inbox] = await Promise.all([
          api<State>("/state", undefined, controller.signal),
          api<{ items: Receipt[] }>("/history", undefined, controller.signal),
          api<{ items: Notice[] }>(
            "/notifications",
            undefined,
            controller.signal,
          ),
        ]);
        if (epoch !== generation.current) return;
        const privacy = `${next.household.id}:${next.member.id}:${next.member.role}`;
        if (authority.current && authority.current !== privacy) {
          clearOffline();
          generation.current++;
          pendingMutation.current = null;
          reset.current();
          setActiveHousehold(null);
          setActiveHousehold(next.household.id);
        }
        authority.current = privacy;
        setState((current) =>
          current?.household.version === next.household.version &&
          JSON.stringify(current.member) === JSON.stringify(next.member) &&
          JSON.stringify(current.household) ===
            JSON.stringify(next.household) &&
          JSON.stringify(current.agent) === JSON.stringify(next.agent)
            ? current
            : next,
        );
        setHistory(log.items);
        setNotices(inbox.items);
      } catch (e) {
        if (epoch !== generation.current || controller.signal.aborted) return;
        if (e instanceof APIError && e.status === 401) signOut();
        else if (e instanceof APIError && [403, 409].includes(e.status)) {
          clearTenant();
          await reloadAccount();
        } else setError(errorText(e));
      }
    })();
    refreshRunning.current = work;
    await work;
    if (refreshRunning.current === work) refreshRunning.current = null;
  }, [signOut, clearTenant, reloadAccount]);
  const reload = useCallback(async () => {
    if (navigator.onLine === false || changingHousehold.current) return;
    const epoch = generation.current;
    // A reload requested after a write must observe that write, even if a poll
    // started before it. Serialize reads instead of returning the older poll.
    while (reloadRunning.current) await reloadRunning.current;
    if (epoch !== generation.current || changingHousehold.current) return;
    const work = (async () => {
      let path: string;
      do {
        path = parseRoute().path;
        try {
          const next = await reloadAccount();
          if (next?.active_household_id) await refresh();
        } catch (error) {
          if (epoch !== generation.current || changingHousehold.current) return;
          if (error instanceof APIError && error.status === 401) {
            signOut();
            return;
          }
          throw error;
        }
      } while (path !== parseRoute().path);
    })();
    reloadRunning.current = work;
    try {
      await work;
    } finally {
      if (reloadRunning.current === work) reloadRunning.current = null;
    }
  }, [reloadAccount, refresh, signOut]);
  const changeHousehold = async (action: () => Promise<unknown>) => {
    if (changingHousehold.current) return;
    changingHousehold.current = true;
    clearTenant();
    const epoch = generation.current;
    let failure: unknown;
    try {
      // Account reads may save the session's active household. Drain an older
      // poll and prevent new ones until the write and its route change finish.
      while (reloadRunning.current) await reloadRunning.current.catch(() => {});
      if (epoch !== generation.current) return;
      const result = (await action()) as Account | undefined;
      if (epoch !== generation.current) return;
      if (result?.active_household_id)
        writeRoute(result.active_household_id, "home");
    } catch (e) {
      failure = e;
    } finally {
      changingHousehold.current = false;
    }
    if (epoch !== generation.current) return;
    setAccount(null);
    await reload();
    if (failure) {
      setError(errorText(failure));
      throw failure;
    }
  };
  useEffect(() => {
    const epoch = generation.current;
    let disposed = false;
    const current = () => !disposed && epoch === generation.current;
    const url = new URL(window.location.href);
    if (url.searchParams.has("invite")) {
      url.searchParams.delete("invite");
      window.history.replaceState({}, "", url);
    }
    if (url.searchParams.has("startapp")) {
      url.searchParams.delete("startapp");
      window.history.replaceState({}, "", url);
    }
    void (async () => {
      if (isTelegram()) {
        const launch = await exchangeTelegramSession();
        if (!current()) return;
        const start = parseTelegramStart(
          launch.start_param || launchHint.current,
        );
        if (start.invite) setInvite(start.invite);
        if (start.householdId)
          writeRoute(start.householdId, start.view || "home", true);
        else startView.current = start.view || null;
        if (!launch.linked) setTelegramLink(launch);
      }
      if (!isTelegram() && logoutPending()) {
        setAuthenticated(false);
        await flushQueuedLogout();
        return;
      }
      await readAuthSession()
        .then((r) => {
          if (!current()) return;
          if (r.config) {
            setConfig(r.config);
            applyLocale(
              resolveLocale(
                r.preferences?.locale || "",
                "",
                r.config.locales,
                r.config.default_locale,
              ),
            );
          }
          setAuthenticated(r.authenticated);
          setRegistration(r.registration_enabled);
          setFirstVisit(Boolean(r.first_visit));
        })
        .catch((e) => {
          if (!current()) return;
          const snapshot =
            navigator.onLine === false && !isTelegramEntry()
              ? readOffline()
              : null;
          if (snapshot) {
            setAccount(snapshot.account);
            setState(snapshot.state);
            setHistory(snapshot.history);
            setNotices(snapshot.notices);
            setOfflineAt(snapshot.savedAt);
            if (parseRoute().householdId !== snapshot.state.household.id)
              writeRoute(snapshot.state.household.id, "home", true);
            setActiveHousehold(snapshot.state.household.id);
            setAuthenticated(true);
          } else {
            setError(errorText(e));
            if (isTelegramEntry()) setAuthenticated(false);
          }
        });
    })().catch((error) => {
      if (!current()) return;
      setError(errorText(error));
      if (isTelegramEntry()) setAuthenticated(false);
    });
    return () => {
      disposed = true;
    };
  }, []);
  useEffect(() => {
    const unlinked = (event: Event) => {
      clearTenant();
      setAccount(null);
      setAuthenticated(false);
      setTelegramLink((event as CustomEvent<TelegramSession>).detail);
    };
    window.addEventListener("household:telegram-link", unlinked);
    return () =>
      window.removeEventListener("household:telegram-link", unlinked);
  }, [clearTenant]);
  useEffect(() => {
    if (!authenticated) return;
    void reload().catch((e) => setError(errorText(e)));
    const poll = () => {
      if (!document.hidden && !refreshRunning.current)
        void reload().catch((e) => setError(errorText(e)));
    };
    const timer = setInterval(poll, 10000);
    window.addEventListener("focus", poll);
    document.addEventListener("visibilitychange", poll);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", poll);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [authenticated, reload]);
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(""), 5000);
    return () => clearTimeout(t);
  }, [toast]);

  const mutate: Mutate = async (operations, summary, seen) => {
    if (!state) return;
    const epoch = generation.current;
    const fingerprint = JSON.stringify({ operations, summary, seen });
    if (pendingMutation.current?.fingerprint !== fingerprint)
      pendingMutation.current = {
        fingerprint,
        request: {
          protocol: "household.v1",
          expected_version: seen ?? state.household.version,
          idempotency_key: newKey(),
          summary,
          operations,
        },
      };
    let result: Receipt;
    try {
      result = await api<Receipt>("/changes", pendingMutation.current.request);
      if (epoch !== generation.current) return;
      pendingMutation.current = null;
    } catch (error) {
      if (epoch !== generation.current) return;
      if (error instanceof APIError && error.status < 500)
        pendingMutation.current = null;
      // Show the newer version behind the form, so reopening it is enough.
      if (error instanceof APIError && error.code === "version_conflict")
        void refresh();
      throw error;
    }
    setToast(result.summary);
    await refresh();
  };
  const revert = async (item: Receipt) => {
    if (!state) return;
    const epoch = generation.current;
    setBusy(true);
    setError("");
    try {
      await api(`/changes/${item.id}/undo`, {
        expected_version: state.household.version,
        idempotency_key: newKey(),
      });
      if (epoch !== generation.current) return;
      await refresh();
      if (epoch !== generation.current) return;
      setToast(
        item.source === "undo"
          ? t("householdsession.change_restored")
          : t(
              "householdsession.change_undone_you_can_restore_it_from_activity",
            ),
      );
    } catch (e) {
      if (epoch === generation.current) setError(errorText(e));
    } finally {
      if (epoch === generation.current) setBusy(false);
    }
  };

  useEffect(() => {
    if (account && state && !offlineAt && !isTelegram())
      saveOffline(account, state, history, notices);
  }, [account, state, history, notices, offlineAt]);
  useEffect(() => {
    const connected = () => {
      clearTenant();
      setAccount(null);
      if (!isTelegram() && logoutPending()) {
        setAuthenticated(false);
        void flushQueuedLogout().catch((error) => setError(errorText(error)));
        return;
      }
      setAuthenticated(null);
      void readAuthSession()
        .then((result) => setAuthenticated(result.authenticated))
        .catch((error) => setError(errorText(error)));
    };
    window.addEventListener("online", connected);
    return () => window.removeEventListener("online", connected);
  }, [clearTenant]);
  useEffect(() => {
    applyLocale(
      resolveLocale(
        account?.preferences?.locale || "",
        state?.household.locale || "",
        config.locales,
        config.default_locale,
      ),
    );
  }, [account?.preferences?.locale, state?.household.locale, config]);
  return {
    offlineAt,
    telegramLink,
    setTelegramLink,
    authenticated,
    setAuthenticated,
    registration,
    firstVisit,
    config,
    state,
    account,
    invite,
    setInvite,
    history,
    notices,
    error,
    setError,
    toast,
    setToast,
    busy,
    clearTenant,
    signOut,
    reload,
    refresh,
    changeHousehold,
    mutate,
    revert,
  };
}
