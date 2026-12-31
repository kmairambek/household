import { t } from "../i18n";
import {
  ArrowRight,
  Bell,
  Check,
  Database,
  Home,
  Leaf,
  Plus,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Icon, Stat } from "./ui";
import { PageIcon } from "../icons";
import type { PageDef, TypeDef, Resource, Notice } from "../types";
export function Overview({
  pages,
  types,
  notices,
  canConfigure,
  navigate,
  setAssistant,
}: {
  pages: Resource<PageDef>[];
  types: Resource<TypeDef>[];
  notices: Notice[];
  canConfigure: boolean;
  navigate: (view: string) => void;
  setAssistant: (open: boolean) => void;
}) {
  return (
    <>
      <section className="welcome-card">
        <div className="welcome-copy">
          <span className="pill">
            <span className="tiny-dot" /> {t("overview.made_for_your_everyday")}
          </span>
          <h2>
            {t("overview.a_household_as_unique")}
            <br />
            {t("overview.as_the_people_in_it")}
          </h2>
          <p>
            {t(
              "overview.from_little_routines_to_big_plans_create_a_place_for_what_",
            )}
          </p>
          <button className="button primary" onClick={() => setAssistant(true)}>
            <Sparkles size={16} /> {t("overview.shape_your_space")}{" "}
            <ArrowRight size={16} />
          </button>
        </div>
        <div className="home-art" aria-hidden="true">
          <div className="art-orbit one" />
          <div className="art-orbit two" />
          <div className="art-house">
            <div className="roof" />
            <div className="house-body">
              <div className="window w1" />
              <div className="window w2" />
              <div className="door" />
            </div>
            <div className="art-plant">
              <Leaf size={48} />
            </div>
          </div>
          <span className="art-tag tag-one">
            <Check size={14} /> {t("overview.a_little_more_organised")}
          </span>
          <span className="art-tag tag-two">
            <Leaf size={14} /> {t("overview.a_little_more_you")}
          </span>
        </div>
      </section>
      <div className="stat-grid">
        <Stat
          label={t("overview.your_spaces")}
          value={pages.length}
          note={t("overview.built_around_your_life")}
          icon={<Home size={19} />}
        />
        <Stat
          label={t("overview.things_you_track")}
          value={types.length}
          note={t("overview.flexible_collections")}
          icon={<Database size={19} />}
        />
        <Stat
          label={t("app.reminders")}
          value={notices.filter((n) => !n.read).length}
          note={t("overview.ready_when_you_need_them")}
          icon={<Bell size={19} />}
        />
      </div>
      <div className="section-heading">
        <h2>{t("overview.your_spaces")}</h2>
        <span>
          {pages.length
            ? t("overview.a_place_for_everything")
            : t("overview.a_blank_canvas_full_of_possibilities")}
        </span>
      </div>
      {pages.length > 0 ? (
        <div className="space-grid">
          {pages.map((p) => (
            <button
              className="space-card"
              key={p.key}
              onClick={() => navigate(`page:${p.key}`)}
            >
              <Icon>
                <PageIcon name={p.body.icon} size={23} />
              </Icon>
              <h3>{p.body.title}</h3>
              <p>
                {p.body.description ||
                  t("overview.your_own_space_ready_to_use")}
              </p>
              <span>
                {t("overview.open_space")}
                <ArrowRight size={16} />
              </span>
            </button>
          ))}
        </div>
      ) : (
        <section className="empty-spaces">
          <Icon>
            <Plus size={24} />
          </Icon>
          <h3>{t("overview.start_with_something_that_matters")}</h3>
          <p>{t("overview.ask_the_assistant_or_choose_a_template")}</p>
          {canConfigure && (
            <div className="button-row">
              <button
                className="button primary"
                onClick={() => navigate("new_collection")}
              >
                <Plus size={16} />
                {t("collection.new")}
              </button>
              <button
                className="button secondary"
                onClick={() => navigate("templates")}
              >
                {t("templates.title")}
                <ArrowRight size={16} />
              </button>
            </div>
          )}
        </section>
      )}
      <div className="bottom-note">
        <ShieldCheck size={16} />
        <span>
          {t(
            "overview.changes_stay_inside_your_household_your_activity_history_k",
          )}
        </span>
      </div>
    </>
  );
}
