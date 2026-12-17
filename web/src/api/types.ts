// Shapes of server.py's JSON answers. Contract: web/API.md (keep both in step).

export type View = "shared" | "mine";
export type Mode = "fake" | "snowflake";
export type Source = "fake" | "objects" | "direct";
export type Severity = "Critical" | "High" | "Medium" | "Low";
export type Tone = "info" | "warn" | "bad";

/** Kinds of users, roles and objects; the last five are combined graph boxes. */
export type NodeKind =
  | "user" | "functional" | "technical" | "group" | "database_role" | "admin" | "object"
  | "schema_group" | "database_group" | "type_group" | "fold" | "lane_group";

/** Privilege class (a.priv_class), used for arrows and badges. */
export type PrivClass = "read" | "write" | "own" | "use" | "manage" | "admin";
export type EdgeCls = "inherit" | "inherit_db" | "late" | "join" | PrivClass; // join: a table a write only joined or filtered on // late: a lineage copy whose source was loaded after its target
export type Mark = "disabled" | "sensitive" | "bad" | "stack"; // stack: people with the same lines in one box

/** Privileges tabs, in this order. */
export type TabKey =
  | "account" | "granted" | "database_roles" | "usage" | "warehouses"
  | "execute" | "read" | "write" | "own" | "manage" | "all";

export type UserStatus = "active" | "dormant" | "never" | "disabled";
export type Page = "home" | "access" | "user" | "role" | "object" | "tablelineage" | "collineage" | "check" | "graph" | "see" | "compare" | "request" | "sensitive" | "flow" | "rules" | "review" | "whatif" | "usage" | "objuse" | "waste" | "activity" | "changes";

/** Node ids from start to end: user/role ... grant holder, then the object when there is one. */
export type Path = string[];

export interface Refs {
  kinds: Record<string, NodeKind>;
  types: Record<string, string>;
  labels: Record<string, string>;
  sensitive: string[];
  disabled: string[];
}

export interface RuleHit {
  num: string;
  severity: Severity;
  title: string;
}

export interface LinkTo {
  label: string;
  page: Page;
  params: Record<string, string>;
}

/** One line of the risk strip (server.subject_risks / object_risks), worst first. */
export interface RiskItem {
  severity: "bad" | "warn";
  text: string;
  n: number;
  link: LinkTo;
  table: { cols: string[]; rows: string[][]; total: number } | null; // opens under the line (first rows; link: all)
}

export interface Banner {
  tone: Tone;
  title: string;
  lines: string[];
  links?: LinkTo[];
}

export interface ApiError {
  detail: "not_found" | "mine_not_loaded" | "shared_unreadable" | "shared_only" | "bad_param" | string;
  message: string;
}

// ---------- graph ----------

export type NodeAction =
  | { kind: "page"; page: Page; params: Record<string, string> }
  | { kind: "expand"; group: string }
  | { kind: "drill"; schema: string }
  | { kind: "otype"; otype: string }
  | { kind: "full" };

export interface Lane {
  index: number;
  label: string;
  depth: number | null;
}

export interface GraphNode {
  id: string;
  name: string;
  label: string;
  sub: string | null;
  kind: NodeKind;
  raw_kind: string | null;
  type: string | null;
  db: string | null;
  schema: string | null;
  lane: number;
  depth: number | null;
  badge: string;
  tip: string;
  marks: Mark[];
  rules: RuleHit[];
  action: NodeAction | null;
  group: string | null; // id in Graph.groups when this is a combined box
  classes?: PrivClass[] | null; // roles: what their own grants allow (counts on a folded box)
  fresh?: Fresh | null; // lineage: when it was last loaded
  dots?: number[]; // column lineage: the ticked columns (1, 2, ...) that flow through it
  dots_total?: number; // column lineage: how many columns are ticked in all
  pick?: boolean; // column lineage page: one of the picked tables (drawn as the main one)
  shared?: number; // column lineage page: how many picked tables have it in their lineage (2 or more)
  active?: Active | null; // lineage: read in the last USE_DAYS days (a.active)
  pattern?: PatternPill | null; // lineage: the worst of its files' or writes' usual patterns (a.pattern_pill)
  off?: boolean; // lineage act= filter: this box does not match (drawn faded, kept so chains stay whole)
  run?: boolean; // lineage runs=1: a procedure or task drawn as a box between a copy's source and target
}

/** access.active: read in the last USE_DAYS (180) days; unknown: no use read. */
export type Active = { state: "active" | "inactive" | "unknown"; last: string | null; text: string };
/** access.pattern_pill: the worst usual pattern of an object's files or writes. */
export type PatternPill = { state: "ok" | "warn" | "bad"; text: string; label: string };
/** One day of a learned pattern (access.learn): ok, off (not expected), missed, late, shifted (earlier), volume, failed. */
export type StripDay = { day: string; state: "ok" | "off" | "missed" | "late" | "shifted" | "volume" | "failed"; n: number; bad: number; rows: number | null; first: number | null };
/** access.learn: the usual cadence, hours and volume of a daily series, and what is off in the last 7 days. */
export interface FilePattern {
  label: string; unit: string; cadence: "hourly" | "daily" | "weekdays" | "irregular"; hours: number[]; first_hour: number | null;
  per_day: number; rows: number | null; days: number; flags: { kind: string; n: number; text: string }[]; strip: StripDay[];
  state: "ok" | "warn" | "bad"; text: string;
}
/** One Files row (TBL_ACCESS_FILES via access.files_of): counts per UTC day, never file names. */
export interface FileRow {
  day: string; object: string; kind: string | null; source: string; action: string; // source: REGISTRATION, COPY, DIRECTORY, PIPE
  target: string | null; via: string | null; files: number; bytes: number; rows: number | null; last: string | null;
  hours: Record<string, number>; danger: boolean; // danger: files that failed to arrive
}
/** server.files_card: an object's Files rows, usual patterns and totals; null when no Files row names it. */
export interface FilesCard {
  rows: FileRow[]; total: number; patterns: FilePattern[]; pill: PatternPill | null; days: number; note: string | null; source: string | null;
  totals: { source: string; action: string; target: string | null; via: string | null; files: number; bytes: number; rows: number; days: number; last: string; danger: boolean }[];
}
/** access.changed_by: who wrote or changed an object, per procedure, task or direct (ACCESS_HISTORY OBJECTS_MODIFIED). */
export interface ChangedBy {
  kind: "procedure" | "task" | "direct"; name: string | null; task: string | null; types: [string, number][]; ops: [string, number][];
  hours: number[]; queries: number; days: number; per_day: number; last: string; rows: { inserted: number; updated: number; deleted: number };
  seconds: number; roles: string[]; warehouses: string[]; users: string[]; session: number | null; session_sql: string | null;
}
/** access.run_objects: what a procedure or task read and wrote. */
export type RunObject = { object: string; action: "READ" | "WRITE" | "DDL"; types: string[]; queries: number; days: number; last: string };
/** access.file_commands: LIST / REMOVE / PUT / GET / UNLOAD on a stage (QUERY_HISTORY); danger: REMOVE deletes files. */
export type FileCmd = { command: string; queries: number; days: number; last: string; users: string[]; roles: string[]; daily: number[]; danger: boolean };
/** access.via_of: who ran the copies on a lineage line. */
export type Via = { kind: "procedure" | "task" | "direct"; name: string | null; task: string | null; queries: number; days: number; per_day: number; last: string; rows: number | null };
/** A stage or pipe link (server.object_extra): STAGE_LOCATION stage -> external table, PIPE_SOURCE stage -> pipe, PIPE_TARGET pipe -> table. */
export type FileLink = { source: string; target: string; how: "STAGE_LOCATION" | "PIPE_SOURCE" | "PIPE_TARGET"; text: string };

/** access.freshness: how long ago an object was last loaded (none: no load seen in the lineage window). */
export type Fresh = { age: "current" | "recent" | "stale" | "old" | "none" | "files"; last: string | null; days: number | null }; // files: external table or stage

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  cls: EdgeCls;
  privs: string[];
  count: number | null;
  back: boolean;
  rules: RuleHit[];
  has: string[] | null;
  lacks: string[] | null;
  tip?: string; // its own hover text (a lineage hop), instead of the grant sentence
  ks?: number[]; // column lineage: the ticked columns on this line (one: drawn in its colour)
  age?: string | null; // lineage: when the hop last ran (current, recent, stale, old)
  freq?: string | null; // lineage copy: how often it runs (several an hour, hourly, daily, weekly, rarely, once, older)
  color?: string | null; // a token the page colours this line with (colour by last seen / how often)
  loop?: boolean; // lineage: this line closes a cycle
  link?: FileLink["how"] | null; // lineage: a stage or pipe link (a defined line with its own words)
  via?: Via[]; // lineage copy: who ran it (procedure, task or direct)
  runs?: string[]; // lineage copy: "via procedure X: n runs/day, last ..., rows" for procedures and tasks
}

