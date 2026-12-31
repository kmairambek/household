export type FileKind = "image" | "video" | "audio" | "pdf" | "text";
export type FileItem = {
  key: string;
  kind: FileKind;
  filename: string;
  mime_type: string;
  size: number;
  created_at: string;
  /** False when the operator of this server switched the antivirus check off. */
  scanned?: boolean;
  /** Deleted for good. Only its name is left. */
  missing?: boolean;
  /** Proof for this one file where a picture cannot send the sign-in. */
  ticket?: string;
};
export type FieldDef = {
  key: string;
  label: string;
  kind:
    | "text"
    | "number"
    | "money"
    | "date"
    | "datetime"
    | "boolean"
    | "choice"
    | "tags"
    | "link"
    | "member"
    | "record"
    | "file";
  required: boolean;
  options: string[];
  /** For `record`: the collection to choose from. */
  type_key?: string | null;
  /** For `number`: the lowest and highest value. */
  min?: number | null;
  max?: number | null;
  /** For `file`: what may be added. Empty means anything. */
  accept?: FileKind[];
  read: string;
  sealed: boolean;
  hidden?: boolean;
};
export type TypeDef = {
  label: string;
  plural: string;
  title_field: string;
  fields: FieldDef[];
  policy: { read: string; write: string; sealed: boolean };
};
export type Component = {
  key: string;
  kind:
    | "table"
    | "cards"
    | "form"
    | "metric"
    | "text"
    | "agenda"
    | "chart"
    | "list"
    | "gallery";
  chart?: {
    type: "bar" | "line" | "area" | "donut" | "progress";
    target?: string | number | null;
    show_values?: boolean;
  } | null;
  rail?: string | null;
  compare?: boolean;
  date_mode?: "date" | "yearly";
  title: string;
  type_key: string | null;
  query_key: string | null;
  fields: string[];
  text: string;
  span: "full" | "half" | "third";
};
export type PageDef = {
  title: string;
  description: string;
  icon?: string | null;
  components: Component[];
  order: number;
  policy?: {
    read: "household" | "adults" | "private";
    write: "household" | "adults" | "private";
    sealed: boolean;
  };
};
export type Repeat = {
  count: number;
  unit: "hour" | "day" | "week" | "month" | "year";
  /** On the household's clock, such as "20:00". */
  time: string | null;
  /** The date in the entry says when it was done last, or when it is due next. */
  date_means: "last" | "next";
  entries: "each" | "newest";
  until_field: string | null;
};
export type ReminderRule = {
  label: string;
  type_key: string;
  date_field: string | null;
  days_before: number;
  schedule: "date" | "relative" | "weekly" | "yearly" | "every";
  every?: Repeat | null;
  offset_days: number;
  weekdays: number[];
  recipients: "self" | "adults" | "household";
  enabled: boolean;
};
export type Resource<T = Record<string, unknown>> = {
  key: string;
  kind: string;
  body: T;
  owner_id: number;
  /** The household version that last changed this item. */
  version?: number;
};
/** Sends one change. `seen` is the version the person was looking at, when a form was open a while. */
export type Mutate = (
  operations: unknown[],
  summary: string,
  seen?: number,
) => Promise<void>;
export type RecordBody = {
  type_key: string;
  data: Record<string, string | number | boolean | string[] | null>;
  visibility: string;
};
export type RecordItem = Resource<RecordBody> & {
  /** Titles of the entries this one points to, by field. */
  titles?: Record<string, string>;
  /** Fields that point to something this person may not see. */
  unseen?: string[];
  /** The files in this entry's fields, by field. */
  files?: Record<string, FileItem[]>;
};
export type Person = {
  key: string;
  name: string;
  role: string;
  is_active: boolean;
};
export type Receipt = {
  can_undo?: boolean;
  id: string;
  version: number;
  summary: string;
  source: string;
  operation_count: number;
  created_at: string;
  undo_of: string | null;
};
export type State = {
  household: {
    id: string;
    name: string;
    version: number;
    cloud_enabled: boolean;
    cloud_records_enabled?: boolean;
    locale?: string;
    timezone?: string;
    currency?: string;
  };
  member: { id: number; name: string; role: string; key?: string };
  members?: Person[];
  resources: Resource[];
  /** What this installation allows for files. */
  files?: { enabled: boolean; max_bytes: number };
  agent: {
    enabled: boolean;
    provider: string;
    model: string;
    cloud: boolean;
    disclosure: string;
    /** This person's own choice; empty follows the household. */
    mode?: string;
    modes?: string[];
    preview?: boolean;
    policy?: ProviderPolicy | null;
  };
};
export type ProviderPolicy = {
  host: string;
  name: string;
  known: boolean;
  training?: string;
  retention_days?: number;
  url?: string;
  checked?: string;
};
/** One request to a provider outside this server, as its sender sees it. */
export type CloudRequest = {
  id: string;
  model: string;
  status: string;
  sends: number;
  sent_at: string | null;
  policy: ProviderPolicy;
  size: number;
  parts: { role: string; text: string }[];
  raw: string;
  answer: string;
};
export type OwnAccount = {
  connected: boolean;
  model: string;
  models: { id: string; label: string }[];
};
export type QueryResult = {
  groups?: {
    key: string;
    label: string;
    value: string | number | null;
    count: number;
  }[];
  previous_value?: string | number | null;
  period_start?: string | null;
  period_end?: string | null;
  series?: { date: string; value: string; count: number }[];
  rows: RecordItem[];
  total: number;
  truncated: boolean;
  value: string | number | null;
};
export type Notice = {
  id: number;
  title: string;
  /** The name of the reminder that led here. */
  label?: string;
  due: string;
  /** What moves a repeating reminder on, for a person who may do it. */
  action?: "done" | "add" | null;
  read: boolean;
  created_at: string;
  link?: string;
  household_id?: string;
  type_key?: string;
  record_key?: string;
  page_key?: string;
};
export type Account = {
  telegram?: {
    linked: boolean;
    username: string;
    notifications_enabled: boolean;
    dm_ready: boolean;
    bot_username: string;
  };
  user: {
    id: number;
    username: string;
    name: string;
    has_password?: boolean;
    /** Runs the server. */ operator?: boolean;
  };
  households: { id: string; name: string; role: string; member_id: number }[];
  active_household_id: string | null;
  config?: InstallationConfig;
  preferences?: {
    locale: string;
    theme_scheme?: "inherit" | "light" | "dark" | "auto";
  };
  deleted_households?: {
    id: string;
    name: string;
    deleted_at: string;
    purge_at: string;
    role: string;
    member_id: number;
  }[];
  resolved_locale?: string;
};
export type HouseholdSettings = {
  name: string;
  cloud_enabled: boolean;
  cloud_records_enabled?: boolean;
  outside_assistants?: boolean;
  ai_provider: string;
  ai_model: string;
  locale?: string;
  timezone?: string;
  currency?: string;
};

export type InstallationConfig = {
  locales: string[];
  default_locale: string;
  default_timezone: string;
  default_currency: string;
  passkeys_enabled: boolean;
  passkey_origins?: string[];
  telegram?: { enabled: boolean; bot_username: string; app_name: string };
};
