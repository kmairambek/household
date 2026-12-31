import { t } from "./i18n";
import { useResolvedTheme } from "./themes";
import { TemplateGallery } from "./components/TemplateGallery";
import { TelegramLink } from "./components/TelegramLink";
import { isTelegram, isTelegramEntry, telegram } from "./telegram";
import { parseRoute, useHouseholdRoute, writeRoute } from "./routing";
import { useTranslation } from "react-i18next";
import { SearchView } from "./components/Search";
import { useHouseholdSession } from "./hooks/useHouseholdSession";
import { useTelegramNavigation } from "./hooks/useTelegramNavigation";
import { RecordEditor } from "./components/RecordEditor";
import { Overview } from "./components/Overview";
import { Appearance } from "./components/Appearance";
import { Reminders } from "./components/Reminders";
import { Activity } from "./components/Activity";
import { Login } from "./components/Login";
import { Assistant } from "./components/Assistant";
import type { AssistantStatus } from "./components/Assistant";
import { HouseholdSettingsView } from "./components/HouseholdSettings";
import { HouseholdOnboarding } from "./components/HouseholdOnboarding";
import { DataView } from "./components/Data";
import { CollectionEditor } from "./components/CollectionEditor";
import { RemovedItems } from "./components/RemovedItems";
import { removalPlan } from "./configuration";
import { PageIcon } from "./icons";
import { PageBlocks } from "./components/PageBlocks";
import { ArrangePage } from "./components/ArrangePage";
import { arranged, shownBlocks, viewOf } from "./personal";
import { Icon, Empty } from "./components/ui";
import { errorText, formatDate } from "./utils";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import {
  Bell,
  Check,
  ChevronRight,
  Home,
  Leaf,
  LogOut,
  Menu,
  Plus,
  ShieldCheck,
  Sparkles,
  Table2,
  X,
} from "lucide-react";
import { api } from "./api";
import type { PageDef, RecordItem, Resource, TypeDef } from "./types";
const AccountSettings = lazy(() =>
  import("./components/AccountSettings").then((module) => ({
    default: module.AccountSettings,
  })),
);
const PageEditor = lazy(() =>
  import("./components/PageEditor").then((module) => ({
    default: module.PageEditor,
  })),
);
const Connections = lazy(() =>
  import("./components/Connections").then((module) => ({
    default: module.Connections,
  })),
);
const Installation = lazy(() =>
  import("./components/Installation").then((module) => ({
    default: module.Installation,
  })),
);