export interface GraphGroup {
  kind: NodeKind;
  label: string;
  noun: string;
  count: number;
  sensitive: number;
  findings: number;
  classes: PrivClass[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated: number;
  drill: NodeAction | null;
  lazy?: boolean; // nodes and edges left out: GET graph with the graph's src plus group=<box id> answers this box in full
  ids?: string[] | null; // a lazy folded role lane ("lane:<i>"): its role names, so other boxes' lines can end at it
}

/** Who has access to a focused database, schema or object (the Object page's Who tab counts). */
export interface FocusAccess { type: string; people: number; roles: number; levels: { level: string; word: string; n: number }[] }

export interface Graph {
  title: string;
  header: string;
  level: "object" | "schema" | "database" | "type" | "summary" | "lineage"; // lineage: object boxes coloured by type
  note: string | null;
  full: boolean;
  selected: string | null;
  lanes: Lane[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  groups: Record<string, GraphGroup>;
  src?: Record<string, string> | null; // graph endpoint params of this graph when its boxes are lazy
  focus?: { id: string; label: string; access?: FocusAccess | null } | null; // focus=<box>: only the lines through it are drawn
  legend: { kinds: NodeKind[]; edges: EdgeCls[]; marks: Mark[]; rules: boolean; back?: boolean }; // back: a dotted "also deeper" line is drawn
}

// ---------- frame ----------

export interface RunInfo {
  run_id: string;
  finished_at: string;
  when: string;
  old: boolean;
  at?: number | null; // finished, epoch seconds: the top bar ages it itself
}

export interface Note {
  key: string;
  title: string;
  meaning: string;
  fix: string | null; // the grant or step that removes the gap
  raw: string;
}

export interface MineState {
  loaded: boolean;
  user: string | null;
  loaded_at: string | null;
  expires_at: string | null;
  notes?: Note[];
}

/** GET /api/progress: the lines of the read from Snowflake running now (none when idle). */
export interface Progress {
  running: boolean;
  view: "shared" | "mine" | null;
  lines: { t: number; text: string }[];
  /** The last refresh (Rebuild snapshot / Read Snowflake again) run in the background, null before any. */
  job?: { id: number; what: string; state: "running" | "done" | "failed"; ok: boolean | null; message: string | null } | null;
}

export interface RuleInfo {
  num: string;
  title: string;
  why: string;
  severity: Severity; // the rule's; some findings of rules 5 and 9 are Critical (critical: when)
  critical?: string | null;
  low?: string | null; // some findings of rules 17 and 23 are Low: when
  area: string;
  spot: string;
  meaning: string;
  fix: string;
}

export interface KindStyle {
  bg: string;
  border: string;
  text: string;
  radius: string;
  dash: string;
}

/** One theme of ui.TOKENS: colour strings plus the node styles per kind. */
export type ThemeTokens = Record<string, string> & { kind: Record<string, KindStyle> };

export interface Meta {
  data_id?: string; // which account and source: what the browser keeps stays with it
  mode: Mode;
  source: Source;
  where: string;
  fetched_at: string | null;
  fetched_ts?: number | null; // when this server read it from Snowflake (a .cache/ copy keeps its time), epoch seconds
  view: View;
  loaded: boolean;
  run: RunInfo | null;
  sources: Record<string, string>;
  notes: Note[];
  mine: MineState;
  mine_available: boolean; // false inside Snowflake (owner's rights)
  mine_note?: string | null; // why My access is off here (server.mine_off), else null
  cache_hours: number; // hours a copy stays in .cache/ (0: memory only, as inside Snowflake)
  inside?: boolean; // Streamlit in Snowflake: reads run with the app owner's role
  csv?: boolean; // false: CSV=0 on the server, every CSV button hidden
  /** DuckDB copy of the data shown (cache.sql_info): file + schema, or why there is none */
  sql_copy?: { on: boolean; path: string; schema: string | null; note: string | null; written_at: string | null };
  error?: { detail: string; message: string }; // shared_not_loaded: SOURCE=direct reads only on a click
  pages: { key: Page; label: string; group: "home" | "access" | "ask" | "risk" | "govern" }[];
  default_user: string | null; // My access: the signed-in user; shared: none, the pages ask for a pick
  rule_sev?: Partial<Record<Severity, Record<string, number>>>; // findings per severity, then rule (rules 5 and 9 can be in two): print header, Rules and Risks
  people?: { admins: number; stale: number } | null; // side menu: admin holders; disabled or dormant people holding roles (shared only)
  prefixes: { func: string; tech: string };
  admin_roles: string[];
  build_roles: string[];
  limits: { max_paths: number; max_objects: number; max_hops: number; dormant_days: number; max_depth_rule: number };
  read_privs: string[];
  sensitive_tags: string;
  rules: RuleInfo[];
  governance: Record<string, string> | null;
  protection: { row_tables: number; masked_columns: number; tagged_objects: number; unmasked: number } | null;
  tokens: { light: ThemeTokens; dark: ThemeTokens };
  help: Record<string, string>;
  type_icon: Record<string, [string, string]>;
  pclass: Record<string, string>;
  /** Snowflake's built-in grants left out (null with builtin=1 or none); graphs show them as one fold box. */
  builtin: BuiltinInfo | null;
  what_if_ops: WhatIfOp[];
}

export interface BuiltinInfo {
  label: string; // "Snowflake built-in (via PUBLIC)", the fold box's node id
  grants: number;
  objects: number;
  roles: string[];
}

export interface ReloadAnswer {
  ok: boolean;
  result: unknown;
  message: string;
}

export interface FindItem {
  id: string;
  name: string;
  kind: NodeKind;
  kind_label: string;
  type: string | null;
  sensitive: boolean;
  page: Page;
  answer: string;
  status?: UserStatus | null; // users only
  admin?: boolean; // a user holding an admin role
}

export interface ListItem {
  id: string;
  name: string;
  kind: NodeKind | null;
  type: string | null;
  status: UserStatus | null;
  note?: string | null; // objects with lineage=1: "3 columns · 2 up · 5 down"
}

// ---------- shared row shapes ----------

export interface Tab {
  key: TabKey;
  label: string;
  count: number;
}

export interface PrivRow {
  privilege: string;
  cls: PrivClass;
  tab: TabKey;
  type: string;
  object: string;
  database: string;
  schema: string;
  name: string;
  future_label: string | null;
  granted?: string; // user page: the depth-1 role ("Use role")
  holder: string;
  depth: number;
  path: Path;
  count: number;
  paths_note: string;
  sensitive: boolean;
  hidden: boolean;
}

export interface ReachRow {
  role: string;
  kind: NodeKind;
  tab: "granted" | "database_roles";
  depth: number;
  direct: boolean;
  path: Path;
  count: number;
  admin: boolean;
}

export interface Account {
  admin: { role: string; path: Path }[];
  privileges: { privilege: string; path: Path; via_public: boolean }[];
  public: string[];
}

/** One rule finding, the same shape on every page (server.finding). */
export interface Finding {
  num: string;
  title: string;
  severity: Severity;
  area: string;
  grantee: string;
  kind: NodeKind;
  what: string; // the role, object or privilege involved
  impact: { text: string; tone: "ok" | "warn" | "bad" } | null;
  people: string[]; // users affected: the grantee if a user, else those who lose access when it is fixed
  paths: Path[];
  iac: string;
  sql: string;
  same_fix: string;
  changes: WhatIfChange[]; // the fix as What if changes (the change plan); empty when the fix revokes no grant
  objects: string[]; // objects the finding is about (group by object)
}

export type RowsState = "all" | "filtered" | "none" | "unknown";
export type ColState = "clear" | "masked" | "unknown";

export interface StateWhy<S> {
  state: S;
  reason: string;
  policy?: string | null;
  body?: string | null;
}

/** What they see, a page of objects at a time (v_offset=, limit=): only the fields the table shows. */
export interface Sees {
  rows: { object: string; columns: (StateWhy<ColState> & { column: string })[]; rows: StateWhy<RowsState> & { condition?: string | null } }[];
  total: number;
  offset: number;
}

export interface DataView {
  object: string;
  name: string;
  can_read: boolean;
  tags: string[];
  columns: (StateWhy<ColState> & { column: string; tags: string[]; sensitive: boolean })[];
  rows: StateWhy<RowsState> & { condition?: string | null };
  summary: string;
}

export interface SensitiveReach {
  object: string;
  cols: string[];
  role: string;
  path: Path | null;
  text: string; // "EMAIL masked · all rows" as the granted role sees it
}

export interface UsageCard {
  days: number;
  source: string;
  readable: boolean;
  roles: { role: string; kind: NodeKind; default: boolean; status: "used" | "secondary" | "unused"; queries: number;
    last_used: string | null; takes: number | null }[]; // takes: objects the user loses if this unused role goes
  warehouses: { name: string; queries: number; last_used: string }[];
}

/** Role page: users holding the role who used it in the query history. */
export interface RoleUsage { holders: number; used: number; unused: string[] }

// ---------- pages ----------

export interface UserProfile {
  id: string;
  name: string;
  type: string;
  status: UserStatus;
  disabled: boolean;
  service: boolean;
  default_role: string | null;
  secondary_roles: "All" | "None";
  default_warehouse: string | null;
  last_login: string | null;
  last_login_text: string;
  login_mark: "" | "Dormant" | "Never";
  login_days: number | null;
}

export interface UserPage {
  view: View;
  user: UserProfile;
  filters: {
    roles: "all" | "default";
    depth: number | null;
    dataonly: boolean;
    schema: string;
    otype: string;
    on: string;
    priv: string;
    privileges: string[];
  };
  banners: Banner[];
  findings: Finding[]; // the worst FIRST_FINDINGS
  findings_total: number;
  findings_sev: Partial<Record<Severity, number>>;
  kpis: {
    privileges: number;
    objects: number;
    paths: number;
    multi: number;
    roles: number;
    roles_direct: number;
    deepest: number;
    sensitive: number | null;
    sensitive_known: boolean;
    admin_roles: number;
    account_privs: number;
  };
  account: Account;
  graph: Graph | null;
  tabs: Tab[];
  roles: ReachRow[]; // the privilege rows themselves come a page at a time from GET privs (PrivsPage)
  multi: { rows: { privilege: string; cls: PrivClass; object: string; depth: number; path: Path }[]; total: number; shown: number };
  can_read: Sees | null;
  sensitive: { known: boolean; roles: string[]; rows: SensitiveReach[] } | null;
  granted: { role: string; kind: NodeKind; default: boolean; used: { queries: number; last_used: string } | null; used_text: string }[];
  usage: UsageCard;
  capped: string[];
  refs: Refs;
}

/** One page of a table paged on the server (GET privs: rows are ObjRow of components/tabs.ts). */
export interface Paged<R> { rows: R[]; total: number; offset: number; limit: number }

/** One object on Waste and savings: written (seconds, queries, runs: procedures, tasks or users that wrote it),
 * copied into (sources) or loaded into (bytes), and read by nobody. gone: no longer in the inventory. */
export interface WasteRow { object: string; type: string | null; gone?: boolean; seconds?: number; queries?: number; last?: string;
  runs?: string[]; people?: string[]; sources?: string[]; bytes?: number }

/** Waste and savings (/api/waste): work spent on what nobody reads (warehouse seconds of the writes, bytes of the
 * loads; no credits are read) and access nobody uses (rule counts); one page of part= writes | copies | loads. */
export interface WastePage {
  view: string; available: boolean; reason: string | null; part: "overview" | "writes" | "copies" | "loads" | "people";
  gone: boolean; q: string; days: number; use_days: number;
  writes: { written: number; unread: number; gone: number; seconds: number; unread_seconds: number; gone_seconds: number;
    kinds: Record<string, number>; warehouses: { name: string; seconds: number }[]; warehouses_total: number;
    runs: { name: string; seconds: number }[]; runs_total: number; people: number };
  copies: { targets: number; unread: number; sources: number; fan: number; gone: number };
  loads: { bytes: number; unread_bytes: number; targets: number };
  apps: { total: number; unused: string[] };
  access: { dormant: number; disabled: number; orphans: number; stale_sensitive: number; inactive: number }; // inactive: distinct people of rules 8 and 16
  rows: WasteRow[]; total: number; offset: number; limit: number;
  refs?: Refs;
}

export type HoldCell = "direct" | "inherited" | "owner" | "lacks";

export interface HeldRow {
  members?: string[]; // a folded row (group=1): the people who hold it by the same path; status then counts them
  grantee: string;
  id: string;
  kind: NodeKind;
  kind_label: string;
  status: UserStatus | null;
  depth: number;
  used: number | null; // queries run with the role; null: not a user, or no query history
  direct: boolean;
  only_via: string[];
  path: Path;
  count: number;
  loses_it: boolean;
  loses: [string, string][];
}

export interface RolePage {
  view: View;
  risks: RiskItem[];
  role: { id: string; name: string; kind: NodeKind; owner: string[]; admin: boolean };
  filters: {
    depth: number | null;
    users: boolean;
    sensitive: boolean;
    schema: string;
    otype: string;
    cut: string;
    lacks: string;
    cuts_total: number; // direct holders: the cut picker searches /api/list?what=direct_holders
    gaps: string[];
  };
  kpis: {
    privileges: number;
    future: number;
    effective: number;
    above: number;
    above_direct: number;
    users: number;
    users_direct: number;
    farthest: number;
    sensitive: number;
    holds_roles: string[];
  };
  scope_kpis: { direct: number; effective: number; objects: number; holders: number; sensitive: number } | null;
  banners: Banner[];
  findings: Finding[]; // the worst FIRST_FINDINGS
  findings_total: number;
  findings_sev: Partial<Record<Severity, number>>;
  usage: RoleUsage;
  readonly_writes: {
    object: string;
    privileges: string[];
    holder: string;
    inherited: boolean;
    how: string;
    read_only: number;
    objects: number;
  }[];
  account: Account;
  graph: Graph | null;
  held_by: {
    rows: HeldRow[]; // the first users and roles (the small diagram); the table pages GET /api/held
    total: number;
    users: number;
    roles: number;
    revoke: { grantee: string; lost: number; users: number; iac: string; sql: string } | null;
  };
  holds: {
    types: {
      type: string;
      privs: string[];
      count: number; // every object of the type; rows: one page of the open type (htype, h_offset), none for the rest
      offset: number;
      rows: { object: string; name: string; cells: Record<string, HoldCell>; text: string }[];
    }[];
    other: { privilege: string; cls: PrivClass; type: string; object: string; name: string }[]; // one page (o_offset)
    other_total: number;
    other_offset: number;
    count: number;
    objects: number;
  };
  tabs: Tab[]; // privilege rows: GET /api/privs?of=role, a page at a time
  roles: ReachRow[];
  can_read: Sees | null;
  capped: string[];
  refs: Refs;
}

export interface MatrixCell {
  has: boolean;
  owner: boolean;
  depth: number | null;
  count: number;
  title: string;
  admin: string | null; // the admin role it comes through (its real role links), else null
}

export interface MatrixRow {
  user: string;
  type: string;
  status: UserStatus;
  admin: string[];
  unknown: string[]; // admin roles held whose links are not in the snapshot: what they give here is not known
  flags: Record<string, string>; // "status" or a privilege -> why that cell is red
  real: boolean;
  cells: Record<string, MatrixCell>;
  seen: Record<string, StateWhy<ColState>>;
  rows_state: StateWhy<RowsState> | null;
  via: { classes: PrivClass[]; roles: string[]; holders: string[] }[];
  depth: number | null;
  paths: number;
  path: Path | null;
  admin_paths: Path[];
}

export interface Sensitivity {
  object_tags: { label: string; origin: string; sensitive: boolean }[];
  row_policies: { name: string; args: string; text: string; from_text: boolean }[];
  columns: {
    column: string;
    tags: { label: string; sensitive: boolean }[];
    semantic: string;
    masking: string[];
    clear_for: { role: string; how: "session" | "primary" }[];
    clear_known: boolean;
    unmasked_everyone: boolean;
  }[];
  policy_text: Record<string, string>;
  readers: { people: number; admin: number; service: number };
}

export interface GranteeRow {
  grantee: string;
  id: string;
  kind: NodeKind;
  kind_label: string;
  status: UserStatus | null;
  privileges: { privilege: string; cls: PrivClass; tab: TabKey }[];
  tabs: TabKey[];
  depth: number;
  path: Path;
  count: number;
}

export interface ObjectPage {
  view: View;
  object: {
    id: string;
    type: string;
    database: string;
    schema: string;
    name: string;
    sensitive: boolean;
    privileges: string[];
  };
  filters: { type: string; priv: string; active: boolean; users: boolean };
  kpis: {
    people: number;
    disabled: number;
    service: number;
    admin: number;
    read: number;
    write: number;
    own: number;
    roles: number;
    direct: number;
    owners: string[];
    deployers: string[];
    owner_note: string;
    longest: number;
  };
  admin_roles: { role: string; users: number; first: string[]; paths: Path[]; total: number }[]; // per admin role, strongest first; paths: the first MAX_ADMIN_PATHS
  admin_users: number;
  admin_total: number;
  sensitivity: Sensitivity | null;
  matrix: { privs: string[]; sensitive_cols: string[]; row_policy: boolean; rows: MatrixRow[]; total: number; offset: number }; // rows: one page (m_offset=, limit=)
  graph: Graph | null;
  sees: {
    cols: string[];
    row_policy: boolean;
    rows: { role: string; rows: StateWhy<RowsState>; columns: (StateWhy<ColState> & { column: string })[] }[];
  } | null;
  tabs: Tab[];
  grantees: { total: number; users: number; roles: number }; // the rows: GET /api/grantees, a page at a time
  capped: string[];
  refs: Refs;
}

export interface Also { level: string; count: number; where: string }

export interface Nearest {
  path: Path; // user[, via], role, ..., holder, object; "<NEW_ROLE>" when a database role needs an account role between
  missing: number; // the link path[missing] -> path[missing + 1] is missing
  role: string;
  to: string;
  to_user: boolean;
  cost: number;
  people: number; // others who would get it too
  holders: number;
  extra: number;
  also: Also[];
  rule1: boolean;
  broad: string | null;
  change?: CompareChange | null; // the GRANT for a one-grant way (Can they?); null when a new account role is needed
}

/** Who Can they? / Request access asks about: a user or a role (separate namespaces; id as in a.uid). */
export interface Subject { kind: NodeKind; name: string; id: string; user: boolean; people: number | null; database: string | null;
  status?: UserStatus | null; login?: string | null } // a user's status and last login: a disabled or dormant one is the answer first

/** Can they? on a database or schema: read (SELECT), dml (SELECT + INSERT/UPDATE/DELETE/TRUNCATE), ddl (OWNERSHIP). */
export interface Inside {
  mode: "read" | "dml" | "ddl"; show: "all" | "can" | "cannot";
  total: number; can: number; cannot: number; blocked: number; matched: number; offset: number; limit: number;
  create: string[]; // CREATE privileges on the schema itself: new objects
  rows: { object: string; type: string; ok: boolean; has: string[]; missing: string[]; blocked: string | null }[];
}

/** Built-in grants left out on an object or its database and schema, and the roles holding them. */
export interface BuiltinOn { grants: number; roles: string[] }

/** Use in the activity window beside the grants. how: app (the query names the app) | role (a role held now) | owner (a
 * role not held now: likely an app or owner's-rights code). */
export interface UsedRow { user: string; app: string | null; role: string | null; how: "app" | "owner" | "role"; queries: number; last: string; objects: number }

export interface CheckPage {
  access: { words: string; share: Record<string, string>; days: number; activity: boolean; // what the privileges allow, in words; share: privilege -> role (WITH GRANT OPTION)
    app: { owner: string[]; reads: number; changes: number; used: Partial<Record<"READ" | "WRITE" | "DDL", number>>; users: number; shows?: string[]; shows_sensitive?: number } | null; hidden?: string[] } | null; // app: a Streamlit app's owner rights; null: verdict na
  used_anyway: { days: number; total: number; queries: number; last: string; rows: UsedRow[] } | null; // No or Blocked only; null: activity not read
  builtin: BuiltinOn | null; // null: none left out (always with builtin=1)
  risks: RiskItem[]; // the subject's and the object's, each line prefixed with its name; [] = no strip
  verdict: "yes" | "partly" | "no" | "blocked" | "na"; // na: the type does not have the privilege; blocked: the privilege is held, USAGE on its database or schema is not
  subject: Subject;
  layers: { step: string; ok: boolean; result: string; reason: string }[] | null;
  roles_count: number;
  ask_priv: string;
  held: { privilege: string; held: boolean; kind: "read" | "dml" | "ddl" | "execute" | null }[]; // kind: the access-kind chips
  usage: { type: "DATABASE" | "SCHEMA"; name: string; held: boolean }[]; // USAGE Snowflake checks before the privilege
  inside: Inside | null; // a database or schema: the tables and views in it
  lanes: { path: Path; privileges: string[] }[];
  lanes_total: number;
  cut: string[];
  cuts: { iac: string; sql: string; people: string[]; lost: number; edges: { grantee: string; to: string; priv: string | null; user: boolean }[] }[];
  nearest: Nearest[] | null; // null: not worked out, ask again with near=1
  nearest_own?: Nearest[] | null; // "do anything": the ways to own it, apart from the ways to use it
  narrow?: { role: string; holders: number; privilege: string; change: CompareChange } | null; // the privilege alone, to a role they already reach
  approver: string | null;
  view: View;
  user: string;
  object: string;
  type: string;
  priv: string; // "*" = all privileges the user holds on the object
  privileges: string[];
  not_applicable: string[]; // every other Snowflake privilege: the object's type does not have it
  answer: {
    yes: boolean;
    how: "paths" | "owner" | "admin" | "none" | "blocked";
    title: string;
    text: string;
    tone: "warn" | "low" | null;
    stats: [string, number | string][];
  };
  status: UserStatus | null; // null for a role
  dormant_days: number | null;
  admin_paths: Path[];
  paths: { path: Path; depth: number; holder: string; how: string; privilege: string }[];
  paths_total?: number; // every path (paths lists the first MAX_PATHS)
  owner: Path[];
  choke: string[];
  options: { iac: string; sql: string; affects: number; users: string[]; edges: number; links: CheckPage["cuts"][number]["edges"] }[];
  use_role: string | null;
  warehouse: string | null;
  blocked: { type: "DATABASE" | "SCHEMA"; name: string }[]; // the USAGE missing; empty = none
  unblock: { iac: string; sql: string } | null; // the smallest fix: text only, never run
  warehouses: { names: string[]; total: number; admin: boolean }; // every warehouse the subject can use (first 10)
  read: { summary: string; rows: StateWhy<RowsState> | null; columns: (StateWhy<ColState> & { column: string })[]; role_only: string | null } | null;
  graph: Graph | null;
  capped: string[];
  refs: Refs;
}

export interface RequestPage {
  view: View;
  rows_blocked?: { policy: string | null; reason: string } | null; // the grant held, but its row policy returns no rows
  user: string; // the subject's name: a user, or a role (subject.user false)
  subject: Subject;
  object: string | null; // null: no obj= asked, the rest is not sent
  type: string;
  database: string; // the object's database ("" for an account-level object)
  need: "read" | "change";
  privileges: string[];
  level: string | null; // the user's step on the object today
  has: boolean;
  via_admin?: string[]; // has it through the roles granted to these admin roles (their real links)
  asked: { role: string; kind: NodeKind; to: string | null; rule1: boolean; people: number; broad: boolean; change: CompareChange } | null; // picked on Can they?
  suggestions: { role: string; path: Path; holders: number; extra: number; here: string[]; also: Also[]; unmasked: string[]; people: number; broad: boolean; change: CompareChange }[];
  approver: string | null;
  owners: string[];
  refs: Refs;
}

export interface SensitivePage {
  view: View;
  state: "ok" | "mine" | "unavailable" | "no_tags" | "none_sensitive";
  governance: Record<string, string> | null;
  protection: { row_tables: number; masked_columns: number; tagged_objects: number; unmasked: number } | null;
  filters: { tag: string; db: string; people: boolean; tags: string[]; dbs: string[] };
  kpis: {
    objects: number;
    readers: number; // every user who can read one (any status, service, only through an admin role): the Who can read tab
    columns: number;
    whole: number;
    people: number;
    admin: number;
    disabled: number;
    service: number;
    unmasked: number;
    stale: string[]; // the first NAMES of stale_total
    stale_total: number; by?: { active: number; risky: number; admin: number; service: number } | null;
    did?: number; did_idle?: number; // of those who can, how many did read one (a.sens_reads), and how many of them are inactive
  };
  objects: {
    object: string;
    database: string;
    schema: string;
    name: string;
    type: string;
    tags: { label: string; origins: string[] }[];
    cols: string[];
    masked: [number, number];
    row_policies: string[];
    readers: { active: number; dormant: number; service: number; admin: number }; // each reader once
    columns: { column: string; masked: boolean; policies: string[] }[];
    clear: number | null; // readers who see a sensitive value in clear (null: a policy text gives no answer)
    roles: string[]; // the first ROLES_SHOWN (limit=0: all)
    roles_total: number;
  }[]; // one page: objects_offset, limit= rows (limit=0: all)
  objects_total: number;
  objects_offset: number;
  readers: {
    user: string;
    type: string;
    status: UserStatus;
    last_login_text: string;
    objects: number | null; // sensitive objects read (null: every one, through an admin role)
    roles: string[];
    path: Path | null;
    via_admin: boolean;
    read_last?: string | null; // when they last did read a sensitive object (a.sens_reads), null: never in the windows read
    read_objects?: number; // how many sensitive objects they did read
    admin_paths: Path[];
  }[]; // one page, as objects
  readers_total: number;
  readers_offset: number;
  catalog: CatalogRow[] | null; // screen 8, most exposed first: only with show=catalog
  catalog_total: number;
  /** tables with a row policy, sensitive or not (t_q= searches table and policy names): one page at row_offset.
   * all_rows / some_rows: roles the policy text lets see every row / some rows (others none); known false: not plain role checks */
  row_list: { object: string; policies: string[]; sensitive: boolean; readers: number; all_rows: string[]; some_rows: string[]; known: boolean }[];
  row_total: number;
  row_offset: number;
  /** every column tag against masking, most columns first: sensitive = columns whose value SENSITIVE_TAGS counts,
   * listed = SENSITIVE_TAGS names the tag, drives = a masking policy hangs on the tag */
  coverage: TagCover[];
  gap: number; // columns masked through a tag SENSITIVE_TAGS does not name and not sensitive otherwise, each once
  suggest: string | null; // SENSITIVE_TAGS that also counts the tags masking hangs on, when some are missing
  using: string[]; // the tags SENSITIVE_TAGS counts as sensitive
  refs: Refs;
}

export interface TagCover { tag: string; name: string; values: number; columns: number; masked: number; sensitive: number; objects: number; listed: boolean; drives: boolean }

export interface StalePerson { user: string; status: UserStatus; service: boolean; roles: number; findings: number; sensitive: boolean; last_login: string | null; holds?: string[]; reads?: string; login?: string }

export interface AdminPerson {
  user: string;
  service: boolean;
  roles: string[];
  account: string[]; // account privileges not through PUBLIC, the strong ones first
  strong: string[]; // of them, those that change who can do what (access.ADMIN_LEVEL): red
  paths: Path[];
  status: UserStatus;
  last_login: string | null;
  default_role?: string | null;
}

/** A finding in a Rules page list: Finding without the fix texts, with the first path and people only. The whole
 * finding comes from /api/finding?id=. */
export interface FindingRow extends Omit<Finding, "iac" | "sql"> {
  id: number;
  people_total: number;
  paths_total: number;
  fix: boolean; // the whole finding has IaC / SQL fix text
}

/** One group of the filtered findings: a rule, a person, an object ("" = none) or, for the heat grid, a grantee. */
export interface FindingGroup {
  key: string;
  title: string | null; // the rule's title (by rule)
  severity: Severity; // the worst in the group
  findings: number;
  rules: number;
  people: number | null; // by rule, object and grantee
  kind: NodeKind | null; // the grantee's (grid, grantee)
  objects?: number; // by grantee: the objects its findings are on
  num?: string; via?: string; // by cause ("7|ROLE"): the rule, and the role behind every finding (else the grantee)
  said?: { text: string; findings: number | null }[]; // by grantee: what most of its findings say, objects as "…" (rule 17: one example, findings null)
  said_total?: number; // patterns in all
  tags?: string[]; // rule 17: why the role counts as read-only (named / used read-only)
  sevs?: Partial<Record<Severity, number>>; // findings per severity
  names?: string[]; // by rule: the first roles and users it is about
  subjects?: number; // by rule: how many
}

export interface RulesPage {
  view: View;
  scope: "account" | "mine";
  filters: { grantee: string; of: "user" | "role" | ""; sev: Severity | ""; rule: string; q: string; area: string; people: boolean; off: string[];
    by: "rule" | "person" | "object" | "grid" | "cause"; group: string | null };
  counts: Record<Severity | "Passing", number>; // every finding (of grantee=)
  per_rule: Record<string, number>;
  skipped: Record<string, string>; // rules that did not run: HIERARCHY=0 / ACTIVITY=0 -> "skipped (...)"
  sev_counts: Record<Severity, number>; // after every filter but sev
  hidden_off: number; // findings of the off= rules
  areas: string[];
  total: number; // after every filter
  groups: FindingGroup[]; // the first 200
  groups_total: number;
  grid: { rules: string[]; rows: { grantee: string; kind: NodeKind; severity: Severity; total: number; counts: Record<string, number> }[] } | null;
  findings: FindingRow[]; // one page (offset, limit) of the group= or of every filtered finding
  findings_total: number;
  offset: number;
  limit: number;
  rows_unknown: string[]; // this and admins: not in a group= answer
  admins: AdminPerson[]; // the first 200
  admins_total: number;
  stale: StalePerson[]; // one page (s_offset=, limit=, sq= a name): disabled, dormant or never logged in, still holding roles (rules 8 and 16)
  stale_total: number;
  stale_matched: number; // the rows sq= keeps, before the page
  stale_offset: number;
  stale_split: Record<string, number>; // all of them per status
  refs: Refs;
}

export interface FindingPage { view: View; finding: Finding & { id: number }; refs: Refs }

export interface ReviewRow {
  database: string;
  schema: string;
  object: string;
  type: string;
  future_label: string | null;
  user: string;
  user_type: string;
  status: UserStatus;
  last_login: string | null;
  privileges: string[];
  classes: PrivClass[];
  sensitive: string[];
  granted: string[];
  path: Path;
  admin: boolean;
}

export interface ReviewPage {
  view: "shared";
  filters: {
    db: string; // "*": every database; the picker searches /api/list?what=databases
    schema: string;
    schemas: string[];
    object: string;
    objects: string[];
    active: boolean;
    hideusage: boolean;
  };
  kpis: {
    objects: number;
    users: number;
    not_active: number;
    rows: number;
    admin_rows: number;
    hidden_usage: number;
    sensitive: number;
    csv_rows: number; // rows the CSV has: every row of the scope, no search or hiding
  }; // over the rows the tabs hold: after q and Hide USAGE rows
  counts: { sens: number; all: number }; // rows per tab, after q
  part: "sens" | "all";
  note: string | null; // the Sensitive objects tab asked but empty: why All is shown
  total: number; // rows of the tab shown
  offset: number;
  limit: number;
  sort: string;
  dir: 1 | -1;
  csv_max: number; // rows one CSV holds at most (kpis.csv_rows is what it would have)
  rows: ReviewRow[]; // one page: offset .. offset + limit
  refs: Refs;
}

// ---------- What if (GET /api/whatif?changes=<JSON list>) ----------

export type WhatIfOp = "revoke_role_from_user" | "revoke_role_from_role" | "revoke_priv" | "drop_role" | "empty_public";

export type WhatIfChange =
  | { op: "revoke_role_from_user"; role: string; user: string }
  | { op: "revoke_role_from_role"; role: string; grantee: string }
  | { op: "revoke_priv"; role: string; privilege: string; object: string }
  | { op: "drop_role"; role: string }
  | { op: "empty_public" };

export interface WhatIfStep {
  change: WhatIfChange;
  label: string;
  iac: string;
  sql: string; // "" when no SQL fits
}

export interface WhatIfObjectRow {
  object: string;
  type: string;
  privileges: string[];
  classes: PrivClass[];
  path: Path; // shortest path before: user > ... > holder > object
  via?: Path; // kept rows: the path left
  through?: string; // kept rows: its first role the old path did not use
}

export interface WhatIfUser {
  user: string;
  status: UserStatus;
  lost: number; // privileges lost (exact)
  objects: number; // objects lost (exact)
  kept: number; // privileges kept through another path (exact)
}

/** One person's rows: GET /api/whatif?changes=…&user=<name> */
export interface WhatIfUserRows extends WhatIfUser {
  lost_rows: WhatIfObjectRow[]; // first max_paths objects
  kept_rows: WhatIfObjectRow[];
  kept_roles: { role: string; path: Path; via: Path; through: string }[];
}

/** People who lose the same thing: the first names, lost and kept rows, and the sentence. */
export interface LossGroup {
  key: string;
  n: number;
  users: { user: string; status: UserStatus }[];
  off: number; // not active
  lost: WhatIfObjectRow[]; // first 3
  kept: WhatIfObjectRow[]; // first 2
  lost_sum: number;
  kept_sum: number;
  where: { where: string; objects: number; privileges: string[] }[]; // lost per schema (database, account), most first
  where_total: number;
  text: string; // one short sentence: who loses how much where
}

export interface WhatIfFinding {
  num: string;
  title: string;
  severity: Severity;
  grantee: string;
  kind: string;
  detail: string;
  path: Path;
  status: "fixed" | "new";
  changed: boolean; // the rule still fires on that grantee, with another detail
}

export interface WhatIfPage {
  changes: WhatIfStep[];
  gone?: { change: WhatIfChange; why: string }[]; // not in this data: left out
  summary: string;
  counts: {
    users: number;
    objects: number;
    kept: number;
    unreached: number;
    ownerless: number;
    orphans: number;
    unreached_roles: number;
    fixed: number;
    new: number;
    changed: number;
  };
  users: WhatIfUser[]; // the first WHATIF_USERS of users_total, most lost first
  users_total: number;
  groups: LossGroup[]; // biggest first, the first WHATIF_GROUPS of groups_total
  groups_total: number;
  impact: { object: string; type: string; people: number; privileges: string[] }[]; // objects people lose, most people first
  impact_total: number;
  one_more: { role: string; people: number; names: string[] }[]; // dropping the role instead would touch them too
  critical_stay: number; // critical findings left after the plan
  lost_privs: number;
  kept_privs: number;
  rows_capped: boolean; // someone lists fewer objects than they lose
  objects: { object: string; type: string; sensitive: boolean; unreached: boolean; ownerless: boolean }[]; // first WHATIF_USERS of objects_total
  objects_total: number;
  roles: { role: string; kind: string; orphan: boolean; unreached: boolean }[]; // first WHATIF_USERS of roles_total
  roles_total: number;
  findings: WhatIfFinding[]; // the first WHATIF_USERS of findings_total
  findings_total: number;
  iac: string;
  sql: string;
  refs: Refs;
}

// ---------- redesign: access ladder ----------

export type Level = "names" | "read" | "change" | "own" | "admin";
export type Category = "data" | "runnable" | "account" | "names";

export interface RowFinding { num: string; severity: Severity; label: string }

/** One object at its highest level (access.access_objects + server.access_page). */
export interface AccessObject {
  object: string;
  type: string;
  database: string;
  schema: string;
  category: Category;
  level: Level | null;
  privileges: string[];
  path: Path; // shortest: subject, ..., holder, object
  paths: Path[];
  first: string | null; // first role after the subject (null: granted straight)
  holder: string;
  ways: number;
  depth: number;
  sensitive: boolean;
  columns: { column: string; state: ColState; reason: string }[];
  findings: RowFinding[];
  used?: { queries: number; last: string } | null; // in the activity window; null: not read
  label: string | null; // "Future tables · SALES.CORE"
}

export interface LadderCounts { read: number; change: number; own: number; admin: number; future?: number; usage: number; runnable: number; account: number; sensitive?: number; schemas?: number }

export interface Who {
  kind: NodeKind;
  name: string;
  id: string;
  type: string;
  status: UserStatus | null;
  disabled: boolean;
  last_login: string | null;
  login_mark: string;
  default_role: string | null;
  secondary_all: boolean;
  default_warehouse: string | null;
  owner: string[]; // a role's owners
  held_by: { users: number; roles: number } | null;
}

export interface AccessPage {
  view: View;
  who: Who;
  risks: RiskItem[];
  counts: LadderCounts & { sensitive: number; schemas: number; tables?: { read: number; change: number; own: number; clear: number }; names?: { clear: string[]; change: string[]; schemas: string[] } };
  types?: { type: string; n: number }[]; // object types in the list, most first (the Type filter)
  objects: AccessObject[]; // one page (offset, limit) of the list filters asked for; total: all that match
  total: number;
  data: number; // entries in the list before the filters (data, plus names with usage=1)
  offset: number;
  limit: number;
  groups: Record<string, number>; // group=schema|type: entries per group, over every page
  runs: AccessObject[]; // things they can run, the first PAGE of runs_total
  runs_total: number;
  powers: AccessObject[]; // powers over the account, the first PAGE of powers_total
  powers_total: number;
  heat: { schema: string; database: string; name: string; read: number; change: number; own: number; sensitive: number }[]; // riskiest HEAT schemas (hq= filters), each object in one cell
  heat_total: number;
  why: { role: string; kind: NodeKind; note: string; kids: string[]; kids_total: number }[]; // kids: the first KIDS
  why_more: number; // a role's holders past the HOLDERS listed
  deepest: number;
  roles: number;
  admin_roles?: string[]; // admin roles held (a role: itself too); what they reach is not in the counts
  refs: Refs;
}

export interface HomePage {
  view: View;
  me: { user: string; counts: LadderCounts } | null;
  risks: Record<Severity, number> | null;
  counts: { users: number; roles: number; objects: number; sensitive: number };
  per_rule: Record<string, number> | null; // findings per rule (shared only): Home's findings by area
  rule_sev?: Partial<Record<Severity, Record<string, number>>>; // findings per severity, then rule (shared only)
  subjects?: Record<Severity, { people: number; roles: number }>; // distinct people and roles per severity (shared only)
  /** Critical, then High rules, fewest findings first (shared only) */
  act_first?: { num: string; severity: Severity; title: string; findings: number; subjects: number; names: { id: string; kind: NodeKind }[] }[];
  skipped: Record<string, string> | null; // rules that did not run (shared only), as RulesPage.skipped
  protection: { unmasked: number; unmasked_names: { object: string; column: string }[]; unmasked_columns: number; dormant: number; dormant_names: string[]; tagged: number;
    masked: number; row_tables: number } | null; // the row-policy tables are listed on Sensitive data (show=rows)
  cards: HomeCards | null; // shared only
  /** the posture band (server.posture), shared only: findings against causes, sensitive columns masked, warehouse time
   * on tables nobody reads (null: activity not read), inactive people holding roles */
  posture?: { findings: number; causes: number; causes_by: Partial<Record<Severity, number>>; causes_top: number; sens_columns: number; sens_masked: number;
    masked_not_sensitive: number; sens_tags: string[]; waste_seconds: number | null; waste_tables: number | null; inactive: number; users: number } | null;
  /** Loads to look at (server.home_loads): counted by the worst flag, the first few; null without activity */
  loads?: { total: number; days: number; failed: number; missed: number; other: number; top: LoadAlert[] } | null;
}

/** A load or write off its usual pattern in the last days (access.load_alerts); flags: kind -> days. */
export interface LoadAlert { object: string; kind: string; state: "ok" | "warn" | "bad"; label: string; text: string;
  flags: Partial<Record<"failed" | "missed" | "late" | "shifted" | "volume", number>>; last: string | null }

/** Activity log > Loads to look at (/api/activity?part=loads). */
export interface LoadsPage { view: string; what: "loads"; available: boolean; reason: string | null; days: number; rows: LoadAlert[] }

/** Home's area cards (server.home_cards): first NAMES names, counts per part. */
export interface HomeCards {
  admins: { total: number; service: number; by_role: { role: string; people: number }[]; account_only: number; names: { user: string; role: string; login: string }[];
    service_names?: { user: string; role: string; login: string }[] }; // riskiest first; service_names: service users only
  readers: Partial<Record<"active" | "risky" | "admin" | "service", number>>; // users who can read sensitive data, each once
  stale: { total: number; by_status: Record<string, number>; of_status: Record<string, number>; names: string[] }; // of_status: all users per status
  people: { by_status: Record<string, number>; service: number };
  roles: Record<string, number>; // per role kind
  objects: { by_type: { type: string; n: number }[] };
  /** depth -> how many, each at its deepest chain (a.depth_counts) */
  depth: Record<"users" | "objects" | "schemas" | "databases", Record<string, number>>;
  biggest: { schemas: { name: string; n: number }[]; databases: { name: string; n: number }[]; n_schemas: number; n_databases: number }; // by object count
  activity: { ok: boolean; reason: string | null; users: number; daily: { day: string; queries: number }[] };
  /** Object activity (server.objuse_page) at 90 days: last use per type, tables read not written and the reverse */
  objuse: { ok: boolean; notes: string[]; new: number; days: number; unused: number; unused_new: number; types: { type: string; buckets: Record<UseBucket, number> }[]; nodata: string[]; read_only: number; write_only: number };
  /** counts null: not compared yet (Changes compares on open), or reason: no earlier snapshot kept */
  changes: { counts: { all: number; gain: number; lose: number; risk: number; sensitive: number } | null; high: number; before: string | null; reason: string | null } | null;
}

// ---------- who has access (screen 2) ----------

export type ObjLevel = "names" | "use" | "read" | "change" | "own" | "admin";

/** One user or role on one object, at its highest step (a.who_entry). */
export interface WhoEntry {
  name: string;
  level: ObjLevel;
  privileges: string[]; // highest first; admin preset: the admin roles held
  path: Path; // shortest: name ... grant holder, object (admin without a grant: ends at the admin role)
  first: string | null;
  holder: string;
  ways: number;
  depth: number | null;
  blocked?: string | null; // "no schema USAGE": the privilege is there, Snowflake refuses it
}

export type WhoState = "active" | "dormant" | "disabled" | "service";

export interface WhoPerson extends WhoEntry {
  id: string;
  admin: string[];
  status: UserStatus;
  service: boolean;
  queries: number | null; // their queries on it in the activity window; null: not read
  state: WhoState; // the People filter (st=): service before active / dormant (never logged in too)
  days: number | null;
  login: string;
  mark: string;
  columns: { column: string; state: string; reason: string }[];
}

export interface WhoRole extends WhoEntry { kind: NodeKind; users: number }

export interface WhoColumn {
  column: string;
  tags: string[];
  sensitive: boolean;
  policies: string[];
  clear: string[];
  masked: string[];
  unknown: string[];
}

export interface WhoPage {
  builtin: BuiltinOn | null; // as CheckPage.builtin; null for the admin preset
  view: View;
  object: {
    id: string | null; preset: "admin" | null; type: string; database: string | null; schema: string | null; name: string;
    sensitive: boolean; tags: string[]; columns: number; masking: string[]; row_policies: string[]; owners: string[]; owner_note: string;
    load?: PatternPill | null; // its loads or writes against their usual pattern (a.pattern_pill)
  };
  by_role: boolean; // the Columns tab has By role (ObjectPage.sees)
  risks: RiskItem[] | null; // null for the admin preset
  people: WhoPerson[]; // the first 200 matching q= (plus as= and sel=); shown counts every match
  shown: { people: number; roles: number; groups: number }; // with q= and st=
  st: WhoState | ""; // people of one state only, filtered before the cap
  /** A Streamlit app: it runs with its owner's rights, so viewers see what the owner role reads. */
  app: {
    owner: string[]; sensitive: Record<string, string[]>; holders: Record<string, string[]>; exposed: Record<string, string[]>;
    /** DESCRIBE STREAMLIT: null when not read; missing = its warehouse or pool the owner roles can't use */
    runs: { warehouse: string | null; pool: string | null; runtime: string | null; source: string | null; main_file: string | null; missing: string[] } | null;
  } | null;
  used: { days: number; total: number; users: number; rows: UsedRow[] } | null; // used it, no grant reaches them; never in people or counts; null: not read
  lineage: Lineage | null; // null for the admin preset
  roles: WhoRole[];
  groups: { level: ObjLevel; privileges: string[]; route: string[]; blocked?: string | null; names: string[]; off: number; queries: number }[];
  counts: { levels: Record<ObjLevel, number>; blocked: number; people: number; admin_only: number; roles: number; disabled: number; dormant: number; states: Partial<Record<WhoState, number>> };
  columns: WhoColumn[];
  default_user: string | null;
  refs: Refs;
  /** Shared data only (null / [] in My access): read in 6 months, its Files, its stage and pipe links, what a
   * procedure or task runs on, who changes it. */
  active: Active | null; files: FilesCard | null; links: FileLink[]; runs: RunObject[] | null; changed_by: ChangedBy[];
  /** at: the day of the deep read (SHOW EXTERNAL TABLES) its stage -> external table links come from; ask: a stage or
   * external table and no deep read yet. */
  deep: { at: string | null; ask: boolean };
}

/** One object in a lineage tree: known = in this data; defined = the hop to it is a definition (OBJECT_DEPENDENCIES:
 * a view, dynamic table or stream reads it); copy = writes copied it (ACCESS_HISTORY, the activity window); cycle =
 * back to an object on its own chain; seen = drawn above already, so no children again; more = children past the cap. */
export interface LineageNode {
  name: string; type: string | null; known: boolean; sensitive: boolean; defined: boolean;
  copy: { queries: number; last: string; types: string[]; roles: string[]; older?: boolean; joined?: boolean } | null; // joined: only joined or filtered on // older: before the activity window, no type or role
  cycle: boolean; seen: boolean; children: LineageNode[]; more: number;
}

/** What an object is built from (up) and what is built on it (down), every level; exposed: sensitive objects below it
 * with data in clear, and how many of its readers can't read them (rule 30). ok false: no definitions read, reason says
 * why; copies false: no activity read, so no copied hops. */
export interface Lineage {
  ok: boolean; reason: string | null; copies: boolean; days: number; act_days: number; up: LineageNode; down: LineageNode; // days: LINEAGE_DAYS, act_days: ACTIVITY_DAYS
  col_reason: string | null; // why there is no column lineage: data read before it, or the read failed (null: read)
  check_sql: string; // GET_LINEAGE text for this object: run before dropping or changing it
  graph: Graph | null; // the trees drawn like the role graphs; null: no hop
  sql: string; // the worksheet SQL behind it (the card's </> mark)
  loops: Loop[]; // the links that close a cycle (src is fed by dst somewhere along the way)
  /** Column lineage (ACCESS_HISTORY), followed to both ends: in = at.column comes from other.other_column; out =
   * other.other_column comes from at.column. level 1 is the object's own hop (at = the object), 2 the next, ...; start:
   * the object's column the chain hangs off. how COPY: a write filled it; READ: a query read the column through other
   * (other_column null). null: the data has no column lineage. */
  columns: { way: "in" | "out"; level: number; path?: string[]; start: string | null; at: string; column: string | null; other: string; other_column: string | null; how: "COPY" | "READ" | "DEFINED"; last: string; sensitive: boolean;
    marks: { start: SensMark; column: SensMark; other: SensMark } }[] | null;
  /** The object's untagged columns copied from a sensitive column or into one (any step): maybe sensitive. */
  maybe: (MaybeFrom & { name: string })[];
  /** Every maybe sensitive column, "DB.SCHEMA.OBJECT.COLUMN" -> where it was copied from or into. */
  origins: Record<string, MaybeFrom>;
  exposed: { object: string; columns: string[]; chain: string[]; users: number; names: string[]; roles: string[] }[];
  act?: "active" | "inactive" | null; // the act= filter applied (server.lin_view)
  runs?: boolean; // runs=1: procedures and tasks drawn as boxes
}

// ---------- screen 4: access graph (GET /api/map?table=|role=|user=&same=1&admin=1) ----------

export type Risk = "admin" | "public" | "writes";

export interface MapNode {
  level: ObjLevel | null; // the step it leads to
  people: string[]; // first 30 users through it
  people_count: number;
  leads: string[]; // first 30 objects it leads to
  leads_count: number;
  risk: Risk | null;
  members: string[] | null; // a stack: the people in it
}

export interface MapPage {
  view: View;
  start: "object" | "role" | "user";
  name: string;
  id: string; // node id of the start
  graph: Graph;
  detail: Record<string, MapNode>;
  risky: Record<string, Risk>; // edge id -> why
  risky_nodes: Record<string, Risk>;
  why: Record<Risk, string>;
  builtin: { label: string; grants: number; roles: string[]; objects: number } | null;
  refs: Refs;
}

// ---------- screen 7: what they see (GET /api/see?user=|role=) ----------

export interface SeeCard {
  object: string;
  type: string;
  sensitive: boolean;
  rows: { state: RowsState; reason: string; policy: string | null };
  columns: { column: string; sensitive: boolean; state: ColState; reason: string; policy: string | null; fix: boolean }[];
}

export interface SeePage {
  view: View;
  risks: RiskItem[] | null; // the person's or role's risk strip, as on Access
  who: { kind: NodeKind; name: string; id: string; type: string; status: UserStatus | null; default_role: string | null;
    secondary_all: boolean; roles: string[] };
  known: boolean; // policies readable here (not in My access without tags)
  cards: SeeCard[]; // one page (c_offset, limit) of the sensitive ones, or of all (all=1)
  cards_total: number;
  cards_offset: number;
  counts: { objects: number; sensitive: number; columns: number; clear: number; masked: number; unknown: number;
    unprotected: number; rows: number } | null;
  can_read: Sees | null;
  sensitive: { known: boolean; roles: string[]; rows: SensitiveReach[] } | null;
  usage: UsageCard | null; // a person
  role_usage: RoleUsage | null; // a role
  refs: Refs;
}

// ---------- screen 9: compare (GET /api/compare?a=&b=&scope=sensitive|all|db&db=) ----------

export type Diff = "only_a" | "only_b" | "different" | "same";
export interface CompareSide { level: string | null; privileges: string[]; sees: string }

export interface CompareRow {
  object: string; type: string; database: string; schema: string; name: string;
  diff: Diff;
  a: CompareSide | null;
  b: CompareSide | null;
  extra_a: string[];
  extra_b: string[];
}

/** A grant or revoke as text only; sql, roleDb and toDb from access.with_sql. */
export interface CompareChange { op: "grant" | "revoke"; role?: string; privilege?: string; objectType?: string; object?: string; to: string; toUser: boolean;
  sql: string; roleDb: boolean; toDb: boolean }

export interface ComparePage {
  view: View;
  a: { name: string; id: string; kind: NodeKind };
  b: { name: string; id: string; kind: NodeKind };
  scope: "sensitive" | "all" | "db";
  db: string;
  sensitive: boolean;
  rows: CompareRow[]; // one page (offset) of the rows f= / same= keep; rows_total: all of them
  rows_total: number;
  offset: number;
  any: boolean; // either reaches something in scope
  counts: Record<Diff, number>;
  match: CompareChange[]; // make B match A
  extras: CompareChange[]; // remove A's extras
  trim: CompareChange[]; // remove B's extras: every first hop to them
  equal_match: CompareChange[]; // match for all B lacks after trim: equal_match + trim make B equal to A
  refs: Refs;
}

/** Screen 8: one sensitive object with its protection. */
export interface CatalogRow {
  object: string;
  name: string;
  ns: string;
  type: string;
  labels: string[]; // tag=value
  groups: ("pii" | "confidential")[];
  status: "not" | "partly" | "protected" | "whole";
  masked: [number, number];
  columns: { column: string; masked: boolean; policies: string[] }[];
  unmasked: number;
  row_policies: string[];
  readers: number; // users who can read it, disabled and service users included
  clear: number | null; // of them, who see a sensitive value in clear (null: a policy text gives no answer)
  admin: number;
}

/** Screen 6 grid (/api/grid). */
export interface GridCell { level: string; privileges: string[]; path: Path }
export interface GridRow {
  user: string;
  type: string;
  status: UserStatus;
  days: number | null;
  last_login: string;
  admin: string[];
  roles: string[]; // granted roles on the paths: what a revoke takes away
  suggest: string | null; // dormant / disabled / never: suggested revoke
  cells: Record<string, GridCell>;
  beyond?: number; // objects they reach that the grid does not draw (past GRID_MAX)
}
export interface GridPage {
  view: View;
  scope: "sensitive" | "db" | "all" | "object";
  db: string;
  dbs: string[];
  object: string;
  columns: { id: string; name: string; ns: string; note: string; sensitive: boolean }[];
  rows: GridRow[]; // the first rows_cap of matched: admins and the highest access first
  matched: number; // rows the filters (people, stale, q) keep
  rows_cap: number;
  total: number;
  cap: number;
  sensitive: number;
  counts: { people: number; admin: number; stale: number; service: number };
  refs: Refs;
}

/** Screen 16 (/api/flow). */
export interface FlowNode { id: string; label: string; count: number; kind?: string; ns?: string; status?: string | null; unmasked?: string[]; masked?: string[]; row_policies?: string[]; roles?: number }
/** One real role of the flow (not a box): people who hold it, sensitive objects it reaches. */
export interface FlowRole { id: string; kind: string; count: number; objects: number; idle?: number }
export interface FlowLink { source: string; target: string; count: number }
/** The box followed (sel=): link keys "source>target" -> people and their main group; users: the box's first 200. */
export interface FlowFollow { sel: string | null; lit: string[] | null; width: Record<string, number>; tone: Record<string, string>; headline: string; users: string[]; count: number }
export interface FlowPage {
  view: View;
  state: "ok" | "mine" | "none";
  groups: FlowNode[];
  roles: FlowNode[];
  objects: FlowNode[]; // show=graph: the FLOW_OBJECTS most read, then one fold box (kind "fold")
  links: FlowLink[]; // show=graph only
  select: string | null;
  follow: FlowFollow | null; // show=graph only
  roles_all: FlowRole[]; // one page (roles_offset, e_offset=) of every role, most people first
  roles_total: number;
  roles_offset: number;
  refs: Refs;
}

/** Screen 13 (/api/usage): granted next to used, from ACCESS_HISTORY. */
export interface UsageRow {
  object: string;
  type: string;
  database: string | null;
  schema: string | null;
  sensitive: boolean;
  level: string; // granted step
  used: "read" | "change" | null; // null: not used in the period
  privileges: string[];
  unused: string[];
  weeks: number[]; // queries per week, oldest first
  reads: number;
  writes: number;
  last: string | null;
  holder: string;
  suggest: "keep" | "trim" | "drop" | "check" | "none"; // none: nobody holds the role
  text: string;
  through: boolean; // read only through a view or procedure: kept
}
export interface UsagePage {
  view: View;
  who: { kind: NodeKind; name: string; id: string; status: UserStatus | null };
  days: number;
  periods: number[];
  available: boolean;
  reason: string | null;
  enable: string;
  source: string | null;
  rows: UsageRow[]; // one page (u_offset, limit) of the filter (f) and search (q)
  rows_total: number;
  offset: number;
  f: string;
  weeks: string[]; // Monday of each week
  counts: { objects: number; used: number; drop: number; trim: number; keep: number; write_unused: number; changes: number; sensitive: number } | null;
  changes: WhatIfChange[]; // none when changes_capped (more than the server lists)
  changes_capped: boolean;
  trim_text: string; // what the trim takes away, object by object
  sql: string; // the trim as What if writes it
  people: number;
  base_read: boolean; // false: the snapshot has direct use only (no reads through views or procedures)
  refs: Refs;
}

/** Last use (a.BUCKETS): within 30 days, 31-90, 91-180, not used in the history read, no activity data for the type. */
export type UseBucket = "30" | "90" | "180" | "none" | "nodata";
export type UsePattern = "read_only" | "write_only" | "both" | "none";

/** One object on Object activity (/api/objuse), its use in the window (days). */
export interface ObjUseRow {
  object: string;
  type: string;
  database: string;
  schema: string;
  last_read: string | null;
  last_write: string | null;
  days_since: number | null; // null: never used in the history read
  readers: number;
  writers: number;
  read_q: number; // warehouses: queries run; apps: queries for their viewers
  write_q: number;
  bucket: UseBucket;
  pattern: UsePattern | null; // tables only: views and external tables are never written
  new: boolean; // DDL on it in the activity window
  history: number; // days of use its type has (warehouses 30, apps 60); 0: none readable
  sensitive: boolean;
}

/** Object activity (/api/objuse): counts in scope, one page of the tab's rows. */
export interface ObjUsePage {
  view: View;
  available: boolean;
  reason: string | null;
  enable: string;
  notes: string[];
  days: number;
  periods: number[];
  tab: "unused" | "read_only" | "write_only" | "all";
  type: string;
  scope: string;
  base_read: boolean;
  history: { data: number; warehouse: number; app: number }; // days each source covers
  types: { type: string; buckets: Record<UseBucket, number>; total: number }[];
  tabs: Record<"unused" | "read_only" | "write_only" | "all", number>;
  patterns: Record<UsePattern, number>;
  new: number;
  unused_new: number; // of tabs.unused: new or changed in the activity window
  /** Every database and schema with activity data, most days unused first; last: days since the latest use in it, null
   * never; unused: nothing in it used in the window (a database: none of its schemas). */
  places: { name: string; kind: "database" | "schema"; schemas: number; objects: number; used: number; last: number | null; unused: boolean }[];
  rolled: number; // unused objects left out of the Not used table: their schema or database is a line in places
  each: boolean; // every unused object listed, places too
  rows: ObjUseRow[];
  total: number;
  offset: number;
  limit: number;
  source: string | null;
  refs: Refs;
}

/** Screen 14 (/api/changes): this snapshot against the previous one. */
export type ChangeKind = "gain" | "lose" | "user" | "risk" | "fixed";
export interface ChangeEvent {
  id: string;
  kind: ChangeKind;
  text: string;
  impact: string;
  by: string | null; // GRANTED_BY, when known
  edge?: ChangeEdge; // gain / lose: the grant drawn as two boxes and a + / - link
  sensitive: boolean;
  findings: { num: string; severity: Severity; title: string; fixed: boolean }[];
  link: { page: Page; params: Record<string, string> };
  subjects: string[];
  people: string[];
  objects: string[];
}
export interface ChangeEdge { source: string; source_kind: NodeKind; target: string; target_kind: NodeKind; privilege: string | null; added: boolean }
export interface ChangeCounts { all: number; gain: number; lose: number; risk: number; sensitive: number }
export interface ChangesPage {
  view: View;
  subject: string | null;
  available: boolean;
  /** no earlier snapshot: the definition changes of the activity's last 7 days, newest first (server.recent_ddl) */
  recent?: { last: string; user: string; role: string; object: string; op: string; queries: number }[] | null;
  reason?: string;
  events: ChangeEvent[]; // this page of the filter's events (f, offset; limit server.PAGE)
  events_total: number;
  offset: number;
  f?: "all" | "gain" | "lose" | "risk" | "sensitive";
  counts: ChangeCounts | null; // over every event
  text?: string;
  before?: string;
  now?: string;
  new?: number;
  fixed?: number;
  high?: number;
  severity?: { new: Record<Severity, number>; fixed: Record<Severity, number> } | null; // the strip; null for one subject
  refs: Refs;
}

/** Activity tab (/api/activity): table use per day of an object, a person or a role (ACCESS_HISTORY). */
export type ActivityKey = "user" | "role" | "client" | "type" | "object";
export interface ActivityBy { key: string; read: number; write: number; ddl: number; last: string; daily: number[] }
export interface ActivityRow {
  user: string; role: string; client: string; type: string; object: string; action: "READ" | "WRITE" | "DDL";
  queries: number; days: number; first_day: string; last: string; daily: number[];
  hours: number[]; weekend: number; weekend_hours: number[]; dh?: number[][]; // dh: [day index, UTC hour, queries] // weekday queries per UTC hour (24); weekend total and per hour
  likely?: boolean; // an app: the query names no app, it ran as its owner role, which the user does not hold
  kind: "person" | "service" | "system" | "app"; interactive: boolean; // the user's type; run from Snowsight, SnowSQL or the CLI
  ops?: string[]; // DDL: operationType (CREATE, REPLACE, ALTER, REFRESH, DROP)
  warehouses?: string[]; run_by?: string[]; // run_by: "procedure X" / "task T" (direct runs: none)
  rows_inserted?: number; rows_updated?: number; rows_deleted?: number; seconds?: number;
}
/** Sensitive data of one object used: columns, policies, and per user and role used what they see. */
export interface ActivitySensitive {
  object: string; sensitive: boolean; columns: string[]; whole: boolean; masking: Record<string, string[]>; row_policies: string[];
  people: { user: string; role: string; read: boolean; clear: string[]; masked: string[]; rows: "all" | "filtered" | "none" | "unknown" }[];
}
export type ActDim = "user" | "role" | "client" | "object";
/** Activity page: the whole account's table use in the last `days`. */
export interface AllActivityPage {
  view: View; available: boolean; reason: string | null; note: string | null; days: number; periods: number[]; last: string;
  work: { start: number; end: number };
  total?: number; reads?: number; writes?: number; ddl?: number; off?: number; daily?: { day: string; queries: number; off: number }[]; by_hour?: number[][]; hours?: boolean; // hours: false = an older snapshot without hours, off unknown
  dims?: Record<ActDim, { key: string; n: number }[]>; // the busiest 12
  n?: Record<ActDim, number>;
  cross?: { r: ActDim; c: ActDim; rows: string[]; cols: string[]; cells: number[][]; off: number[][] }; // the quiet rest: one "Other (n)"
  who?: { user: string; role: string; client: string; object: string; queries: number; read: number; write: number; ddl: number; off: number; last: string; kind: string; sensitive: boolean }[];
  who_total?: number;
  gone?: string[]; // names used but not in this snapshot (dropped since, or not granted): no page to open
  through?: Through; // reads through a view in the period, not in the counts above
}
/** Reads through a view (ACCESS_HISTORY BASE_OBJECTS_ACCESSED), apart from the direct counts. via: the object the query
 *  named, the first by name when it named several; null: it named none (an owner's-rights procedure). */
export interface Through {
  queries: number; n: number; via: { key: string | null; n: number }[];
  rows: { object: string; via: string | null; user: string; role: string; queries: number; days: number; last: string; daily: number[] }[]; // busiest 200
}
/** An object's readers in the activity window, direct and through a view, one row per user (both marks when both).
 *  thru: of n, the users with a read through a view. via.view null: the query named none (an owner's-rights procedure);
 *  between: the views in the middle, from the dependencies. daily / tdaily: direct / through queries per day, oldest first. */
export interface Readers {
  n: number; thru: number; head: string; // head: "N read it (M through a view)", the whole window
  rows: { user: string; kind: string; roles: string[]; direct: number; through: number; via: { view: string | null; between: string[] }[]; marks: string[];
    last: string; daily: number[]; tdaily: number[] }[];
}
/** Use of a view or table in the middle, inferred: no direct use, but views built on it (dependencies) were read. */
export interface Inferred {
  tops: { object: string; queries: number; users: number; last: string; path: string[] }[]; // path: this object first, the view read last
  capped: boolean; // the walk up the dependencies stopped early
}
export interface ActivityPage {
  view: View;
  what: "object" | "user" | "role" | "app" | "scope" | "warehouse"; // app: a Streamlit app's queries for its viewers;
  // scope: every object in a database or schema; warehouse: who ran queries on it (QUERY_HISTORY)
  kind?: string | null; // the object's type (TABLE, STREAMLIT, SCHEMA, WAREHOUSE, ...)
  app?: { can: Record<string, string>; opened: Record<string, { queries: number; last: string; likely: boolean }>; never: string[]; saw: Record<string, string[]>;
    runtime: Record<string, { queries: number; last: string; roles: string[]; people: string[] }> } | null; // runtime: the app's own runtime users (app kind); people: active in the same UTC hour
  warehouse?: { used: { user: string; queries: number; last: string }[]; unused: string[] };
  source?: string;
  name: string;
  user: string | null; // object page: only this user's use ("Access for")
  days?: number;
  work?: { start: number; end: number }; // business hours, local, Mon-Fri (WORK_HOURS); the tab shifts UTC to local
  available: boolean;
  admin?: boolean; // the person or role holds an admin role (rule 26 looks at its use)
  reason: string | null;
  note: string | null; // read, but partly (no client)
  first?: string;
  last?: string;
  daily?: number[]; // queries per day, oldest first
  by?: Record<ActivityKey, ActivityBy[]>;
  likely?: number; // queries of the rows marked likely
  housekeeping?: number; // an app: queries on itself and its version stage, left out
  rows?: ActivityRow[]; // first MAX_ACTIVITY of total
  total?: number;
  ddl?: ActivityRow[];
  findings?: { num: string; title: string; severity: Severity; grantee: string; detail: string }[];
  graph?: Graph | null; // user / role used -> grant path it has now -> object
  gone?: { user: string; role: string; object: string; action: string }[]; // used, but that role has no grant path now
  sensitive?: ActivitySensitive[];
  mark?: { sql: string; tf: string; ticket: string; tag: string; value: string } | null; // tag text for an untagged table
  query_sql?: string; // copy-only SQL: every query behind the tab, one by one
  section_sql?: Record<string, string>; // the SQL behind each section (tiles, client, kinds, matrix, ...), copy-only
  objects?: Record<string, { kind: string; sensitive: boolean }>;
  through?: Through; // reads through a view, not in the counts above
  inferred?: Inferred | null; // an object only: used through the views built on it (no direct use)
  readers?: Readers | null; // an object only: who read it, directly and through a view
  files?: FilesCard | null; // an object: its Files (stage, external table, pipe, loaded table)
  changed_by?: ChangedBy[]; // an object: who wrote or changed it
  file_cmds?: FileCmd[]; // a stage: LIST, REMOVE, PUT, GET, UNLOAD on it
  runs?: RunObject[] | null; // a procedure or task: the tables it reads and writes
  refs?: Refs;
}

/** A column's mark: tagged sensitive, maybe sensitive (copied from or into a tagged column, not tagged), or none. */
export type SensMark = "sensitive" | "maybe" | null;
export type MaybeFrom = { way: "from" | "into"; column: string };

/** One column hop (access.column_lineage): see Lineage["columns"]. */
export type ColHopRow = NonNullable<Lineage["columns"]>[number];

/** Column lineage page (server.collineage_page): picked tables, ticked columns (k = 1, 2, ...), a table-level graph. */
export type LinObject = { object: string; type: string | null; way: "upstream" | "downstream"; steps: number; pick: string;
  how: "defined" | "copied" | "joined"; path: string[]; fresh: Fresh | null; last: string | null; freq: string | null; loop?: boolean;
  active?: Active; pattern?: PatternPill | null; link?: FileLink["how"] | null; runs?: string[] };
export type Loop = { src: string; dst: string; how: string; last: string | null; path: string[] }; // path: the whole cycle, dst first and last

export interface ColLineagePage {
  view: View; names: string[]; days: number; max_tables: number; max_cols: number; reason: string | null;
  tables: { name: string; type: string | null; fresh: Fresh | null; columns: { name: string; up: number; down: number; mark: SensMark }[] }[];
  picks: { k: number; id: string; mark: SensMark }[];
  rows: (ColHopRow & { k: number; pick: string })[];
  graph: Graph | null;
  check_sql: string; // GET_LINEAGE text for the picked tables: run before dropping or changing them
  log_sql: string; // query log text: every query that read or wrote the picked tables (or the ticked columns)
  /** Picked tables none of which is on another's chain: a graph each, and what their lineages share (level from each). */
  graphs: { name: string; graph: Graph }[];
  apart: boolean; // a graph each by default: shared objects sit FOLD_AT levels apart or more from the picked tables
  relations: { src: string; dst: string; steps: number }[]; // dst is downstream of src, steps apart
  between: { n: number; shown: boolean } | null; // the objects between the picked tables: shown or folded into one box
  whole?: Graph | null; // columns ticked: the tables' whole lineage, with the ticked columns' dots and lines on it
  objects?: LinObject[]; // every object in the lineage, once, at its fewest steps from a picked one
  loops?: Loop[]; // the links that close a cycle
  common: { object: string; type: string | null; fresh: Fresh | null; levels: { pick: string; level: number | null }[] }[];
  act?: "active" | "inactive" | null; runs?: boolean; // the act= and runs= the answer applied
}