export default function App() {
  useTranslation();
  const route = useHouseholdRoute();
  const view = route.view;
  const [dataType, setDataType] = useState("");
  const [assistant, setAssistant] = useState(
    () => !isTelegram() && window.innerWidth > 1000,
  );
  const [assistantStatus, setAssistantStatus] = useState<AssistantStatus>({
    busy: false,
    unread: false,
  });
  const [pageEditing, setPageEditing] = useState(false);
  const [arranging, setArranging] = useState(false);
  const [mobileNav, setMobileNav] = useState(false);
  const [startEmpty, setStartEmpty] = useState(false);
  const [applyingTemplates, setApplyingTemplates] = useState(false);
  // Where an entry was opened, so closing it leads back there.
  const origin = useRef("data");
  const [editing, setEditing] = useState<{
    type: Resource<TypeDef>;
    record?: RecordItem;
  } | null>(null);
  const {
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
  } = useHouseholdSession(() => {
    setEditing(null);
    setPageEditing(false);
    setArranging(false);
    setDataType("");
    setStartEmpty(false);
    setAssistantStatus({ busy: false, unread: false });
  });
  const theme = state?.resources.find((r) => r.kind === "theme")?.body;
  const resolvedTheme = useResolvedTheme(
    theme,
    account?.preferences?.theme_scheme,
  );
  useEffect(() => {
    window.scrollTo(0, 0);
    setPageEditing(false);
    setArranging(false);
  }, [view, state?.household.id]);
  useEffect(() => {
    setEditing((current) =>
      current?.record && route.view === `record:${current.record.key}`
        ? current
        : null,
    );
  }, [route.path, route.view]);
  useTelegramNavigation({
    view,
    assistant,
    editing: Boolean(editing) || pageEditing || arranging,
    closeEditor: () => {
      setEditing(null);
      setPageEditing(false);
      setArranging(false);
    },
    closeAssistant: () => setAssistant(false),
  });
  useEffect(() => {
    if (toast && isTelegram())
      telegram()?.HapticFeedback?.notificationOccurred("success");
  }, [toast]);
  useEffect(() => {
    if (authenticated) void reload().catch((e) => setError(errorText(e)));
  }, [route.path, authenticated, reload, setError]);
  useEffect(() => {
    if (
      !state ||
      route.householdId !== state.household.id ||
      !view.startsWith("record:")
    )
      return;
    const controller = new AbortController();
    void api<{ record: RecordItem }>(
      `/records/${encodeURIComponent(view.slice(7))}`,
      undefined,
      controller.signal,
    )
      .then(({ record }) => {
        if (controller.signal.aborted) return;
        const type = state.resources.find(
          (r) => r.kind === "type" && r.key === record.body.type_key,
        ) as Resource<TypeDef> | undefined;
        if (type) {
          setEditing({ type, record });
          setDataType(type.key);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [view, state, route.householdId, setError]);
  if (authenticated === null)
    return (
      <div className="loading">
        <Leaf size={32} />
        <p>{error || t("app.opening_your_household")}</p>
      </div>
    );
  if (!authenticated)
    return isTelegramEntry() || isTelegram() ? (
      <TelegramLink
        launchError={error}
        session={telegramLink}
        registration={registration}
        invite={invite}
        onLinked={() => {
          clearTenant();
          setTelegramLink(null);
          setInvite("");
          setAuthenticated(true);
        }}
      />
    ) : (
      <Login
        registration={registration}
        firstVisit={firstVisit}
        config={config}
        invite={invite}
        onDismissInvite={() => setInvite("")}
        onLogin={() => {
          clearTenant();
          setInvite("");
          setAuthenticated(true);
        }}
      />
    );
  if (authenticated && account && (!account.active_household_id || invite))
    return (
      <HouseholdOnboarding
        account={account}
        invite={invite}
        onChange={changeHousehold}
        onDismissInvite={() => setInvite("")}
        onSignOut={async () => {
          await api("/auth/logout", {});
          signOut();
        }}
      />
    );
  if (!state || (route.householdId && route.householdId !== state.household.id))
    return (
      <div className="loading">
        <Leaf size={32} />
        <p>{error || t("app.getting_things_ready")}</p>
      </div>
    );
  const types = state.resources.filter(
    (r) => r.kind === "type",
  ) as Resource<TypeDef>[];
  const pages = (
    state.resources.filter((r) => r.kind === "page") as Resource<PageDef>[]
  ).sort((a, b) => a.body.order - b.body.order);
  const homePage = pages.find((p) => p.key === "home");
  const spacePages = pages.filter((p) => p.key !== "home");
  const page =
    view === "home" ? homePage : pages.find((p) => `page:${p.key}` === view);
  const blocks = page ? arranged(page, viewOf(state, page.key)) : [];
  const personal = Boolean(page && viewOf(state, page.key));
  const shaping = pageEditing || arranging;
  const tabName =
    (view.startsWith("record:")
      ? editing?.record
        ? String(
            editing.record.body.data[editing.type.body.title_field] ??
              editing.type.body.label,
          )
        : t("app.your_data")
      : undefined) ??
    page?.body.title ??
    {
      home: t("app.overview"),
      data: t("app.your_data"),
      activity: t("app.activity"),
      reminders: t("app.reminders"),
      settings: t("app.appearance"),
      household: t("app.household"),
      account: t("app.your_account"),
      connections: t("app.connections"),
      installation: t("installation.title"),
      search: t("app.search"),
      templates: t("templates.title"),
      spaces: t("telegram.spaces"),
      more: t("telegram.more"),
      removed: t("removed.title"),
      new_collection: t("collection.new"),
      new_page: t("page.new"),
    }[view] ??
    t("app.overview");
  const canConfigure = ["owner", "adult"].includes(state.member.role);
  const navigate = (next: string) => {
    writeRoute(state.household.id, next);
    setEditing(null);
    setMobileNav(false);
  };
  const editRecord = (type: Resource<TypeDef>, record?: RecordItem) => {
    setEditing({ type, record });
    setDataType(type.key);
    if (record) {
      if (!view.startsWith("record:")) origin.current = view;
      writeRoute(state.household.id, `record:${record.key}`);
    }
  };
  const closeEditor = (next: typeof editing) => {
    setEditing(next);
    if (!next && view.startsWith("record:")) navigate(origin.current);
  };
  const headerAction =
    types.length > 0 && state.member.role !== "viewer" ? (
      <button
        className="button secondary"
        onClick={() =>
          setEditing({
            type: types.find((type) => type.key === dataType) || types[0],
          })
        }
      >
        <Plus size={16} /> {t("app.add_a_record")}
      </button>
    ) : null;

  return (
    <div
      className={`app ${assistant ? "with-assistant" : ""} ${isTelegram() ? "telegram-app" : ""}`}
      data-theme={resolvedTheme.scheme}
      style={resolvedTheme.style}
      data-density={theme?.density ?? "comfortable"}
      data-accent={theme?.accent ?? "teal"}
    >
      {mobileNav && (
        <button
          className="nav-scrim"
          aria-label={t("app.close_navigation")}
          onClick={() => setMobileNav(false)}
        />
      )}
      <aside className={`sidebar ${mobileNav ? "open" : ""}`}>
        <a
          className="brand"
          href="#"
          onClick={(e) => {
            e.preventDefault();
            navigate("home");
          }}
        >
          <span className="brand-symbol">
            <Leaf size={22} />
          </span>{" "}
          household<span className="brand-dot">.</span>
        </a>
        <button
          className="household-switch"
          onClick={() => navigate("household")}
          aria-label={t("app.manage_or_switch_household")}
        >
          <Icon>
            <Home size={18} />
          </Icon>
          <div>
            <strong>{state.household.name}</strong>
            <small>
              {account && account.households.length > 1
                ? t("app.households_count", {
                    count: account.households.length,
                  })
                : t("app.manage_your_household")}
            </small>
          </div>
          <ChevronRight size={16} />
        </button>
        <div className="nav-label">{t("app.your_household")}</div>
        <nav aria-label={t("app.main_navigation")}>
          {[
            { key: "home", name: t("app.overview"), icon: Home },
            { key: "reminders", name: t("app.reminders"), icon: Bell },
          ].map(({ key, name, icon: NavIcon }) => (
            <button
              key={key}
              className={view === key ? "active" : ""}
              onClick={() => navigate(key)}
            >
              <NavIcon size={18} />
              {name}
              {key === "reminders" &&
                notices.filter((n) => !n.read).length > 0 && (
                  <span className="nav-count">
                    {notices.filter((n) => !n.read).length}
                  </span>
                )}
            </button>
          ))}
          <div className="nav-label spaces-label">
            {t("app.your_spaces")}
            <span>{spacePages.length}</span>
          </div>
          {spacePages.map((p) => (
            <button
              key={p.key}
              className={view === `page:${p.key}` ? "active" : ""}
              onClick={() => navigate(`page:${p.key}`)}
            >
              <PageIcon name={p.body.icon} />
              {p.body.title}
            </button>
          ))}
          {spacePages.length === 0 && (
            <p className="nav-empty">{t("app.your_spaces_will_appear_here")}</p>
          )}
          {canConfigure && (
            <button
              className={view === "new_page" ? "active" : ""}
              onClick={() => navigate("new_page")}
            >
              <Plus size={18} />
              {t("page.new")}
            </button>
          )}
          <div className="nav-divider" />
          <button
            className={
              [
                "more",
                "data",
                "activity",
                "household",
                "connections",
                "search",
                "account",
                "templates",
                "settings",
                "removed",
                "new_collection",
                "installation",
              ].includes(view)
                ? "active"
                : ""
            }
            onClick={() => navigate("more")}
          >
            <Menu size={18} />
            {t("telegram.more")}
          </button>
        </nav>
        <div className="sidebar-bottom">
          <div className="privacy-note">
            <ShieldCheck size={17} />
            <div>
              <strong>{t("app.a_home_for_your_data")}</strong>
              <small>{t("app.private_by_default_yours_to_shape")}</small>
            </div>
          </div>
          <div className="profile">
            <span className="avatar">{state.member.name[0].toUpperCase()}</span>
            <div>
              <strong>{state.member.name}</strong>
              <small>{t(`roles.${state.member.role}`)}</small>
            </div>
            <button
              className="icon-button"
              aria-label={t("app.sign_out")}
              onClick={async () => {
                try {
                  if (navigator.onLine !== false) await api("/auth/logout", {});
                  signOut();
                } catch (e) {
                  setError(errorText(e));
                }
              }}
            >
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-menu"
              aria-label={t("app.open_navigation")}
              onClick={() => setMobileNav(true)}
            >
              <Menu size={20} />
            </button>
            <Home size={15} />
            <span>{state.household.name}</span>
            <ChevronRight size={14} />
            <strong>{tabName}</strong>
          </div>
          <button
            aria-label={t("app.household_assistant")}
            aria-expanded={assistant}
            aria-controls="household-assistant"
            className={`assistant-toggle ${assistant ? "selected" : ""}`}
            onClick={() => setAssistant(!assistant)}
          >
            <Sparkles size={16} />
            <span>
              {assistantStatus.busy
                ? t("app.ai_working")
                : assistantStatus.unread
                  ? t("app.reply_ready")
                  : t("app.household_assistant")}
            </span>
            {(assistantStatus.busy || assistantStatus.unread) && (
              <i
                className={`assistant-status-dot ${assistantStatus.busy ? "working" : ""}`}
                aria-hidden="true"
              />
            )}
          </button>
        </header>
        <main
          key={`${state.household.id}:${state.member.id}:${state.member.role}`}
          className="main-content"
        >
          {offlineAt && (
            <div className="offline-banner" role="status">
              {t("app.offline", {
                date: formatDate(
                  new Date(offlineAt).toISOString(),
                  state.household,
                  true,
                ),
              })}
            </div>
          )}
          {error && (
            <div className="error" role="alert">
              {error}
              <button
                className="icon-button"
                aria-label={t("app.dismiss_error")}
                onClick={() => setError("")}
              >
                <X size={16} />
              </button>
            </div>
          )}
          {account?.user.has_password === false && view !== "account" && (
            <div className="password-banner">
              <p>{t("telegram.password_later")}</p>
              <button
                className="button secondary"
                onClick={() => navigate("account")}
              >
                {t("telegram.set_password")}
              </button>
            </div>
          )}
          <div className="page-heading">
            <div>
              <div className="eyebrow">
                {view === "home"
                  ? t("app.a_little_more_room_for_life")
                  : t("app.your_household_your_way")}
              </div>
              <h1>
                {page?.body.title ??
                  (view === "home"
                    ? t("app.welcome_home_value", {
                        value1: state.member.name.split(" ")[0],
                      })
                    : tabName)}
              </h1>
              <p>
                {page?.body.description ??
                  (view === "home"
                    ? t(
                        "app.everything_you_need_in_a_space_that_grows_with_you",
                      )
                    : view === "data"
                      ? t("app.the_things_your_household_keeps_track_of")
                      : view === "activity"
                        ? t(
                            "app.every_change_has_a_history_every_recent_change_has_a_way_b",
                          )
                        : view === "reminders"
                          ? t(
                              "app.a_gentle_heads_up_for_the_things_that_matter",
                            )
                          : view === "household"
                            ? t(
                                "app.a_shared_home_with_a_place_for_every_person",
                              )
                            : view === "connections"
                              ? t(
                                  "app.connect_intelligence_apps_and_the_outside_world",
                                )
                              : view === "account"
                                ? t(
                                    "app.your_sign_ins_and_security_across_every_device",
                                  )
                                : ({
                                    new_page: t("page.new_detail"),
                                    new_collection: t("collection.fields_help"),
                                    removed: t("removed.detail"),
                                    installation: t("installation.detail"),
                                  }[view] ??
                                  t("app.make_this_space_feel_like_home")))}
              </p>
            </div>
            {!shaping && (view === "home" || view === "data")
              ? headerAction
              : null}
            {page &&
              page.body.components.length > 0 &&
              !shaping &&
              !offlineAt && (
                <button
                  className="button secondary"
                  onClick={() => setArranging(true)}
                >
                  {t("view.open")}
                </button>
              )}
            {canConfigure && (view === "home" || page) && !shaping && (
              <button
                className="button secondary"
                onClick={() => setPageEditing(true)}
              >
                {t("editor.edit_page")}
              </button>
            )}
          </div>
          {pageEditing && canConfigure && (view === "home" || page) && (
            <Suspense fallback={<p>{t("app.opening_your_household")}</p>}>
              <PageEditor
                key={`${state.household.id}:${page?.key ?? "home"}`}
                pageKey={page?.key ?? "home"}
                page={page}
                state={state}
                onClose={() => setPageEditing(false)}
                onSaved={refresh}
                onAsk={() => {
                  setPageEditing(false);
                  setAssistant(true);
                }}
                onRemove={async () => {
                  if (!page) return;
                  await mutate(
                    removalPlan(state, "page", page.key).operations,
                    t("remove.done", { name: page.body.title }),
                  );
                  navigate("home");
                }}
              />
            </Suspense>
          )}
          {view === "new_page" && canConfigure && (
            <Suspense fallback={<p>{t("data.loading")}</p>}>
              <PageEditor
                key={state.household.id}
                state={state}
                onClose={() => {
                  if (parseRoute().view === "new_page") navigate("spaces");
                }}
                onSaved={async (key) => {
                  await refresh();
                  navigate(`page:${key}`);
                }}
                onAsk={() => setAssistant(true)}
              />
            </Suspense>
          )}
          {view === "new_collection" && canConfigure && (
            <CollectionEditor
              key={state.household.id}
              state={state}
              mutate={mutate}
              onClose={() => navigate("data")}
              onSaved={(typeKey, pageKey) => {
                setDataType(typeKey);
                navigate(pageKey ? `page:${pageKey}` : "data");
              }}
            />
          )}
          {view === "removed" && <RemovedItems state={state} mutate={mutate} />}
          {!pageEditing &&
            (view === "templates" ||
              (view === "home" &&
                !homePage &&
                !types.length &&
                !startEmpty &&
                canConfigure) ||
              (view === "home" && applyingTemplates)) && (
              <TemplateGallery
                key={state.household.id}
                state={state}
                onboarding={!types.length}
                onApplying={setApplyingTemplates}
                onEmpty={() => {
                  setStartEmpty(true);
                  navigate("home");
                }}
                onApplied={async (result) => {
                  const path = window.location.pathname;
                  await refresh();
                  if (window.location.pathname !== path) return;
                  navigate(
                    result.page_keys[0]
                      ? `page:${result.page_keys[0]}`
                      : "home",
                  );
                }}
              />
            )}
          {!pageEditing &&
            view === "home" &&
            !homePage &&
            !applyingTemplates &&
            (types.length > 0 || startEmpty || !canConfigure) && (
              <Overview
                pages={spacePages}
                types={types}
                notices={notices}
                canConfigure={canConfigure}
                navigate={navigate}
                setAssistant={setAssistant}
              />
            )}
          {arranging && page && (
            <ArrangePage
              key={`${state.household.id}:${page.key}`}
              page={page}
              state={state}
              mutate={mutate}
              onClose={() => setArranging(false)}
            />
          )}
          {personal && !shaping && (
            <p className="subtle view-note">
              {t("view.note", {
                hidden: blocks.filter((b) => b.hidden).length,
              })}
            </p>
          )}
          {!shaping && page && (
            <PageBlocks
              key={page.key}
              components={shownBlocks(blocks)}
              state={state}
              onEdit={editRecord}
              onSaved={mutate}
            />
          )}
          {view.startsWith("page:") && !page && (
            <Empty
              title={t("app.this_space_is_no_longer_available")}
              detail={t(
                "app.it_may_have_been_undone_your_other_spaces_are_in_the_sideb",
              )}
            />
          )}
          {(view === "data" || view.startsWith("record:")) && (
            <DataView
              state={state}
              types={types}
              selectedType={dataType}
              onSelectType={setDataType}
              onEdit={editRecord}
              mutate={mutate}
              refresh={refresh}
              onNewCollection={
                canConfigure && !offlineAt
                  ? () => navigate("new_collection")
                  : undefined
              }
            />
          )}
          {view === "search" && (
            <SearchView state={state} onEdit={editRecord} />
          )}
          {view === "spaces" && (
            <section className="space-grid">
              {spacePages.map((item) => (
                <button
                  className="space-card"
                  key={item.key}
                  onClick={() => navigate(`page:${item.key}`)}
                >
                  <PageIcon name={item.body.icon} size={23} />
                  <h2>{item.body.title}</h2>
                  <p>{item.body.description}</p>
                </button>
              ))}
              {canConfigure && (
                <button
                  className="space-card"
                  onClick={() => navigate("new_page")}
                >
                  <Plus size={23} />
                  <h2>{t("page.new")}</h2>
                  <p>{t("page.new_detail")}</p>
                </button>
              )}
              <button
                className="space-card"
                onClick={() => navigate("templates")}
              >
                <Plus size={23} />
                <h2>{t("templates.title")}</h2>
                <p>{t("templates.detail")}</p>
              </button>
            </section>
          )}
          {view === "more" && (
            <section className="mobile-shortcuts">
              {[
                ["data", t("app.your_data")],
                ["search", t("app.search")],
                ["activity", t("app.activity")],
                ...(state.member.role === "viewer"
                  ? []
                  : [["removed", t("removed.title")]]),
                ["templates", t("templates.title")],
                ["household", t("app.household")],
                ["account", t("app.your_account")],
                ["connections", t("app.connections")],
                ["settings", t("app.appearance")],
                ...(account?.user.operator
                  ? [["installation", t("installation.title")]]
                  : []),
              ].map(([key, label]) => (
                <button
                  className="household-choice"
                  key={key}
                  onClick={() => navigate(key)}
                >
                  {label}
                  <ChevronRight size={18} />
                </button>
              ))}
            </section>
          )}
          {view === "activity" && (
            <Activity
              history={history}
              state={state}
              busy={busy}
              revert={revert}
            />
          )}
          {view === "reminders" && (
            <Reminders
              notices={notices}
              state={state}
              refresh={refresh}
              setError={setError}
              navigate={navigate}
              mutate={mutate}
              notify={setToast}
              onAdd={(key) => {
                const type = types.find((item) => item.key === key);
                if (type) setEditing({ type });
              }}
            />
          )}
          {view === "household" && (
            <HouseholdSettingsView
              key={state.household.id}
              state={state}
              account={account}
              onReload={reload}
              onHouseholdChange={changeHousehold}
            />
          )}
          {view === "connections" && (
            <Suspense fallback={<p>{t("data.loading")}</p>}>
              <Connections
                key={state.household.id}
                state={state}
                onReload={reload}
              />
            </Suspense>
          )}
          {view === "installation" && (
            <Suspense fallback={<p>{t("data.loading")}</p>}>
              <Installation state={state} />
            </Suspense>
          )}
          {view === "account" && (
            <Suspense fallback={<p>{t("data.loading")}</p>}>
              <AccountSettings
                account={account}
                onSignOut={signOut}
                reload={reload}
                onChange={changeHousehold}
              />
            </Suspense>
          )}
          {view === "settings" && (
            <Appearance
              state={state}
              theme={theme}
              canConfigure={canConfigure}
              mutate={mutate}
              setError={setError}
              account={account}
              reload={reload}
            />
          )}
        </main>
      </div>
      {isTelegram() && (
        <nav className="telegram-tabs" aria-label={t("telegram.navigation")}>
          {[
            { key: "home", label: t("telegram.home"), icon: Home },
            { key: "spaces", label: t("telegram.spaces"), icon: Table2 },
            {
              key: "assistant",
              label: t("telegram.assistant"),
              icon: Sparkles,
            },
            { key: "reminders", label: t("app.reminders"), icon: Bell },
            { key: "more", label: t("telegram.more"), icon: Menu },
          ].map(({ key, label, icon: TabIcon }) => (
            <button
              key={key}
              aria-current={
                (
                  key === "assistant"
                    ? assistant
                    : !assistant &&
                      (view === key ||
                        (key === "spaces" && view.startsWith("page:")))
                )
                  ? "page"
                  : undefined
              }
              onClick={() => {
                if (key === "assistant") setAssistant(true);
                else {
                  setAssistant(false);
                  navigate(key);
                }
              }}
            >
              <TabIcon size={19} />
              <span>{label}</span>
              {key === "assistant" &&
                (assistantStatus.busy || assistantStatus.unread) && (
                  <i className="tiny-dot" />
                )}
            </button>
          ))}
        </nav>
      )}
      <Assistant
        key={`${state.household.id}:${state.member.id}:${state.member.role}`}
        state={
          offlineAt
            ? { ...state, agent: { ...state.agent, enabled: false } }
            : state
        }
        open={assistant}
        currentPageKey={
          page?.key ?? (view === "home" && canConfigure ? "home" : null)
        }
        onStatus={setAssistantStatus}
        close={() => setAssistant(false)}
        onChanged={refresh}
        onError={setError}
      />
      {!assistant && !isTelegram() && (
        <button
          className="mobile-assistant-launcher"
          aria-label={
            assistantStatus.busy
              ? t("app.open_assistant_ai_working")
              : assistantStatus.unread
                ? t("app.open_assistant_reply_ready")
                : t("app.open_household_assistant")
          }
          aria-controls="household-assistant"
          aria-expanded={false}
          onClick={() => setAssistant(true)}
        >
          <Sparkles size={18} />
          <span>
            {assistantStatus.busy
              ? t("app.ai_working")
              : assistantStatus.unread
                ? t("app.reply_ready")
                : t("app.ask_your_household")}
          </span>
          {(assistantStatus.busy || assistantStatus.unread) && (
            <i
              className={`assistant-status-dot ${assistantStatus.busy ? "working" : ""}`}
              aria-hidden="true"
            />
          )}
        </button>
      )}
      {toast && (
        <div className="toast" role="status">
          <Check size={17} />
          {toast}
        </div>
      )}
      {editing && (
        <RecordEditor
          key={`${editing.type.key}:${editing.record?.key || "new"}`}
          editing={editing}
          setEditing={closeEditor}
          types={types}
          state={state}
          mutate={mutate}
          refresh={refresh}
        />
      )}
    </div>
  );
}
