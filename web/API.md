# JSON API: server.py

Contract between `server.py` (FastAPI, local version) and the React app in `web/`. The same JSON shapes feed the React
components inside Streamlit in Snowflake (`st_react.py`), so a component never knows which version it runs in.
TypeScript types: `web/src/api/types.ts` (keep both in step).

## Principles

- **Read-only.** Every endpoint is `GET`, except `POST /api/reload` and `POST /api/mine/load`. Nothing runs GRANT,
  REVOKE, CREATE, ALTER or DROP. The only write-like call is `CALL <ACCESS_SNAPSHOT>.SP_ACCESS_SNAPSHOT('AUTO')`
  (owner's rights), from `POST /api/reload` with `what=rebuild`. Fix texts (`iac`, `sql`) are text to copy, never run.
- **No logic in server.py.** Every number, path, rule and walk comes from `access.py` (the functions named per endpoint
  below). The server only picks, filters (the same filters for every page), renames to the JSON keys here, and adds
  `refs`. Page texts (headings, help) live in the React app.
- **Layout-free graphs.** Graphs are nodes, edges, lanes (depth) and groups. React Flow + ELK place them.
- **One lock.** `access.py` keeps its lookups in module globals. Every request runs
  `with LOCK: a.build(data, key); a.capped.clear(); payload = ...` and returns plain JSON. `build()` skips the work when
  the key is the same as the last build, so a run of clicks on one view costs nothing; switching between shared and mine
  rebuilds once.
- **Names are ids.** A node id is `a.uid(name, user)`: a user whose name is also a role's gets the suffix `" (user)"`.
  Every response that holds names carries `refs` (kind of every id it mentions, sensitive objects, disabled users), so
  chips and mini paths draw without extra calls.
- **Blank names.** An object whose own name is empty (`SALES.CORE.`) keeps that id; its `name` / `label` in titles,
  graph boxes, table rows and chips is `"(blank name)"` (`a.BLANK`, `a.own_name`).
- **Unknown kinds.** `access.py` is gaining database roles. The server maps `a.role_kind()` / `a.node_kind()` values
  to `NodeKind`: `"database"` -> `"database_role"`, `"database_role"` -> `"database_role"`, any other unknown value ->
  `"group"` with the raw value kept in `raw_kind`. Object types (`a.kinds`) pass through as strings; the UI falls back
  to a plain grey box for a type it does not know.
- **Errors:** `{"detail": "<code>", "message": "<plain words>"}` with HTTP 400 (bad param), 404 (name not in the data:
  `not_found`; `builtin_hidden`: an object of `check` or `who` that only Snowflake's built-in grants reach, shown with `builtin=1`), 409 (`mine_not_loaded`; `mine_unavailable` inside Snowflake, where the app has its owner's rights and `meta.mine_available` is false), 503 (`shared_unreadable` / `mine_unreadable`, message = `server.load_error()`: `a.line(error)`, plus "Set SNOWFLAKE_WAREHOUSE in .env ..." for 000606).

## Common query params

| Param | Values | Default | Meaning |
|---|---|---|---|
| `view` | `shared` \| `mine` | `shared` | Which data: the shared snapshot, or My access of this browser session |
| `builtin` | `1` | off | Keep Snowflake's built-in grants (see below); switching it rebuilds the lookups and rule checks |

**Snowflake built-in grants.** Grants Snowflake makes to every account through PUBLIC (fnmatch patterns `BUILTIN`,
default `SNOWFLAKE.*,SYSTEM_COMPUTE_POOL_*,SYSTEM$*`: the SNOWFLAKE.* database roles and their
functions / views, application role SNOWFLAKE.PUBLIC, system compute pools and warehouses). The learning role
(SNOWFLAKE_LEARNING_ROLE) is not among them: its grants count for everyone, only its link from PUBLIC is no rule 9 finding. `a.build(d, key, builtin=False)` leaves them out of every walk, count, table and rule
(kept in `a.hidden`); never rule 9 or 13 either way. Graphs (`a.graph_input`, the PUBLIC role graph) then show one
box `a.BUILTIN_NODE` = "Snowflake built-in (via PUBLIC)" under PUBLIC: kind `fold`, edge `PUBLIC -> box` class `use`
with the object count, note `("hidden", tooltip)`, info `{count: grants, noun: "built-in grants"}`. `builtin=1`
draws the real grants instead. `meta.builtin` tells what is hidden.

Every page endpoint accepts `view`. `review` is shared only (`400 shared_only` in mine). URL state of the React app
mirrors the page URL (`?page=user&name=...&depth=3&data=mine`), so links stay shareable; `data=mine` becomes `view=mine`.

## Data loading and caching

### Modes (meta.mode / meta.source)

Switches (`cache.config()`):

| `FAKE` | `SOURCE` | source | Shared data | My access |
|---|---|---|---|---|
| `1` | any | `fake` | `a.fake()` | `a.only(a.fake(), DEMO_USER)` |
| not `1` | `objects` (or `ACCESS_SNAPSHOT` set) | `objects` | `a.snapshot(query, WHERE)`, WHERE = `ACCESS_SNAPSHOT` or `SNOWFLAKE_DATABASE.SNOWFLAKE_SCHEMA` | `a.mine(query, WHERE.split(".")[0])` |
| not `1` | `direct` (default) | `direct` | `a.live(query)` | `a.mine(query, None)` |

The data is read once and kept until a refresh reads again (`cache.get`: memory, and locally a file in `CACHE_DIR`,
default `.cache/`); `meta.fetched_at` is when.

`query(sql)` runs on a fresh connection from `sf.connect()` per load, closed afterwards (as `app.with_query`).

### Shared data: one copy, until read again

- In memory: `{"data": dict, "at": epoch}`; locally also the file `shared_data.pkl` in `CACHE_DIR` (one shared copy per
  folder: another account or role gets its own `CACHE_DIR`; fake data keeps `cache.name(...)`). No expiry: **↻**
  (`POST /api/reload`) or Rebuild snapshot reads again. `CACHE_HOURS=0` keeps memory only, as inside Snowflake.
- Build key: `("shared", run["RUN_ID"], str(run["FINISHED_AT"]))`.
- A load error is kept for the request only (not cached): `503 shared_unreadable`, and the UI points to My access.

### My access: per browser session, until read again

- Cookie `ae_sid`: 32 random hex chars (`os.urandom(16).hex()`), set by `POST /api/mine/load`. `HttpOnly`,
  `SameSite=Strict`, `Path=/api`, `Max-Age` = `TTL` (86400). Not `Secure` locally (http://localhost).
- Server dict `MINE = {sid: {"data": dict, "key": ("mine", <random hex>), "user": str, "at": epoch, "cache_key": str}}`.
  `key` is random, so two sessions never share `a.build` lookups or rule findings.
- Every `view=mine` request: look up the cookie; missing or unknown -> `409 mine_not_loaded`. Found -> `a.build(data,
  key)` and answer from memory: no Snowflake call per click. An entry stays until Reload my access.
- Locally the read is also kept as `my_data.pkl` in `CACHE_DIR`, so a restart does not ask for another login;
  `POST /api/mine/load?fresh=1` drops it and reads again. No other browser session sees it: its build key is random.
  Inside Snowflake My access is off.

### Answers

- `serve()` keeps each JSON answer in `ANSWERS`, keyed by (data set, endpoint, parameters), up to `MAX_ANSWERS` (200,
  oldest dropped first). A repeat request is answered without `LOCK`, so users of a shared server or of the app in
  Snowflake don't wait for each other on pages already seen. A new run or a My access load has a new data key.
- `access.py` keeps its lookups in module globals, so computing a new answer still takes `LOCK`: one at a time.

### Per-data-set memo

Rule rows, sensitive set and edge breaks use `a.cached(...)` exactly as app.main does
(`a.cached("sens", a.sensitive)`, `a.cached("rows", a.rule_rows)`, `a.cached("ro", a.readonly_writes)`), so they are
computed once per build key.

## Shared shapes

```jsonc
// refs: kinds and marks of every id in the response
"refs": {
  "kinds": {"ENGINEER_01": "user", "F_ENGINEER": "functional", "HR.SC_W_PEOPLE": "database_role",
            "SALES.CORE.TBL_CUSTOMER": "object"},
  "types": {"SALES.CORE.TBL_CUSTOMER": "TABLE"},            // a.kinds for objects
  "labels": {"SALES.FUTURE_TABLE": "All future tables in SALES.CORE"},  // a.future_label, only when set
  "sensitive": ["SALES.CORE.TBL_CUSTOMER"],                // in a.sensitive()
  "disabled": ["OLD_USER_01"]                               // a.is_disabled
}
// a path: node ids from start to end (user/role ... holder, then the object when there is one)
"path": ["ENGINEER_01", "F_ENGINEER", "T_SALES_CORE_READ", "SALES.CORE.TBL_CUSTOMER"]
// a rule hit on a node or edge
{"num": "17", "severity": "High", "title": "Read-only role can write"}
// a banner
{"tone": "info" | "warn" | "bad", "title": "Dormant user: no login for 120 days", "lines": ["..."],
 "links": [{"label": "Rule 16", "page": "rules", "params": {"rule": "16"}}]}
// a risk strip line (RiskItem): server.subject_risks(name, user) / object_risks(obj), worst first, [] = no strip
{"severity": "bad" | "warn", "text": "Holds 2 admin roles: SECURITYADMIN directly; SYSADMIN via F_SECURITY", "n": 2,
 "link": {"label": "Admin holders", "page": "rules", "params": {"part": "admins"}},
 "table": {"cols": ["Admin role", "Path"], "rows": [["SECURITYADMIN", "ADMIN_01 > SECURITYADMIN"], ["SYSADMIN", "ADMIN_01 > F_SECURITY > SYSADMIN"]], "total": 2}}  // null: nothing to list
```

**Risk strip** (`risks` on `access`, `role`, `who`, `see` and `check`): what needs a look first, one line each, lists cut to
the first 3 names then `+N` (`RISK_TOP`). A person or role: admin roles held (with the first role on the way), account
privileges not through PUBLIC, sensitive objects read unmasked, their rule findings per severity, an admin default
role, dormant or disabled while holding roles, very broad access (at least 20 data objects and 25% of the account),
secondary roles ALL. An object: sensitive columns without masking that readers see in clear, grants to PUBLIC, people
who can change a sensitive object, stale readers, its findings, reached only through admin roles, not used in 90 days
yet readable by 3 or more users. Readers and writers leave out people Snowflake refuses (no USAGE on the database or
schema). `check` merges both, each line prefixed with its name; `who` sends `null` for the admin preset, `see` in My access. `table` is what a line opens in place: the first `RISK_ROWS` (10) rows, `total` all of them; `link` opens every one.

### Graph

```jsonc
{
  "title": "Role hierarchy, by depth",
  "header": "12 objects",               // graph_input()["header"] or a short count
  "level": "object" | "schema" | "database" | "type" | "summary",
  "note": "Summary: 14 roles between granted roles and grant holders are folded.",   // optional
  "full": false,                         // true: drawn in full although big; false + level "summary": ?full=1 draws all
  "selected": "F_ENGINEER",              // node to highlight (role page: the role), optional
  "lanes": [{"index": 0, "label": "User", "depth": null},
            {"index": 1, "label": "Depth 1", "depth": 1},
            {"index": 4, "label": "Objects", "depth": null}],
  "nodes": [{
    "id": "T_SALES_CORE_READ", "name": "T_SALES_CORE_READ",
    "label": "T_SALES_CORE_READ", "sub": null,          // object: own name + "▦ table · SALES.CORE" (app.node_label)
    "kind": "technical",                 // NodeKind, group kinds included
    "raw_kind": null,                    // access.py value when it was unknown
    "type": null,                        // object type for objects ("TABLE"), group: object type of a type-group
    "db": "SALES", "schema": "CORE",     // objects and groups (a.split_name), else null
    "lane": 2, "depth": 2,
    "badge": "D2 · also D3",             // a.notes() badge, "" when none
    "tip": "D2: ENGINEER_01 > F_ENGINEER > T_SALES_CORE_READ\nD3: ...",
    "marks": ["sensitive"],              // disabled | sensitive | bad
    "rules": [{"num": "3", "severity": "Low", "title": "READ held directly and through another role"}],
    "action": {"kind": "page", "page": "role", "params": {"name": "T_SALES_CORE_READ"}},
    "group": null,                       // GroupInfo for a combined box, see below
    "classes": ["read"]                  // roles: classes of their own grants (counts on a folded box); null otherwise
  }],
  "edges": [{
    "id": "F_ENGINEER>T_SALES_CORE_READ>inherit",
    "source": "F_ENGINEER", "target": "T_SALES_CORE_READ",
    "cls": "inherit",                    // inherit | inherit_db | read | write | own | use | manage | admin
    "privs": [],                         // privileges merged on this line (one line per class)
    "count": null,                       // objects behind an edge into a group
    "back": false,                       // source lane >= target lane: drawn as "also deeper" (dotted)
    "rules": [], "has": null, "lacks": null    // a.graph_info(): rule hits; Has / Lacks on arrows into one object
  }],
  "groups": {                            // expansion payload of every combined box, keyed by its node id
    "SALES.PIPELINE": {
      "kind": "schema_group", "label": "SALES.PIPELINE", "noun": "objects", "count": 8,
      "sensitive": 1, "findings": 3, "classes": ["read", "manage"],
      "nodes": [ /* GraphNode of each member, lane = the group's lane */ ],
      "edges": [ /* holder -> member edges that replace the edges into the group */ ],
      "truncated": 0,                    // members left out (over 1000): use the drill action
      "drill": {"kind": "drill", "schema": "SALES.PIPELINE"},  // or {"kind": "otype", "otype": "TABLE"}
      "lazy": false,                     // true: nodes and edges left out (see Lazy boxes)
      "ids": null                        // a lazy lane:<i> / lane:<i>:people box: its member names
    }
  },
  "src": null,                           // lazy boxes: the GET /api/graph params that draw this graph again
  "focus": null,                         // focus=<box>: {"id", "label", "access": FocusAccess | null}, see Focus
  "legend": {"kinds": ["user", "functional", "technical", "database_role", "object", "schema_group"],
             "edges": ["inherit", "inherit_db", "read", "manage"], "marks": ["sensitive"], "rules": true}
}
```

- **NodeKind**: `user`, `functional`, `technical`, `group`, `database_role`, `admin`, `object`, and the combined boxes
  `schema_group`, `database_group`, `type_group` (graph_input's `kinds`: schema | database | type-group),
  `fold` (`a.summary()` "⋯ N roles ⋯" box), `lane_group` (many roles of one lane in one box, folded by the component).
- **Styles** (from `ui.TOKENS`, `meta.tokens`): user pill, functional blue, technical coffee, group dashed amber,
  database role tab-corner grey-blue box with its database under the name, object grey, admin red; account privileges
  red (edge `admin`). Edge `inherit_db`: a role link whose target is a database role (grey-blue, dotted double line).
- **Edges** come from graph_input / down_graph / role_graph / object_graph tuples: `(a, b)` -> `inherit` (or
  `inherit_db`); `(a, b, cls, privilege)` -> one edge per `(a, b, cls)` with `privs` merged; `(a, b, cls, privilege, n)`
  (into a group) -> `count` = max n.
- **Actions** (what a click does; the Streamlit wrapper turns the same action into a URL):
  `{"kind": "page", "page": "user"|"role"|"object"|"check", "params": {...}}`, `{"kind": "expand", "group": id}`
  (combined box: swap it for `groups[id].nodes` / `.edges`, click again to fold), `{"kind": "drill", "schema": "DB.SCH"}`,
  `{"kind": "otype", "otype": "TABLE"}`, `{"kind": "full"}` (fold box: reload with `full=1`).
  Rules as in `app.node_href`: schema/database/type-group boxes -> `expand` (with `drill` / `otype` in the group);
  fold -> `full`; on the user page an object -> Can they? for this user; else the node's own page.
- **Tab graphs** (Privileges tabs): at most 12 object boxes (`a.MAX_OBJECTS`), else objects combine into one
  `database_group` per database (`group.nodes` = its objects). Over `MAX_OBJECTS` rows only the shortest path of each
  row is drawn (as `app.tab_graph`).
- **Folding in the component** (`graphs.ts` `foldRoles`, every graph): 6+ database roles of one database in one lane
  become one box ("DW · 9 database roles", badge "3 read · 3 write · 3 manage" by the strongest class of each role's
  own grants), as do 6+ group roles; a lane still over 24 boxes folds the rest into one `lane_group`. Folded lines carry
  counts. Opening a box with over 24 members draws buckets instead (`buckets`): objects by schema, then type; roles by
  kind and database; then name ranges.
- **Lazy boxes** (User, Role, Object, Access graph and the tab graphs, `server.LAZY`): over 300 members and boxes in
  all, every combined box goes out with its counts only (`lazy: true`, `nodes` / `edges` empty) and the graph carries
  `src`; a lane over 24 roles (`server.MAX_LANE`) also goes out as one lazy `lane_group` box `lane:<i>` whose `ids` name
  its roles, and a lane over 24 people as `lane:<i>:people` (noun `people`; PUBLIC brings every user to the Object and
  Role pages) (lines of other boxes end at it, `graphs.ts expand`), lines into it counting them. Opening a lazy box asks
  `GET /api/graph?<src>&group=<box id>`, which answers that `GraphGroup` in full (`lazy: false`, at most 1000 members).
  A big user's graph went from 19 MB (27k member nodes) to under 0.1 MB. A crowded lane folds on the server in any
  graph, small ones too (276 people under PUBLIC), not only over 300 boxes.
- **Focus** (`focus=<node id>` on `user`, `role`, `object`, `check`, `map`, `activity` and `graph`; `server.narrow`):
  only the lines through one box, worked out before anything folds, so a big account sends only those. A combined box
  opens into its members first (over 12 objects they box again per schema); a member picked inside an opened box opens
  that box with only the member on it; a folded lane `lane:<i>` draws its members; a summary fold whose own lines do
  not reach its members stays one box. Boxes on the way keep only the members those lines reach, and a role fed only
  through a folded box keeps its way in. `graph.focus`: `{"id", "label", "access"}`, `access` = `server.focus_access`
  for a database, schema or object (`{"type", "people", "roles", "levels": [{"level", "word", "n"}]}`, as the Object
  page's Who tab counts, most first), null for a role or a box. A focus not drawn: the whole graph and a `note`. Lazy
  boxes of a focused graph carry `focus` in `src`. In the web app the page URL keeps it as `focus=` (the page's main
  graph), `tfocus=` (a Privileges tab diagram) or `afocus=` (the Activity graph); each is sent as `focus=` to the call
  that draws that graph, never to the page's own call. Show all drops them.

## Endpoints

### GET /api/meta?view=

Mode, run, warnings and constants for the frame (sidebar, nav, legends). Producer: `a.run`, `a.cached("rows",
a.rule_rows)`, `a.cached("sens", a.sensitive)`, `a.governance_kpis()`, constants of `access.py` and `ui.py`.
Answers even when the data is not loaded (`loaded: false`, no run). `cache_hours`: `CACHE_HOURS` when copies are
kept in `.cache/`, else 0 (the My access card says where your access is kept).

```json
{
  "mode": "fake", "source": "fake", "where": "", "view": "shared", "loaded": true,
  "run": {"run_id": "fake", "finished_at": "2026-11-02 07:00", "when": "2026-11-02 07:00 UTC · 13 h ago", "old": false},
  "sources": {"all": "fake data"},
  "notes": [{"key": "usage", "title": "query history: last 7 days only", "meaning": "...", "raw": "..."}],
  "mine": {"loaded": false, "user": null, "loaded_at": null, "expires_at": null},
  "pages": [{"key": "user", "label": "User", "group": "access"}, {"key": "rules", "label": "Risks & fixes", "group": "risk"},
            {"key": "review", "label": "Review & sign-off", "group": "govern"}],
  "default_user": "ENGINEER_01",
  "prefixes": {"func": "F_", "tech": "T_"}, "admin_roles": ["ACCOUNTADMIN", "..."], "build_roles": ["F_DEPLOY"],
  "limits": {"max_paths": 200, "max_objects": 12, "max_hops": 50, "dormant_days": 90, "max_depth_rule": 5},
  "read_privs": ["OWNERSHIP", "SELECT"], "sensitive_tags": "PRIVACY_CATEGORY=...",
  "rules": [{"num": "1", "title": "...", "why": "...", "severity": "Medium", "area": "Role model", "spot": "shortcut",
             "meaning": "...", "fix": "..."}],
  "governance": {"Row access policies used": "2 tables", "Masking": "5 columns", "Tags": "not used"},
  "tokens": {"light": {"...": "ui.TOKENS"}, "dark": {}}, "help": {"Depth": "ui.HELP"},
  "type_icon": {"TABLE": ["▦", "table"]}, "pclass": {"read": "Read"},
  "builtin": {"label": "Snowflake built-in (via PUBLIC)", "grants": 364, "objects": 351,
              "roles": ["SNOWFLAKE.CORTEX_USER", "SNOWFLAKE.PUBLIC", "..."]},
  "what_if_ops": ["revoke_role_from_user", "revoke_role_from_role", "revoke_priv", "drop_role", "empty_public"]
}
```

`builtin`: `a.builtin_info()`, the built-in grants left out (null with `builtin=1` or when there are none).

`notes` titles and meanings: `app.note_info(key, source, view)`; `old`: snapshot older than 24 h (`app.snap_time`).
`governance` is shared only (null in mine). `pages` leaves out `review` in mine.

### POST /api/reload

Body `{"what": "load" | "page" | "rebuild"}`. `load`: read the shared data now, the parts still missing (with
`SOURCE=direct` on Snowflake every shared request answers 409 `shared_not_loaded`, also in `meta.error`, until this click,
a copy in memory or `.cache/`, or the parts kept); answers when done. While any load runs, a shared request that would
have to wait answers 409 `shared_loading` at once (also in `meta.error`): the app shows the load log and asks again.
`page` (Read Snowflake again) and `rebuild` (snapshot: `CALL <WHERE>.SP_ACCESS_SNAPSHOT('AUTO')` first) read every part
again under a key of their own, build it, then swap it in (`server.refresh` / `renew`). Locally they run in a thread and
answer at once: `{"ok": true, "started": true, "job": <id>, "result": null, "message": "Reading Snowflake in the
background."}`, the pages keep the data they have meanwhile, and `/api/progress` `job` says how it ends. Inside Streamlit
(`server.BACKGROUND = False`) they answer when done: `{"ok": ..., "result": <the procedure's JSON or null>, "message":
"..."}`. A second refresh while one runs: `ok: false`. Fake: `page` drops the cache; `rebuild` -> `{"ok": false, "message":
"Demo: the CALL runs only on Snowflake (not FAKE=1)."}`. `run.py --build`: `ok: false` with why.

### GET /api/progress?view=

What the read from Snowflake running now is doing (the latest of `view`, any when left out): `{"running": true, "view":
"shared" | "mine", "lines": [{"t": 12.4, "text": "SHOW GRANTS TO ROLE: 340 of 2,000"}], "job": ...}`, `t` = seconds since
it started, the last 200 lines; idle: `{"running": false, "view": null, "lines": [], "job": ...}`. `job`: the last
background refresh, `{"id", "what", "state": "running" | "done" | "failed", "ok", "message"}`, null before any. Never
starts a load. The app asks about once a second while a load or refresh runs; inside Streamlit `st_react.shown()` writes
the same lines above the app (Python is busy then). Producer: `server.progress()`, lines from `a.say()`.

### POST /api/mine/load

Reads the logged-in user's own access (see sessions; `?fresh=1` reads Snowflake again, else the cached copy), sets `ae_sid`. Answer: `{"loaded": true, "user": "ENGINEER_01",
"loaded_at": "...", "expires_at": null, "notes": [...]}` (`expires_at` always null: kept until read again). Producer: `a.mine()` / `a.only()`.

### GET /api/mine

`{"loaded": bool, "user", "loaded_at", "expires_at"}` for the cookie, no Snowflake call.

### GET /api/home?view=

Home. `loads` (shared, null without activity; `server.home_loads()`): Loads to look at counted by the worst flag
(`total`, `failed`, `missed`, `other`, `days`) and the first five `LoadAlert` rows. Shared data names no person until one is picked (`me` null); `view=mine`: `me` = the signed-in user with
`counts` (their read / change / own ladder). Shared only (null in mine): `risks` (findings per severity),
`per_rule` (findings per rule number), `rule_sev` (per severity, then rule), `subjects` (distinct people and roles per
severity), `act_first` (Critical, then High rules, fewest findings first, the first 5: `num`, `severity`, `title`,
`findings`, `subjects`, the first 20 `names` as `{id, kind}`), `skipped` (rules that did not run, as on `/api/rules`),
`protection` (rule 6 findings `unmasked` with the distinct columns `unmasked_names` `[{object, column}]` and
`unmasked_columns`, dormant readers `dormant` / `dormant_names`, `tagged`, `masked`, `row_tables`; the row-policy tables
are listed on Sensitive data) and `cards`. `counts` (users, roles, objects, sensitive objects) in both.

`cards` (`server.home_cards()`, once per data set, the first 20 names of each part):

| Key | Holds |
|---|---|
| `admins` | admin holders: `total`, `service`, `by_role` `[{role, people}]`, `account_only` (account privileges, no admin role), `names` / `service_names` `[{user, role, login}]`, riskiest first |
| `stale` | disabled, dormant or never logged in, still holding roles: `total`, `by_status`, `of_status` (all users per status), `names` |
| `people` | users `by_status`, `service` |
| `roles` | roles per kind |
| `objects` | `by_type` `[{type, n}]`: the first 6 types, then `Other` |
| `depth` | `a.depth_counts()`: users, objects, schemas and databases per deepest chain depth, 0 where none |
| `biggest` | the 6 biggest `schemas` and `databases` by object count, `n_schemas`, `n_databases` |
| `activity` | `ok`, `reason`, `users`, `daily` queries over the last 60 days |
| `objuse` | Object activity at 90 days: `ok`, `notes`, `unused` (no use in 90 days), `new`, `unused_new`, `types` `[{type, buckets}]`, `nodata` (types with no history), `read_only`, `write_only` |
| `changes` | What changed: `counts` (`all`, `gain`, `lose`, `risk`, `sensitive`) and `high` once a compare is made (Home never compares: `counts` null until then), `before`, or `reason` when no earlier snapshot is kept |

### GET /api/access?view=&user=|role=&filter=&kinds=&q=&otype=&usage=0&cell=&min=&hq=&sort=risk|name&group=none|schema|type&offset=0&limit=50

A person or a role (My access with `view=mine`): `who` (name, kind, type, status, last login, default role, `default_warehouse`, a role's `owner` roles, holders),
`counts` (read, change, own, runnable, account powers, admin, sensitive, schemas, usage), `objects` (one page of the
data list, one row per object at its highest level: privileges, level, path and number of paths, holder role,
sensitive columns, findings), `total` (rows that match the list filters), `data` (rows before them), `offset`,
`limit`, `types` (object types in the list, most first: the Type filter), `groups` (`group=`: rows per group over
every page), `runs` / `powers` (things they can run, powers over the account: the first 250 of `runs_total` /
`powers_total`), `heat` (the riskiest schemas: `schema` `DB.SCHEMA`, its `database` and `name` apart, counts read / change / own / sensitive; `hq=` filters by name, with `heat_total`), `why` (the role tree that
gives it, `kids` the first of `kids_total`; `why_more`: a role's holders past those listed), `roles`, `deepest`,
`admin_roles` (admin roles held; a role: itself too), `risks` (the risk strip) and `refs`. An unknown role answers
`404`.

List filters (as the list's controls): `filter=read|change|own|multi`, `kinds=read,dml,ddl,execute` (the access-kind chips: any combination, empty = all; a row stays when any of its privileges is of a picked kind, `a.access_kind`; `execute` also lists what they can run), `q` (in the name), `otype` (one object type), `usage=1` (with database /
schema USAGE), `cell=<DB.SCHEMA>&min=read|change|own|sensitive` (a heat cell), `sort=name` (else riskiest first),
`group=schema|type` (rows of a group kept together). The whole list (entries, findings, counts, heat) is worked out
once per data set and subject; each page picks from it. `GET /api/access.csv` with the same params: every matching row.

### GET /api/find?q=&limit=20&view=

Global search over users (as `a.uid` ids), roles and objects. Producer: `a.search(q, names)` with
`names = [a.uid(u, True) for u in a.users] + a.roles + a.objects`. `answer`: one line per hit, for a person or role
"reads N · changes N · owns N" (`a.reach_counts`, reach only, the same numbers as the Access screen), for an object the
people with access.

```json
{"items": [{"id": "ENGINEER_01", "name": "ENGINEER_01", "kind": "user", "kind_label": "User · person",
            "type": null, "sensitive": false, "page": "user", "answer": "reads 6 · changes 5 · owns 2"},
           {"id": "SALES.CORE.TBL_CUSTOMER", "name": "SALES.CORE.TBL_CUSTOMER", "kind": "object", "kind_label": "Table",
            "type": "TABLE", "sensitive": true, "page": "object", "answer": "8 people have access"}], "total": 2}
```

### GET /api/list?what=users|roles|objects|types|databases|role_holders|user_holders|direct_holders|starters[,...]&of=&type=&role=&q=&limit=&view=

`what=starters&of=users|roles|objects|lineage` (`server.starters()`): where an empty picker starts, six items with a
`note` saying why: the people or roles with the most findings, the sensitive objects most people can read, the tables
that feed the most others.

Picker options. users: `a.users` (+ type, status); roles: `a.roles` (+ kind); objects: `a.objects` (`type=` one
object type, + type); types: `sorted(set(a.kinds.values()))`; databases: database names of `a.objects`, kept once per
data set (the Compare and Review pickers search it, so those pages send only the one picked); role_holders /
user_holders: roles or users that reach `role=`, direct first (What if); direct_holders: who holds `role=` by its own
grant (the Role page's cut picker).
`what` takes a comma list (`users,roles` for a person-or-role picker). `q` filters and ranks the items as Find does
(`a.search`); `limit` caps the answer. The pickers search here as you type (50 at a time) instead of downloading
every name. Answer: `{"items": [{"id", "name", "kind", "type", "status"}], "total": n}` (`total` before `limit`).

### GET /api/user?view=&name=&roles=all|default&depth=&dataonly=1&schema=&otype=&on=&priv=

User page. In mine, `name` is ignored (always `a.users[0]`). `depth`: empty = no limit, else 1/3/5/10.
`dataonly=1` (default) hides USAGE on databases and schemas from every tab but Usage.

Producers: `a.grants(u, True, default_only, limit)` (rows), `a.reach(...)` (roles held, granted and database roles),
`a.admin_paths(...)`, `a.account_privs(...)`, `a.profile`, `a.status`, `a.login_days`, `a.is_dormant`,
`a.scopes`/`a.in_scope`, `a.priv_cat`, `a.paths_note`, `a.data_views(u, True)`, `a.sensitive_reach(u)`,
`a.used_roles(u)`, `a.used`, rule rows (`a.cached("rows", a.rule_rows)`) for the findings banner, and the graph from
`a.graph_input(...)` (+ `a.too_big` / `a.summary` unless `full=1`) or `a.down_graph(u, rows)` when `on` or `priv` is set.

```jsonc
{
  "view": "shared",
  "user": {"id": "ENGINEER_01", "name": "ENGINEER_01", "type": "PERSON", "status": "active", "disabled": false,
           "service": false, "default_role": "F_ENGINEER", "secondary_roles": "All", "default_warehouse": "WH_DEV",
           "last_login": "2026-10-30 08:12", "last_login_text": "2026-10-30 08:12 · 3 days ago", "login_mark": "",
           "login_days": 3},
  "filters": {"roles": "all", "depth": null, "dataonly": true, "schema": "", "otype": "", "on": "", "priv": "",
              "privileges": ["SELECT", "USAGE"]},   // the object picker (on=) searches GET /api/list?what=objects
  "banners": [{"tone": "info", "title": "3 grants hidden in this mode", "lines": ["..."]}],
  "findings": [{"num": "19", "severity": "Medium", "title": "EXECUTE TASK held by a person or consumer role",
                "grantee": "ENGINEER_01", "kind": "user", "details": ["EXECUTE TASK via ..."]}],
  "findings_total": 4,
  "kpis": {"privileges": 29, "objects": 21, "paths": 33, "multi": 3, "roles": 11, "roles_direct": 3, "deepest": 3,
           "sensitive": 2, "sensitive_known": true, "admin_roles": 0, "account_privs": 1},
  "account": {
    "admin": [{"role": "SYSADMIN", "path": ["ENGINEER_01", "F_PLATFORM", "SYSADMIN"]}],
    "privileges": [{"privilege": "EXECUTE TASK", "path": ["ENGINEER_01", "F_ENGINEER", "T_SALES_PIPELINE_EXECUTE"],
                    "via_public": false}],
    "public": ["VIEW LINEAGE"]           // "via PUBLIC: every user has these" (grouped in the Account tab)
  },
  "graph": { /* Graph */ },
  "tabs": [{"key": "account", "label": "Account", "count": 1}, {"key": "granted", "label": "Granted roles", "count": 9},
           {"key": "database_roles", "label": "Database roles", "count": 2}, {"key": "usage", "label": "Usage", "count": 6},
           {"key": "warehouses", "label": "Warehouses", "count": 1}, {"key": "execute", "label": "Execute", "count": 4},
           {"key": "read", "label": "Read", "count": 8}, {"key": "write", "label": "Write", "count": 3},
           {"key": "own", "label": "Own", "count": 2}, {"key": "manage", "label": "Manage", "count": 1},
           {"key": "all", "label": "All", "count": 29}],
  // privilege rows: GET /api/privs, a page at a time
  "roles": [{"role": "F_ANALYST", "kind": "functional", "tab": "granted", "depth": 1, "direct": true,
             "path": ["ENGINEER_01", "F_ANALYST"], "count": 1, "admin": false}],
  "multi": {"rows": [{"privilege": "SELECT", "cls": "read", "object": "...", "depth": 2, "path": ["..."]}],
            "total": 7, "shown": 7},     // paths of rows with count > 1: the first 300 listed, total counts them all
  "can_read": [ /* DataView, shared only */ ],
  "sensitive": {"known": true, "roles": ["F_ANALYST"], "rows": [ /* SensitiveReach */ ]},
  "granted": [{"role": "F_ANALYST", "kind": "functional", "default": false, "used": {"queries": 41, "last_used": "..."},
               "used_text": "41 queries · 2026-10-31"}],
  "usage": {"days": 30, "source": "ACCOUNT_USAGE", "readable": true,
            "rows": [{"kind": "ROLE", "name": "F_ANALYST", "queries": 41, "last_used": "2026-10-31 09:00"}]},
  "capped": [],                          // a.capped after the page: walks cut at MAX_HOPS
  "refs": { /* Refs */ }
}
```

**Privilege tabs** (row `tab`): `account` if type is ACCOUNT; `warehouses` if type is WAREHOUSE; otherwise
`a.priv_cat(privilege, type)` -> `usage | read | write | execute | own | manage`; `hold` (USAGE on a role)
-> `database_roles` when the role is a database role, else `granted`. Granted roles and Database roles tabs list
`roles` rows (from `a.reach`) by their `tab`. The Account tab lists `account` (admin roles first, then account
privileges, `via PUBLIC` grouped) plus `privileges` rows with `tab: "account"`. A tab with count 0 is left out
(All stays). Each tab's diagram: `GET /api/graph?of=user-tab`. The `usage` card's `takes` (objects removing an
unused role takes away) is `a.loses_objects`, counted once per data set, user and role.

### GET /api/privs?<the user page's params>&tab=&q=&sort=&dir=1|-1&offset=0&limit=50

User page, one Privileges tab's table, paged on the server (a big user has 200k privilege rows): one row per object
of the tab (as `components/tabs.ts byObject`: the strongest access, every grant, the shortest path and up to 4 more).
`q`: every word in some column; `sort`: a column key (`object`, `type`, `access`, `grants`, `holder`, `depth`,
`count`, `path`; default `depth`). `limit` at most 1000. `GET /api/privs.csv` with the same params: every row.

```jsonc
{"rows": [{"object": "SALES.CORE.TBL_CUSTOMER", "label": "SALES.CORE.TBL_CUSTOMER", "type": "TABLE", "access": "read",
           "grants": ["SELECT"], "holder": "T_SALES_CORE_READ", "depth": 2,
           "path": ["ENGINEER_01", "F_ANALYST", "T_SALES_CORE_READ", "SALES.CORE.TBL_CUSTOMER"], "more": [],
           "count": 2, "sensitive": true}],
 "total": 21, "offset": 0, "limit": 50}
```

The Role page's Privileges tables use the same endpoint with `of=role` and the role page's params (`name`, `depth`,
`schema`, `otype`, `sensitive`): one row per object the role reaches; `privs.csv?of=role` every row.

### GET /api/role?view=&name=&depth=&users=0&sensitive=0&schema=&otype=&cut=&lacks=&full=&focus=

Role page. Producers: `a.role_stats(r, limit)`, `a.holds_of(r)`, `a.held(r, limit)`, `a.grants(r)` (effective),
`a.reach(r)` (roles held), `a.readonly_writes(r)`, `a.admin_paths(r)`, `a.account_privs(r)`, `a.has_lacks(r, o)`,
`a.valid_privs(t)`, `a.loses(...)` and `a.fix_text([a.role_edge(...)])` for `cut`, `a.data_views(r, False)`; graph from
`a.role_graph(r, up, ro)` merged with `a.graph_input(r, ...)` as `app.role_graph_card`. `risks`: the risk strip of
the role (`server.subject_risks(r, False)`).

```jsonc
{
  "role": {"id": "F_ANALYST", "name": "F_ANALYST", "kind": "functional", "owner": ["F_DEPLOY"], "admin": false},
  "filters": {"depth": null, "users": false, "sensitive": false, "schema": "", "otype": "", "cut": "", "lacks": "",
              "cuts": ["GRP_ANALYSTS", "ANALYST_01"], "cuts_total": 2, "gaps": ["DELETE", "INSERT"]},  // cuts: first 300
  "kpis": {"privileges": 0, "future": 0, "effective": 14, "above": 2, "above_direct": 1, "users": 6,
           "users_direct": 2, "farthest": 3, "sensitive": 2, "holds_roles": ["T_SALES_CORE_READ"]},
  "scope_kpis": null,                    // with ?schema=: {direct, effective, objects, holders, sensitive}
  "banners": [], "findings": [], "findings_total": 0,
  "readonly_writes": [{"object": "...", "privileges": ["INSERT"], "holder": "...", "inherited": true, "how": "name",
                       "read_only": 9, "objects": 10}],
  "account": { /* as user */ },
  "graph": { /* Graph: lanes "Users", "Held by · D3", ..., "Depth 1 · Selected role", "Holds · D2", ...; selected = role */ },
  "held_by": {"rows": [{"grantee": "ANALYST_01", "id": "ANALYST_01", "kind": "user", "kind_label": "User · person",
                        "status": "active", "depth": 2, "direct": false, "only_via": ["GRP_ANALYSTS"],
                        "path": ["ANALYST_01", "GRP_ANALYSTS", "F_ANALYST"], "count": 1,
                        "loses_it": false, "loses": [["SELECT", "SALES.CORE.TBL_CUSTOMER"]]}],  // first 50 users + 50 roles
              "total": 6, "users": 4, "roles": 2,  // the table: GET /api/held
              "revoke": null},           // with cut: {"grantee", "lost": 3, "users": 2, "iac": "...", "sql": "..."}
  "holds": {"types": [{"type": "TABLE", "privs": ["OWNERSHIP", "SELECT", "INSERT"],
                       "rows": [{"object": "...", "name": "...", "cells": {"SELECT": "direct" , "INSERT": "lacks",
                                 "OWNERSHIP": "lacks"}, "text": "SELECT but not INSERT"}]}],
            "other": [{"privilege": "CREATE TABLE", "cls": "manage", "type": "SCHEMA", "object": "...", "name": "..."}],
            "count": 3, "objects": 2},   // cell: direct | inherited | owner | lacks
  "tabs": [ /* as user; the rows: GET /api/privs?of=role, the diagrams GET /api/graph?of=role-tab */ ],
  "roles": [ /* ReachRow: roles it holds */ ],
  "can_read": [ /* DataView, shared only */ ],
  "capped": [], "refs": {}
}
```

Admin role: `admin: true`, no effective privileges or roles listed, a `bad` banner. An admin role nobody holds:
`404 not_found` with `message` pointing to People with admin roles on Risks & fixes. The role's walks (`role_ctx`, held by, stats) are
kept once per data set and filters.

### GET /api/held?<the role page's params>&tab=users|roles|all&group=1&q=&sort=&dir=1|-1&offset=0&limit=50

Role page, held by, paged on the server (PUBLIC is held by every user): `{"rows": [HeldRow], "total", "offset",
"limit"}`. `sort`: a column key (`g` grantee, `k` kind, `s` status, `d` depth, `n` paths, `l` if revoked, `path`;
none: shortest chain first). `GET /api/held.csv` with the same params: every row. `group=1`
(`server.fold_same_path()`): three or more people holding the role by the same path are one row, `grantee` "14
people", `members` the names, `status` their counts ("1 dormant, 11 active").

### GET /api/object?view=&name=&type=&priv=&active=0&users=0&m_offset=0&limit=50

Object page. Producers: `a.object_stats(o, t, priv)`, `a.admin_holders()` + `a.from_user`, `a.matrix(o, t, priv=)`,
`a.grantees(o, t)`, `a.object_graph(o, t, shown, users)`, `a.tags_of(o)`, `a.policies_of(o)`, `a.tag_rules()`,
`a.tag_hit`, `a.sensitive_cols(o)`, `a.split_users(a.readers(o), a.admin_users())`, `a.policy_text(p)`,
`a.data_view(...)` (matrix cells and What each role sees), `a.valid_privs(t)`.

```jsonc
{
  "object": {"id": "SALES.CORE.TBL_CUSTOMER", "type": "TABLE", "database": "SALES", "schema": "CORE",
             "name": "TBL_CUSTOMER", "sensitive": true, "privileges": ["OWNERSHIP", "SELECT", "INSERT"]},
  "filters": {"type": "TABLE", "priv": "", "active": false, "users": false},
  "kpis": {"people": 9, "disabled": 1, "service": 1, "admin": 2, "read": 7, "write": 2, "own": 1,
           "roles": 6, "direct": 3, "owners": ["T_SALES_CORE_OWNER"], "deployers": ["DEPLOY_SVC"],
           "owner_note": "", "longest": 4},
  "admin_paths": [["ADMIN_01", "ACCOUNTADMIN"]], "admin_users": 1, "admin_total": 1,  // paths: the first 20
  "sensitivity": {"object_tags": [{"label": "SENSITIVITY=PII", "origin": "inherited from schema SALES.CORE",
                                   "sensitive": true}],
                  "row_policies": [{"name": "...", "args": "REGION", "text": "...", "from_text": true}],
                  "columns": [{"column": "EMAIL", "tags": [{"label": "...", "sensitive": true}], "semantic": "EMAIL",
                               "masking": ["MP_EMAIL"], "clear_for": [{"role": "F_HR", "how": "session"}],
                               "clear_known": true, "unmasked_everyone": false}],
                  "policy_text": {"MP_EMAIL": "CASE WHEN ..."},
                  "readers": {"people": 9, "admin": 2, "service": 1}} ,   // null when no tag or policy
  "matrix": {"privs": ["OWNERSHIP", "SELECT"], "sensitive_cols": ["EMAIL"], "row_policy": true,
             "rows": [{"user": "ANALYST_01", "type": "PERSON", "status": "active", "admin": [], "real": true,
                       "cells": {"SELECT": {"has": true, "owner": false, "depth": 3, "count": 1, "title": "SELECT via ..."}},
                       "seen": {"EMAIL": {"state": "masked", "reason": "..."}}, "rows_state": {"state": "all", "reason": "..."},
                       "via": [{"classes": ["read"], "roles": ["GRP_ANALYSTS"], "holders": ["T_SALES_CORE_READ"]}],
                       "depth": 3, "paths": 1, "path": ["..."], "admin_paths": []}],   // admin_paths: admin rows only
             "total": 9, "offset": 0},   // rows: one page (m_offset=, limit=; limit=0 every row, the CSV)
  "graph": { /* Graph: lanes Users, Depth n ... Depth 1 · Grant holders, Object */ },
  "sees": {"cols": ["EMAIL"], "row_policy": true,
           "rows": [{"role": "F_HR", "rows": {"state": "all", "reason": "..."}, "columns": [{"column": "EMAIL", "state": "clear", "reason": "..."}]}]},
  "tabs": [{"key": "read", "label": "Read", "count": 7}, {"key": "write", "label": "Write", "count": 2},
           {"key": "own", "label": "Own", "count": 1}, {"key": "all", "label": "All", "count": 10}],
  "grantees": {"total": 10, "users": 8, "roles": 2},   // the rows: GET /api/grantees
  "capped": [], "refs": {}
}
```

Grantees are merged per (grantee, kind, path) as `app.object_page`; their `tabs` (categories of their privileges, same
mapping as the user page) drive the category tabs. `active` drops disabled users; `users` keeps only chains that end
at a user (graph and grantees). `sees` and `sensitivity` are shared only (null in mine). The object's rows
(`object_ctx`: matrix, grantees, stats, graph input) are kept once per data set and filters.

### GET /api/grantees?<the object page's params>&tab=&by=rows|groups&q=&sort=&dir=1|-1&offset=0&limit=50

Object page, who has access, paged on the server. `by=rows`: GranteeRow (one per grantee and chain, merged per
privilege), `sort` a column key (`g`, `k`, `s`, `p`, `d`, `n`, `path`). `by=groups`: users who come in through the
same chain with the same privileges as one group, every role its own group (as `components/Grantees.tsx
groupGrantees`), most users first; a group lists its first 100 users (`count` all of them):

```jsonc
{"rows": [{"key": "GRP_ANALYSTS>F_ANALYST>...|SELECT", "entry": "GRP_ANALYSTS", "chain": ["GRP_ANALYSTS", "..."],
           "users": [{"grantee": "ANALYST_01", "id": "ANALYST_01", "status": "active"}], "count": 2, "role": null,
           "privileges": ["SELECT"], "cls": "read", "depth": 3, "status": {"active": 2}}],
 "total": 4, "offset": 0, "limit": 50, "users": 8, "roles": 2}
```
`GET /api/grantees.csv` with the same params: every row of the tab.

### GET /api/who?view=&name=|preset=admin&kinds=&act=&runs=

Screen 2 (page key `object`): who has access to one object, or with `preset=admin` who holds an admin role.
`access.who_has` / `admin_access` / `same_paths` / `column_view`. `risks`: the object's risk strip
(`server.object_risks`), null for the admin preset.

```
{ view, object: { id, preset, type, database, schema, name, sensitive, tags[], columns (sensitive count), masking[],
                  row_policies[], owners[], owner_note },
  by_role,   // the Columns section has By role (sees on /api/object)
  people: [{ name, id, level: admin|own|change|read|use|names, privileges[], path, first, holder, ways, depth,
             admin[], status, service, days, login, mark, columns: [{ column, state, reason }] }],
  roles:  [{ name, kind, level, privileges[], path, first, holder, ways, depth, users }],
  groups: [{ level, privileges[], route[], names[] }],   // people with the same route ("12 people via PUBLIC")
  counts: { levels: {level: n}, people, roles, disabled, dormant },
  columns: [{ column, tags[], sensitive, policies[], clear[], masked[], unknown[] }],
  used,      // {days, total, users, rows: [{user, app, role, how, queries, last, objects}]} (a.used_by; how as in /api/check
             // used_anyway): used it in the window, no grant reaches them; first 200, never in people, counts or the CSV;
             // SYSTEM left out; null for the admin preset, in mine, or when the activity is not read
  builtin,   // a.builtin_on: {grants, roles[]} left out on the object or its database and schema; null when none
  default_user, refs, kinds,    // kinds: the access kinds asked for, in order (read, dml, ddl, execute), [] = all
  active, files, links, runs, changed_by }   // see below
```

Files, patterns and runs (shared data only; `server.object_extra`, `server.files_card`):
```
active: { state: "active"|"inactive"|"unknown", last, text } | null,   // a.active: read in the last USE_DAYS (180) days
files: { rows: [{ day, object, kind, source: REGISTRATION|COPY|DIRECTORY|PIPE, action, target, via, files, bytes, rows,
                  last, hours: {UTC hour: files}, danger }],              // a.files_of, newest first, up to MAX_ACTIVITY of total
         total, days (FILES_DAYS), note, source,
         patterns: [{ label, unit, cadence: hourly|daily|weekdays|irregular, hours[], first_hour, per_day, rows, days,
                      flags: [{ kind, n, text }], strip: [{ day, state: ok|off|missed|late|shifted|volume|failed, n, bad,
                      rows, first }], state: ok|warn|bad, text }],         // a.file_patterns: a page signal, never a rule
         pill: { state, text, label } | null,                            // a.pattern_pill: the worst pattern
         totals: [{ source, action, target, via, files, bytes, rows, days, last, danger }] } | null,
links: [{ source, target, how: STAGE_LOCATION|PIPE_SOURCE|PIPE_TARGET, text }],   // its stage and pipe links
runs: [{ object, action, types[], queries, days, last }] | null,          // a procedure or task: a.run_objects
changed_by: ChangedBy[]                                                   // a.changed_by, as on /api/activity
```
`act=active|inactive` and `runs=1` shape `lineage` as on /api/collineage. The page shows `active` and `files.pill` as tags
(the pill opens Activity), the links under Lineage, and an **Audit SQL** button (tables, external tables, stages) that
opens the page SQL at `a.audit_sql`'s timeline.
`kinds=read,dml,ddl,execute` keeps the people, roles and groups with a privilege of a picked kind (`a.kinds_of`, `a.access_kind`; empty = all).
The page names a picked group row ("N people via ...") member by member, and labels a group "via first role → holder role".
`app` is set for a Streamlit app (else null), from `a.app_exposure`: `{owner: [roles holding OWNERSHIP], sensitive: {object: [sensitive
columns]} (the owner reads them; `[]` = the whole object), holders: {role holding USAGE on the app: [users reaching it]},
exposed: {user: [sensitive objects they cannot read themselves]}, runs: {warehouse, pool, runtime, source, main_file,
missing: [its warehouse or pool the owner roles can't use]} from DESCRIBE STREAMLIT (`a.app_run`), null when not read}`. An app runs with its owner's rights, so whoever opens
it sees what the owner role reads; rule 29 is built from the same answer. The object page shows it as a banner; its Why lists the viewer roles and the sensitive objects one per line, the first 5, then +N more.
A user holding an admin role is `admin` and shown by its shortest path to the admin role. 404 for an unknown name.

### GET /api/check?view=&name=|user=|role=&obj=&priv=SELECT|&do=read|change|own|any&near=1&focus=&inside=read|dml|ddl&show_in=all|can|cannot&in_q=&offset=

The subject is a user (`name=`, or `user=` as on the Access screen) or a role (`role=`): users and roles are separate
namespaces, so `role=` always means the role. A `name=` that is no user but a role is that role (Home's typed
question). My access: always the signed-in user. For a role, every producer below runs with `is_user=False` /
`user=False`: its own grants plus the roles it inherits, routes start at the role (depth 1 itself), where to cut counts
the people holding it, ways in grant a role to it (never one that holds it: a loop), `use_role` is the role.

Can they? Producers: `a.can(u, priv, obj)`, `a.admin_can`, `a.login_days`, `a.is_dormant`, `a.usage_gaps` and
`a.containers` (USAGE on the database and schema), `a.data_view(u, obj, True)` and `a.data_view(use_role, obj, False)`
(read line), `a.cut_points`, `a.nearest`, `a.narrowest`, `a.inside_access`, and the graph from `a.down_graph(u,
[dict(privilege, type, object, paths)], user=True)`. `obj` default: `on`, else the first table or view the user
reaches. A change of person or role keeps the object.

- **USAGE first.** Snowflake checks USAGE on the database and schema before the privilege: `usage` lists both with
  `held`. The privilege held without that USAGE is `verdict: "blocked"` (`answer.how` `blocked`), `blocked` names what
  is missing and `unblock` the smallest fix (text only).
- **priv=USAGE** on an object without USAGE of its own (table, view, ...): `answer`, `paths`, `lanes` and `graph` are
  about USAGE on its database and schema (`server.container_usage`); `verdict` is `yes` or `no`, `held` empty,
  `cuts` / `nearest` / `options` empty, `layers` / `read` / `narrow` null. `focus=` narrows its graph too.
- **No.** `nearest` is null until asked with `near=1` (the Ways in section: seconds on a big account); then the ways
  in, each with the GRANT text in `change` when one grant does it. `narrow`: the privilege alone on the object, granted
  to the smallest role the subject already reaches that has USAGE on its schema (else its database), so nothing else
  comes with it; its `holders` get it too. `do=any` (every privilege) also sends `nearest_own`: the ways to own it,
  apart from the ways to use it. Shared only.
- **A database or schema.** `inside`: each table and view in it, for `inside=read` (SELECT, default), `dml` (SELECT,
  INSERT, UPDATE, DELETE, TRUNCATE) or `ddl` (OWNERSHIP, what ALTER and DROP need), with what the subject holds, what is
  missing and the USAGE that blocks it; OWNERSHIP or an admin role's real links give everything. `show_in=can|cannot`
  and `in_q=` (words in the name) filter, `offset=` pages 100 at a time; cannot first. `create`: the CREATE
  privileges held on the schema itself, for new objects. Null for any other type.

```jsonc
{
  "user": "ANALYST_01", "object": "SALES.CORE.TBL_CUSTOMER", "type": "TABLE", "priv": "SELECT",
  "privileges": ["*", "OWNERSHIP", "SELECT", "INSERT", "..."],  // * (every privilege held) + a.ask_privs(type): also those nobody holds; USAGE added when it has a database or schema
  "verdict": "yes" | "partly" | "no" | "blocked",
  "answer": {"yes": true, "how": "paths" | "owner" | "admin" | "none" | "blocked", "title": "Yes, through 2 paths",
             "text": "ANALYST_01 can SELECT SALES.CORE.TBL_CUSTOMER.", "tone": null | "warn" | "low",
             "stats": [["Paths", 2], ["Shortest depth", 3]]},
  "risks": [ /* RiskItem: the subject's and the object's, each text prefixed with its name */ ],
  "subject": {"kind": "user" | "functional" | ..., "name": "ANALYST_01", "id": "ANALYST_01", "user": true, "people": null},  // people: users holding a role
  "status": "active", "dormant_days": null,         // status null for a role
  "usage": [{"type": "DATABASE", "name": "SALES", "held": true}, {"type": "SCHEMA", "name": "SALES.CORE", "held": true}],
  "blocked": [], "unblock": null,                   // blocked: {"iac", "sql"}, never run
  "builtin": null,                                  // a.builtin_on: {"grants": 2, "roles": ["..."]} left out on the object or its database and schema
  "admin_paths": [],
  "paths": [{"path": ["..."], "depth": 3, "holder": "T_SALES_CORE_READ", "how": "direct grant on T_SALES_CORE_READ", "privilege": "SELECT"}],
  "paths_total": 2,                                 // paths lists the first MAX_PATHS
  "owner": [], "choke": ["GRP_ANALYSTS"],
  "options": [{"iac": "...", "sql": "REVOKE ...;", "affects": 3, "users": ["..."], "edges": 1}],  // shared only
  "use_role": "F_ANALYST", "warehouse": "WH_ANALYST",
  "warehouses": {"names": ["WH_ANALYST"], "total": 1, "admin": false},  // first 10; admin: some only through an admin role
  "read": {"summary": "can read: all rows, EMAIL masked", "rows": {}, "columns": [], "role_only": "..."},  // or null
  "graph": { /* Graph, focus= narrows it */ },
  "capped": [], "refs": {},
  "held": [{"privilege": "SELECT", "held": true, "kind": "read"}],      // every privilege Snowflake has on the type; OWNERSHIP or an admin role: all; kind = read | dml | ddl | execute | null (a.access_kind): the access-kind chips
  "lanes": [{"path": ["..."], "privileges": ["SELECT"]}], "lanes_total": 2,   // a.lanes: one per distinct route (first 20)
  "cut": ["F_ENGINEER"],                                 // roles on every lane: a place to cut
  "cuts": [{"iac": "...", "sql": "...", "people": ["..."], "lost": 19, "edges": [{"grantee", "to", "priv", "user"}]}],  // a.cut_points, shared only
  "nearest": [{"path", "missing", "role", "to", "to_user", "cost", "people", "holders", "extra", "also", "rule1", "broad", "change"}] | null,
  "nearest_own": [ /* as nearest */ ] | null,
  "narrow": {"role": "T_SALES_CORE_READ", "holders": 4, "privilege": "SELECT", "change": {}} | null,
  "inside": {"mode": "read", "show": "all", "total": 9, "can": 6, "cannot": 3, "blocked": 0, "matched": 9,
             "offset": 0, "limit": 100, "create": [],
             "rows": [{"object": "SALES.CORE.TBL_ORDER", "type": "TABLE", "ok": false, "has": ["USAGE"],
                       "missing": ["SELECT"], "blocked": null}]} | null,
  "ask_priv": "SELECT", "roles_count": 11, "approver": "HR data owner" | null,   // a.approver: OWNER / DATA_OWNER tag
  "layers": [{"step": "Grant" | "Rows" | "Columns", "ok": true, "result": "No rows", "reason": "..."}] | null  // Partly: rows none or columns masked
}
```
`do` picks the privilege when `priv` is not given: read = `a.basic_priv`, change = the first of `a.need_privs(type, "change")`,
own = OWNERSHIP, else every privilege (`*`).

`used_anyway` (verdict `no` or `blocked`, shared, activity read; else null): what the subject did on the object, or in it,
in the last `days` although the grants say No (`a.used_anyway`). Evidence beside the answer: the verdict and the counts
stay the grants'. `{days, total, queries, last, rows: [{user, app, role, how, queries, last, objects}]}`, the first 10 rows
(app and role), most queries first; only rows that show the privilege asked (a read is no DELETE). `how`: `app` (the query
names the Streamlit app), `role` (a role held now) or `owner` (a role not held now: likely an app or owner's-rights code,
or a role held then).

### GET /api/request?view=&name=|user=|for_role=&obj=&need=read|change&role=&to=

`rows_blocked` `{policy, reason}` when the grant is held but the object's row access policy returns no rows for them
(as Can they? answers Partly); else null.

For a person (`name=` / `user=`) or a role (`for_role=`; `role=` here is the role picked on Can they?): for a role the
grant is GRANT ROLE x TO ROLE <for_role>, `asked.to` is that role, and every suggestion says how many people holding it
get it too (`people`, `broad` when more than `BROAD_PEOPLE`).

Screen 15, Request access (page key `request`). Read-only: the page writes SQL / Terraform / ticket text (`codegen.ts`).
`a.need_privs`, `a.suggest` (functional roles reaching every needed privilege, fewest other privileges first; build and
admin-reaching roles never), `a.approver`, `a.object_stats` owners.

```
{ view, user, object, type, need, privileges[], level (the user's step today, or null), has (already holds them),
  subject: { kind, name, id, user, people },
  asked: { role, kind, to, rule1, people, broad } | null,  // the role picked on Can they? (role=, to=), checked against the roles
  suggestions: [{ role, path, holders, extra, also: [{ level, count, where }], unmasked[], people, broad }],
  approver, owners[], refs }
```
404 for an unknown user or object.

### GET /api/map?view=&table=|role=|user=&same=1&admin=1&builtin=&schema=&otype=&access=read|write|own&focus=

Screen 4, Access graph (page key `graph`; `show=trace` is its Trace section, `sel=` the picked box, `risky=1` the highlight:
none of these reach the server). `a.access_graph(start, name, same, admin)`: columns by shortest step, every line's
`cls` the step it ends up granting (read / write / own / use; admin = bypass or account privilege), `count` the people
flowing through it; same-path people stacked (node mark `stack`), admin people and roles (`admin=0` hides them), PUBLIC's
built-ins as one fold box (`builtin=1` unfolds). Big accounts: over 12 objects one `database_group` per database,
crowded people and role lanes folded, lazy boxes opened through `GET /api/graph?of=map&<these params>&group=<box>`;
`detail` covers the boxes drawn, `node=<id>` answers `{"detail": {<id>: ...}}` for a box drawn later (`a.access_graph`
is kept once per data set). The web asks for it only on the Trace tab. Filters above the graph of a role or person (`server.map_cut`):
`schema=` (a database or `DB.SCHEMA`), `otype=` and `access=` keep only those objects and the roles and people on the
lines to them; the start stays.

```
{ view, start: "object" | "role" | "user", name, id (start node), graph (Graph),
  detail: { <node id>: { level, people[30], people_count, leads[30], leads_count, risk, members (a stack) } },
  risky: { <edge id>: "admin" | "public" | "writes" }, risky_nodes: { <node id>: why }, why: { <why>: text },
  builtin, refs }
```
404 for an unknown table, role or user.

### GET /api/see?view=&user=|role=

Screen 7, What they see (page key `see`; `show=sees|sens|usage` the sections after Column by column, `part=` in old
links; `all=1` all protected objects). `a.seen` (cards, sentence counts), `a.data_views` (All protected), `sens_reach`
(Sensitive reach), `usage(u)` / `role_usage(r)`. `risks`: the risk strip of the person or role (null in My access).
Cards come a page at a time (`c_offset=`, `limit=`).

```
{ view, risks, who: { kind, name, id, type, status, default_role, secondary_all, roles[] }, known,
  cards: [{ object, type, sensitive, rows: { state, reason, policy }, columns: [{ column, sensitive, state, reason, policy, fix }] }],
  counts: { objects, sensitive, columns, clear, masked, unknown, unprotected, rows } | null, cards_total, cards_offset,
  can_read: { rows, total, offset } | null, sensitive: { known, roles[], rows[] } | null, usage: UsageCard | null, role_usage | null, refs }
```

### GET /api/compare?view=&a=&b=&scope=sensitive|all|db&db=&f=only_a|only_b|both&same=1&c_offset=&limit=

Screen 9, Compare two people or roles (page key `compare`; `tab=plan&plan=equal|match|extras` the change text, page
state only). `a.compare`: rows differences first (one page; `f=` keeps one side, `same=1` adds the same ones), counts and
the changes as text: `match` gives B what only A has, `extras` takes away what only A has, `trim` takes away what only
B has (every first link of B's paths to an extra, or B's own grant); `equal_match` is `match` for everything A has that B
no longer reaches after `trim` (a cut link can also carry what both have), so Make B equal to A is `equal_match` + `trim`
and B ends exactly equal to A. An admin side reaches what its real links reach. A side is a user (also
`X (user)`), else a role. Default B: the person sharing most roles with A, not an admin. `dbs` are not sent: the
database picker searches `/api/list?what=databases`.

```
{ view, a: { name, id, kind }, b, scope, db, sensitive,
  rows: [{ object, type, database, schema, name, diff: "only_a"|"only_b"|"different"|"same",
           a: { level, privileges[], sees } | null, b, extra_a[], extra_b[] }],
  rows_total, offset, any,                      // any: either reaches something in scope
  counts: { only_a, only_b, different, same },
  match: Change[], extras: Change[], trim: Change[], equal_match: Change[], refs }
```

### GET /api/sensitive?view=&tag=&db=&people=0&a=&b=&o_offset=0&r_offset=0&limit=50

Who did read: `kpis.did` (of every reader, those with a read of a sensitive object in the activity or object use,
`a.sens_reads()`) and `kpis.did_idle` (of them, inactive now); each reader row has `read_last` and `read_objects`.
Readers are listed inactive first, then those reading only through an admin role, then the rest.

Sensitive data. Producers: `a.governance_kpis()`, `a.cached("sens", a.sensitive)`, `a.sensitive_rank()` (once per
data set), `a.sens_readers(objects)` + `a.sens_path(u, objects)` (readers from the role side: `a.sens_roles()`, no
walk per object), `a.split_users`, `a.admin_users()`, `a.admin_paths(u, True)`, `a.sens_roles()` (default roles to
compare: the functional roles reading the most sensitive objects), `a.reads([role])` (the two compared),
`a.data_view(role, o, False)` (mask text), `a.tag_label`, `a.run["SOURCES"]["tags"]`.

`objects` and `readers` are one page each (`o_offset=` / `r_offset=`, `limit=` rows, 50 by default; an offset past
the end starts at 0) with `objects_total` / `readers_total` and the offsets used; `limit=0` sends every row (the CSV
button asks it). The KPIs, tabs and catalog count every row.

`coverage` (`a.tag_coverage()`, the Tags tab, also when nothing is sensitive): one row per tag on columns, most columns
first: `{"tag", "name", "values", "columns", "masked", "sensitive", "objects", "listed", "drives"}` (`sensitive`:
columns whose value `SENSITIVE_TAGS` counts; `listed`: `SENSITIVE_TAGS` names the tag; `drives`: a masking policy is
attached to the tag). `suggest`: the `SENSITIVE_TAGS` value that also counts the tags masking hangs on, when some are
missing, else null.

```jsonc
{
  "state": "ok" | "mine" | "unavailable" | "no_tags" | "none_sensitive",   // why there is nothing (app.no_tags)
  "governance": {"Row access policies used": "2 tables"},
  "filters": {"tag": "", "db": "", "people": false, "tags": ["SENSITIVITY=PII"], "dbs": ["HR", "SALES"]},
  "kpis": {"objects": 6, "columns": 9, "whole": 1, "people": 12, "admin": 2, "disabled": 1, "service": 1,
           "unmasked": 3, "stale": ["OLD_USER_01"]},
  "objects": [{"object": "...", "database": "SALES", "schema": "CORE", "name": "TBL_CUSTOMER", "type": "TABLE",
               "tags": [{"label": "SENSITIVITY=PII", "origins": ["on column EMAIL"]}], "cols": ["EMAIL"],
               "masked": [1, 2], "row_policies": ["..."],
               "readers": {"active": 8, "dormant": 2, "service": 1, "admin": 2},   // each reader once; admin: only via an admin role
               "roles": ["..."]}],
  "objects_total": 6, "objects_offset": 0,
  "readers": [{"user": "ANALYST_01", "type": "PERSON", "status": "active", "last_login_text": "...", "objects": 3,
               "roles": ["GRP_ANALYSTS"], "path": ["..."], "via_admin": false, "admin_paths": []}],  // most objects first, then admins
  "readers_total": 14, "readers_offset": 0,
  "compare": {"a": "F_ANALYST", "b": "F_HR", "roles": ["..."],
              "rows": [{"object": "...", "a": "EMAIL masked · all rows", "b": null}], "diff": ["..."]},
  "refs": {}
}
```

`catalog` (screen 8, `a.catalog()`, same tag / db filters), most exposed first:
`[{"object", "name", "ns", "type", "labels": ["PRIVACY_CATEGORY=IDENTIFIER"], "groups": ["pii"|"confidential"],
"status": "not"|"partly"|"protected"|"whole", "masked": [1, 3], "columns": [{"column", "masked", "policies"}],
"unmasked": 2, "row_policies": [], "readers": 6, "admin": 2}]`.

### GET /api/flow?view=&sel=

Screen 16, where sensitive data flows (shared only; `state` "mine" / "none" otherwise). Producers: `a.sens_flow()`
(boxes and links with people counts, once per data set) and `a.flow_follow(sel)` (the box followed: `sel=` a box id,
`none` for everyone, default `select`; an unknown id follows everyone).

```jsonc
{
  "state": "ok", "select": "risky",                       // default selection: the dormant or disabled
  "groups": [{"id": "risky", "label": "Dormant or disabled", "count": 4}],   // active | risky | admin | service
  "roles": [{"id": "GRP_EMEA_ALL", "label": "GRP_EMEA_ALL", "count": 3, "kind": "group"}],  // "Admin roles" kind admin, "Other roles (N)" kind fold
  "objects": [{"id": "SALES.CORE.TBL_CUSTOMER", "label": "TBL_CUSTOMER", "ns": "SALES.CORE", "status": "partly",
               "unmasked": ["BIRTH_DATE", "PHONE"], "masked": ["EMAIL"], "row_policies": [], "count": 9}],
  "links": [{"source": "risky", "target": "GRP_EMEA_ALL", "count": 1}],     // group -> role, role -> object
  "follow": {"sel": "risky", "lit": ["GRP_EMEA_ALL", "risky", "..."],      // null with no selection: every box lit
             "width": {"GRP_EMEA_ALL>SALES.CORE.TBL_CUSTOMER": 1},         // people of the selection per link
             "tone": {"GRP_EMEA_ALL>SALES.CORE.TBL_CUSTOMER": "risky"},     // the group most of them are in
             "headline": "4 dormant or disabled people still reach 3 sensitive objects, through ...",
             "users": ["FIN_12", "..."], "count": 4},                       // the box's people, first 200 (MAX_PATHS)
  "refs": {}
}
```

### GET /api/rules?view=&grantee=&rule=&sev=&q=&area=&people=&off=&by=&group=&offset=&limit=

Rule checks; works in mine (the rules run on the slice that was loaded). Producers:
`a.cached("rows", a.rule_rows)`, `a.RULES`, `a.SEVERITY`, `a.skipped_rules()`, `a.admin_people()`, `a.row_terms` + `a.policies_of` (rows
unknown note); rule texts per number are in `meta.rules`. An account can have 100k findings: the answer counts and
groups all of them and sends one page of findings (`limit`, default 100, at most 500, from `offset`); a finding's fix
texts come from `/api/finding`. Filters and groups use `app.rule_index()`, built once per data set.

- Filters: `grantee`, `rule`, `q` (text in the title, grantee, detail or rule number), `area`, `people=1` (findings
  that reach a person), `off` (comma-separated rules turned off in the browser: left out, counted in `hidden_off`),
  `sev` (`High` | `Medium` | `Low`; none = the worst one with findings after the other filters, `all` = every one).
- `by`: `rule` (default, most people affected first), `cause` (`"<rule>|<role>"`: a rule and the role behind its
  findings, the role a user gets it through or the role holding the grant, else the grantee; worst then most findings
  first; a group adds `num`, `via`, `title`), `person`, `object` (most findings first, `""` = none) or `grid`
  (one group per grantee, worst first). `groups` holds the first 200, `groups_total` counts all.
- `group=<key>`: the page holds only that group's findings (a rule number, person, object or grantee) and the answer
  leaves out `rows_unknown`, `admins` and `admins_total`. Without it the page holds every filtered finding, in rule
  group order for `by=rule`.

```jsonc
{
  "scope": "account" | "mine",
  "filters": {"grantee": "", "sev": "High", "rule": "", "q": "", "area": "", "people": false, "off": [], "by": "rule", "group": null},
  "counts": {"High": 12, "Medium": 20, "Low": 9, "Passing": 2},   // every finding (of grantee=), no other filter
  "per_rule": {"1": 2, "2": 1},
  "skipped": {"14": "skipped (HIERARCHY=0)", "24": "skipped (HIERARCHY=0)", "25": "skipped (ACTIVITY=0)"},  // did not run
  "sev_counts": {"Critical": 0, "High": 12, "Medium": 20, "Low": 9},  // after every filter but sev
  "hidden_off": 0, "areas": ["Role model", "Sensitive data"],
  "total": 12,                                     // after every filter
  "groups": [{"key": "10", "title": "...", "severity": "High", "findings": 4, "rules": 1, "people": 14, "kind": null}],
  // people: by rule and object (null by person), everyone the findings affect; title: by rule; kind: the grantee's, grid only
  "groups_total": 7,
  "grid": null,  // by=grid: {"rules": ["5", "9"], "rows": [{"grantee": "PUBLIC", "kind": "group", "severity": "High",
                 //   "total": 3, "counts": {"9": 3}}]} (the first 200 rows)
  "findings": [{"id": 17, "num": "10", "title": "...", "severity": "High", "area": "Sensitive data", "grantee": "FIN_01 (user)",
                "kind": "user", "what": "...", "impact": {"text": "14 users lose access: ...", "tone": "warn"},
                "people": ["FIN_01"], "people_total": 1, "paths": [["..."]], "paths_total": 3, "fix": true, "same_fix": "",
                "changes": [{"op": "revoke_role_from_user", "role": "F_FIN", "user": "FIN_01"}], "objects": ["..."]}],
  // a list row: no iac / sql (fix = it has them), the first path, the first 5 people and objects; changes stay for
  // the change plan button
  "findings_total": 12, "offset": 0, "limit": 100,
  "rows_unknown": ["HR.PEOPLE.TBL_EMPLOYEE"],
  "admins": [{"user": "ADMIN_01", "service": false, "roles": ["ACCOUNTADMIN"], "account": ["MANAGE GRANTS"],
              "paths": [["ADMIN_01", "ACCOUNTADMIN"]], "status": "active", "last_login": "..."}],  // the first 200
  "admins_total": 1,
  "refs": {}
}
```

`GET /api/rules.csv` (grantee, rule, sev): every finding they match, not one page (header lines Rule checks, Run,
Generated).

### GET /api/finding?view=&id=

One finding in full, `id` from a `/api/rules` list (its place in the data set's findings; 404 when it is not there):
`{"view": "shared", "finding": {"id": 17, ...}, "refs": {}}`, the Finding of the user and role pages with `iac`, `sql`,
up to 5 paths and 50 people.

### GET /api/review?db=*|DB&schema=&object=&active=0&hideusage=1&part=sens|all&q=&sort=o&dir=1&offset=0&limit=50

Access review, shared only, one page of rows. Producer: `a.review_parts(None if db == "*" else db)`: per object its
row list, shared by the objects with the same grant holders, so no row per (user, object) is built; `server.review_page`
filters (schema, object, active), counts and builds the rows of the page asked only. `part` is the tab (`sens`: objects
with a sensitivity tag; `all` when none has one), `q` words that must all be in a row's texts (object, user, last
login, privileges, granted roles, path), `sort` a table column (`o` object, `db` schema, `u` user, `l` last login,
`p` privileges, `g` granted roles, `path`: the path to the grant holder, then the object), `dir` 1 or -1, `limit` up to
1000. `kpis` cover the filtered review (before `q` and `part`); `counts` the rows per tab after `q`; `total` the rows of
`part`. `hideusage` affects the screen rows only.

```jsonc
{
  "filters": {"db": "SALES", "dbs": ["FINANCE", "SALES"], "schema": "", "schemas": ["CORE"], "object": "",
              "objects": ["TBL_CUSTOMER"], "active": false, "hideusage": true},
  "kpis": {"objects": 14, "users": 22, "not_active": 3, "rows": 60, "admin_rows": 2, "hidden_usage": 9, "sensitive": 2},
  "counts": {"sens": 12, "all": 60}, "part": "sens", "total": 12, "offset": 0, "limit": 50, "sort": "o", "dir": 1,
  "rows": [{"database": "SALES", "schema": "CORE", "object": "TBL_CUSTOMER", "type": "TABLE", "future_label": null,
            "user": "ANALYST_01", "user_type": "PERSON", "status": "active", "last_login": "...",
            "privileges": ["SELECT"], "classes": ["read"], "sensitive": ["SENSITIVITY=PII"], "granted": ["GRP_ANALYSTS"],
            "path": ["ANALYST_01", "GRP_ANALYSTS", "F_ANALYST", "T_SALES_CORE_READ", "SALES.CORE.TBL_CUSTOMER"],
            "admin": false, "hidden": false}],
  "refs": {}
}
```

### GET /api/grid?scope=sensitive|db|all&db=&hideusage=1&people=1&stale=0&q= | object=&columns=privileges

Screen 6 grid, shared only. Producer: `a.review_grid(scope, db, obj, hide_usage, people=GRID_ROWS, keep=...)`: people x
objects (sensitive first, most people first, up to `GRID_MAX` columns; objects are ranked by their people counted
before any cell is built) or people x the privileges of one object. A user holding an admin role has `admin` in every
column. `people=0` keeps service users, `stale=1` only the dormant or disabled, `q` a name in the user or its granted
roles; of the `matched` rows the first `GRID_ROWS` (300) are sent, admins and the highest access first. `counts`
cover every row before those filters.

```jsonc
{
  "scope": "sensitive" | "db" | "all" | "object", "db": "DW", "dbs": ["..."], "object": "",
  "columns": [{"id": "SALES.CORE.TBL_CUSTOMER", "name": "TBL_CUSTOMER", "ns": "SALES.CORE", "note": "EMAIL, PHONE", "sensitive": true}],
  "rows": [{"user": "FIN_14", "type": "PERSON", "status": "disabled", "days": 244, "last_login": "...", "admin": [],
            "roles": ["GRP_EMEA_ALL"], "suggest": "disabled",                 // roles: what a revoke takes away
            "cells": {"FINANCE.REPORT.TBL_REVENUE": {"level": "change", "privileges": ["INSERT", "SELECT"], "path": ["..."]}}}],
  "matched": 22, "rows_cap": 300, "total": 5, "cap": 60, "sensitive": 5, "counts": {"people": 21, "admin": 2, "stale": 4, "service": 1},
  "refs": {}
}
```

Decisions (Keep / Revoke) stay in the browser (localStorage `ae-review`); Sign off downloads a CSV built in the
browser (reviewer, time, scope, one row per person with the decision and the access per column).

### GET /api/review.csv?db=&schema=&object=&active=0

`text/csv`, `Content-Disposition: attachment; filename=access_review_<DB|ALL>_<yyyy-mm-dd>.csv`. Every row of the filters, all pages and both tabs (USAGE
included), columns Database, Schema, Object, Type, User, User type, Status, Last login, Privileges, Classes,
Sensitive, Granted roles, Path, Reviewer, Keep/Revoke, with the header lines of `app.review_page` (Access review, Run,
Filter, Generated). Other tables export CSV in the browser from the JSON rows.

### GET /api/whatif?view=&changes=&builtin=

What if grants went: `a.what_if(changes, cap=a.MAX_PATHS)`. Read-only: the loaded lookups are rebuilt in memory
without the changes, diffed, and put back; nothing runs in Snowflake, `iac` / `sql` are text to apply through
infrastructure as code. The rules recheck only the users and roles a change can touch (`a.SCOPED`, `a.GROW`).
`changes`: URL-encoded JSON list, one or more of

| op | fields | SQL text |
|---|---|---|
| `revoke_role_from_user` | `role`, `user` | `REVOKE ROLE R FROM USER U;` |
| `revoke_role_from_role` | `role`, `grantee` | `REVOKE ROLE R FROM ROLE G;` (DATABASE ROLE for a database role) |
| `revoke_priv` | `role`, `privilege`, `object` | `REVOKE P ON <type> O FROM ROLE R;` (OWNERSHIP: a transfer) |
| `drop_role` | `role` | `DROP ROLE R;` (not PUBLIC, not an admin role) |
| `empty_public` | | every grant to PUBLIC revoked (PUBLIC itself stays: every user holds it) |

400 `bad_param` (not a JSON list of objects), 400 `bad_change` (unknown op, a grant that is not there, PUBLIC or an
admin role dropped; the message names it).

```json
{
  "changes": [{"change": {"op": "revoke_role_from_role", "role": "T_SALES_CORE_READ", "grantee": "F_ANALYST"},
               "label": "Revoke role T_SALES_CORE_READ from role F_ANALYST",
               "iac": "Remove in the infrastructure-as-code repo: role T_SALES_CORE_READ granted to role F_ANALYST",
               "sql": "REVOKE ROLE T_SALES_CORE_READ FROM ROLE F_ANALYST;"}],
  "summary": "2 users lose access to 3 objects; 3 keep access through another path (most via T_SALES_MART_READ); 0 findings fixed, 0 new, 2 changed",
  "counts": {"users": 2, "objects": 3, "kept": 3, "unreached": 0, "ownerless": 0, "orphans": 0, "unreached_roles": 0,
             "fixed": 0, "new": 0, "changed": 2},
  "users": [{"user": "ANALYST_01", "status": "active", "lost": 3, "objects": 3, "kept": 1,
             "lost_rows": [{"object": "SALES.CORE.TBL_CUSTOMER", "type": "TABLE", "privileges": ["SELECT"],
                            "classes": ["read"], "path": ["ANALYST_01", "GRP_ANALYSTS", "F_ANALYST", "T_SALES_CORE_READ",
                                                          "SALES.CORE.TBL_CUSTOMER"]}],
             "kept_rows": [{"object": "SALES", "type": "DATABASE", "privileges": ["USAGE"], "classes": ["read"],
                            "path": ["ANALYST_01", "...", "T_SALES_CORE_READ", "SALES"],
                            "via": ["ANALYST_01", "GRP_ANALYSTS", "F_ANALYST", "T_SALES_MART_READ", "SALES"],
                            "through": "T_SALES_MART_READ"}],
             "kept_roles": []},
            {"user": "ENGINEER_01", "status": "active", "lost": 0, "objects": 0, "kept": 0, "lost_rows": [], "kept_rows": [],
             "kept_roles": [{"role": "T_SALES_CORE_READ", "path": ["ENGINEER_01", "F_ENGINEER", "T_SALES_CORE_READ"],
                             "via": ["ENGINEER_01", "F_ENGINEER", "T_SALES_CORE_READ"], "through": "F_ENGINEER"}]}],
  "objects": [{"object": "SALES.MART.VW_CUSTOMER", "type": "VIEW", "sensitive": true, "unreached": false, "ownerless": true}],
  "roles": [{"role": "T_SALES_CORE_WRITE", "kind": "technical", "orphan": true, "unreached": true}],
  "findings": [{"num": "4", "title": "OWNER role held by a consumer", "severity": "High", "grantee": "F_ENGINEER",
                "kind": "functional", "detail": "T_SALES_MART_OWNER", "path": ["F_ENGINEER", "T_SALES_MART_OWNER"],
                "status": "fixed", "changed": false}],
  "iac": "Remove in the infrastructure-as-code repo: ...", "sql": "REVOKE ROLE T_SALES_CORE_READ FROM ROLE F_ANALYST;",
  "refs": {"kinds": {}, "types": {}, "labels": {}, "sensitive": [], "disabled": []}
}
```

(`objects`, `roles` and `findings` above are from other changes, to show their shape.)

- `users`: everyone who reaches something under a change, most objects lost first. `lost` / `kept`: privileges
  (exact); `lost_rows` / `kept_rows`: one row per object, the first `max_paths` objects; `path` = the shortest path
  before, `via` = the path left, `through` = its first role the old path did not use; `kept_roles`: the roles right
  under a cut the user still reaches. `objects`: objects nobody reaches any more (`unreached`) or left without an
  OWNERSHIP grant (`ownerless`). `roles`: roles left without users or parent roles (`orphan`), or that no user reaches
  any more (`unreached`). `findings`: rule findings that go (`fixed`) or come (`new`); `changed`: the rule still
  fires on that grantee with another detail (counted once per rule and grantee in `counts.changed`).
- Entry points (UI): a "What if revoked?" button on role pages, grant / path rows, findings and Can they?, each
  adding one change to the list.

`GET /api/whatif.csv` (same params): `text/csv`, `what_if_<yyyy-mm-dd>.csv`, every row (no cap), columns Section
(change | user | object | role | finding), Name, Privilege, Type, Object, Cls, Status (lost | kept | kept role |
unreached | ownerless | orphan | fixed | new), Path, Detail, with the header lines What if (summary), Run, Generated,
Infrastructure as code, SQL (never run by this app).

### GET /api/usage?view=&user=|role=&days=30|90|180

Granted vs used: `a.granted_used(name, user, days)` over `TBL_ACCESS_OBJECT_USE` (ACCESS_HISTORY per user, object,
week, READ / WRITE). 400 `bad_param` for another `days`. `available` false (with `reason` and `enable`, the grant
that makes ACCESS_HISTORY readable) when the snapshot has no usage.

```json
{"who": {"name": "ENGINEER_01", "kind": "user"}, "days": 90, "periods": [30, 90, 180], "available": true,
 "reason": null, "enable": "GRANT IMPORTED PRIVILEGES ON DATABASE SNOWFLAKE TO ROLE <that role>; ...", "source": "demo values",
 "weeks": ["2026-08-10", "..."],
 "rows": [{"object": "HR.PEOPLE.TBL_EMPLOYEE", "type": "TABLE", "database": "HR", "schema": "PEOPLE", "sensitive": false,
           "level": "change", "used": null, "privileges": ["INSERT", "SELECT", "UPDATE"], "unused": ["INSERT", "SELECT", "UPDATE"],
           "weeks": [0, 0], "reads": 0, "writes": 0, "last": null, "people": ["ENGINEER_01"], "holder": "HR.SC_R_PEOPLE",
           "suggest": "drop", "text": "Remove all · not used in 90 days",
           "changes": [{"op": "revoke_priv", "role": "HR.SC_R_PEOPLE", "privilege": "SELECT", "object": "HR.PEOPLE.TBL_EMPLOYEE"}]}],
 "counts": {"objects": 4, "used": 3, "drop": 1, "trim": 2, "keep": 1, "write_unused": 1, "changes": 4},
 "changes": [], "people": ["ENGINEER_01"], "refs": {}}
```

`changes` are What if changes (`revoke_priv`, ownership never), for the change plan; nothing runs.

### GET /api/objuse?view=&days=30|90|180&tab=unused|read_only|write_only|all&type=&scope=&q=&sort=&dir=1|-1&offset=0&limit=50

Object activity (page key `objuse`, shared only: `view=mine` answers `available: false` with why). Every table, view,
warehouse and Streamlit app by last use; procedures, functions and tasks are listed as "no activity data". Producer:
`a.object_activity()`, once per data set: tables and views from `TBL_ACCESS_OBJECT_USE` (ACCESS_HISTORY, 180 days; a
read through a view counts), warehouses from QUERY_HISTORY (`DAYS_USAGE`, 30), apps from `TBL_ACCESS_ACTIVITY` (60).
An object not used in its type's history is `nodata` (older use unknown), not "not used". Windows count days as the
bucket does, so a row never contradicts itself.

- `days`: the window (default 90; anything else `400 bad_param`). `scope`: a database or `DB.SCHEMA`; the counts
  follow it.
- `tab`: `unused` (default: no use in the window, never used included; `nodata` and a window longer than the type's
  history left out), `read_only` / `write_only` (tables read and not written in the window, or the reverse; a view is
  never written), `all`. `type=`, `q=` (words in the name) filter the rows, `sort=` (`object`, `type`, `last_read`,
  `last_write`, `days`, `bucket`, `read_q`, `write_q`, `readers`, `writers`; default per tab) and `dir=` order them.
- `new`: DDL on it in the activity window, so a fresh object does not pass for a dead one.

```jsonc
{"view": "shared", "available": true, "reason": null, "enable": "ACCESS_HISTORY needs Enterprise edition ...",
 "notes": [], "days": 90, "periods": [30, 90, 180], "tab": "unused", "type": "", "scope": "", "base_read": true,
 "history": {"data": 180, "warehouse": 30, "app": 60},
 "types": [{"type": "TABLE", "buckets": {"30": 12, "90": 3, "180": 1, "none": 4, "nodata": 0}, "total": 20}],
 "tabs": {"unused": 5, "read_only": 7, "write_only": 1, "all": 31},
 "patterns": {"read_only": 7, "write_only": 1, "both": 9, "none": 2}, "new": 2, "unused_new": 1,
 "rows": [{"object": "SALES.CORE.TBL_OLD", "type": "TABLE", "database": "SALES", "schema": "CORE",
           "last_read": "2026-06-01", "last_write": null, "days_since": 175, "readers": 0, "writers": 0,
           "read_q": 0, "write_q": 0, "bucket": "180", "pattern": "none", "new": false, "history": 180, "sensitive": false}],
 "total": 5, "offset": 0, "limit": 50, "source": "ACCOUNT_USAGE", "refs": {}}
```
`GET /api/objuse.csv` with the same params: every row of the tab.

### GET /api/waste?view=&part=overview|writes|copies|loads&gone=1&q=&sort=&dir=1|-1&offset=0&limit=50

Waste and savings, shared only. Producers: `a.waste()` over `a.used_objects()` (read by anyone, directly, through a
view, or upstream of something read: views, column lineage, copies, streams), rule counts from `S["rows"]`. No credits
are read: writes are measured in warehouse seconds (ACTIVITY `SECONDS` of data writes, no DDL), loads in bytes (FILES).
`rows` is one page of `part` (`writes`: tables still there, `gone=1` those dropped since; most seconds, queries or
bytes first; `sort` = object | seconds | queries | bytes | last), empty for `overview`.

```jsonc
{
  "available": true, "reason": null, "part": "overview", "gone": false, "q": "", "days": 60, "use_days": 180,
  "writes": {"written": 4, "unread": 2, "gone": 1, "seconds": 5103, "unread_seconds": 27, "gone_seconds": 14,
             "kinds": {"create": 14, "write": 14}, "warehouses": [{"name": "WH_SALES_XS", "seconds": 27.0}],
             "warehouses_total": 1, "runs": [{"name": "SALES.CORE.SP_LOAD_CUSTOMER", "seconds": 27.0}], "runs_total": 1, "people": 0},
  "copies": {"targets": 5, "unread": 1, "sources": 1, "fan": 0, "gone": 0},
  "loads": {"bytes": 2187200000, "unread_bytes": 54000000, "targets": 1},
  "apps": {"total": 2, "unused": ["SALES.PIPELINE.ST_ORDER_BOARD"]},
  "access": {"dormant": 3, "disabled": 1, "orphans": 1, "stale_sensitive": 4},   // rules 16, 8, 13, 7
  "rows": [{"object": "DW.ODS.TBL_ODS_01", "type": "TABLE", "gone": false, "seconds": 13.5, "queries": 9,
            "last": "2026-11-02 03:00", "runs": ["SALES.CORE.SP_LOAD_CUSTOMER"], "people": []}],
  "total": 1, "offset": 0, "limit": 50, "refs": {}
}
```
`GET /api/waste.csv` with the same params: every row of the part.

### GET /api/changes?view=&subject=&f=&offset=&limit=

What changed: `a.diff(prev)` between the loaded snapshot and the previous one (`cache.prev(key)`: the copy kept in
`.cache/` when a newer run arrived; fake mode: `a.fake_previous()`). `available` false with `reason` inside Snowflake,
in My access, with `CACHE_HOURS=0` or before a second run; then `recent` lists the CREATE / ALTER / DROP of tables
and views in the activity's last 7 days (`server.recent_ddl()`: `last`, `user`, `role`, `object`, `op`, `queries`).
`subject` (user, role or object) keeps the events about it.
The diff compares reach per granted role (`a.facts`, `a.moved`: only roles whose grants changed and the roles above
them are walked), never every (user, object) pair; the previous snapshot's rule findings come from
`.cache/<key>.prev.rules.pkl` (set aside when a newer run's rules were saved), else they are checked again. A refresh
that brings a new run makes the diff right away when the run it replaced is still built (`server.compared`; a same-run refresh leaves it to the first open), and
keeps it in memory and in `.cache/<key>.diff.pkl` (stamped with both runs, the settings and the code), so the first
open, also after a restart, does not compare again. `f` (`all`, `gain`, `lose`, `risk`, `sensitive`) keeps one
filter's events; they come one page at a time (`offset`, `limit`: 50 by default, 0 every one) with `events_total`;
`counts` are over every event. An event's `people`, `objects` and `subjects` hold its first 20 (plus `subject`), the
`impact` text counts them all. Each event lists its first `a.EVENT_NAMES` (200) people and objects and has `capped: true` when there are more; with `subject` the `text` then adds "Big changes name only their first 200 people and objects, so some about <subject> may be missing here."

```json
{"available": true, "subject": null, "before": "2026-10-26 07:00", "now": "2026-11-02 07:00",
 "text": "Since the snapshot of 2026-10-26 07:00: 11 changes, 4 new high findings, 3 people gained sensitive access.",
 "counts": {"all": 11, "gain": 2, "lose": 2, "risk": 6, "sensitive": 7}, "f": "all", "events_total": 11, "offset": 0,
 "events": [{"id": "g1", "kind": "gain", "text": "T_SHARED_LOGGING_READ was granted INSERT on SHARED.LOGGING.TBL_LOGGING",
             "impact": "ANALYST_01, ANALYST_02 and 1 other can now change SHARED.LOGGING.TBL_LOGGING", "by": "F_DEPLOY",
             "sensitive": true, "findings": [{"num": "17", "severity": "High", "title": "Read-only role can write", "fixed": false}],
             "link": {"page": "object", "params": {"name": "SHARED.LOGGING.TBL_LOGGING", "show": "who"}},
             "subjects": ["T_SHARED_LOGGING_READ", "SHARED.LOGGING.TBL_LOGGING"], "people": ["ANALYST_01"], "objects": []}],
 "new": 6, "fixed": 2, "high": 4}
```

`kind`: `gain` | `lose` (grants), `user` (became dormant or disabled), `risk` (new finding), `fixed`. A `gain` /
`lose` event also has `edge` `{source, source_kind, target, target_kind, privilege, added}` (the grant drawn as two
boxes and a + or crossed-out link; `privilege` is `role` for a role grant). Without `subject` the answer has `severity`
`{"new": {"High": 4, ...}, "fixed": {...}}` for the strip of new against fixed findings (`null` with `subject`). Watched
questions are kept in the browser (localStorage `ae-watch`) and asked again through `/api/check` and `/api/who`.

### GET /api/activity?view=&name=|user=|role=&as=&focus=&kinds=&part=loads

`part=loads` with no subject: Loads to look at (`a.load_alerts()`): `{"rows": [LoadAlert], "days": 7, "available",
"reason"}`, one row per table, stage or pipe whose loads or writes broke their usual pattern in the last 7 days
(`flags`: kind → days; `text`: the usual pattern and what is off; `last`: the last good load), failures first.

Activity tab of an object (`name`), a person (`user`) or a role (`role`): use over the last `days` (60,
`ACTIVITY_DAYS`) from `TBL_ACCESS_ACTIVITY` (ACCESS_HISTORY, QUERY_HISTORY, SESSIONS: query metadata, never query
text). `what` follows the object type: `object` (table, view, ...), `app` (a Streamlit app: the queries it ran for its
viewers, matched on the row's `APP`; rows without one that ran as the app's owner role for a user who does not hold it
count too, marked `likely`, with their queries in the page's `likely`; the copy SQL lists only named ones), `scope` (a
database or schema: every object in it, and what its apps ran), `warehouse` (see below),
`user`, `role`; `kind` is the object's type as the snapshot has it (`STREAMLIT`, `DATABASE`, `SCHEMA`, `WAREHOUSE`, ...,
null for a person or role). Producers: `a.activity(name, what, user)`, `a.activity_graph`, `a.activity_sensitive`,
`a.query_sql`, `a.app_use`, `a.warehouse_use`, `a.mark_sensitive`; the findings are the rule 24-28 rows of `a.rule_rows`
for the subject. `as` (object and app only) keeps one person's use: the object page's "Access for"; without it the tab
shows all users. `kinds=read,dml,ddl,execute` keeps only rows of those access kinds (`a.act_kind`: a CALL is `execute`, else READ / WRITE / DDL map to `read` / `dml` / `ddl`; empty = all). `available` false (with `reason`) when the data has no
activity: no Enterprise edition, a snapshot made before the table existed, or My access (it reads no ACCESS_HISTORY).
`note` says when only part of it was read.

An object's page also gets (shared data; `[]` / null otherwise): `files` (as on /api/who), `changed_by` (`a.changed_by`:
per procedure, task or direct writer `{ kind, name, task, types: [[statement, queries]], ops: [[DDL operation, queries]],
hours (usual UTC hours), queries, days, per_day, last, rows: {inserted, updated, deleted}, seconds, roles[], warehouses[],
users[] (who called it), session (the newest LAST_SESSION_ID), session_sql }`, from OBJECTS_MODIFIED and DDL rows, never
from query text; `session_sql` is the read-only QUERY_HISTORY query for that session, which the page offers to copy and
the app never runs), `file_cmds` (a stage, `a.file_commands`: `[{ command: LIST|REMOVE|PUT|GET|UNLOAD, queries, days,
last, users[], roles[], daily[], danger }]`, REMOVE is `danger`) and `runs` (a procedure or task: `a.run_objects`).
Each row (and DDL row) also carries `ops`, `warehouses`, `run_by` (`"procedure X"`, `"task T"`; empty for direct),
`rows_inserted`, `rows_updated`, `rows_deleted`, `seconds`. The tab shows Changed by, Files (a day strip per pattern,
totals, day by day folded), File commands and What it reads and writes after Who did what; the DDL list adds Operation,
Warehouse and Run by.

```json
{"view": "shared", "what": "object", "name": "SALES.CORE.TBL_CUSTOMER", "user": null, "days": 60,
 "kind": "TABLE", "available": true, "reason": null, "note": null, "first": "2026-09-04", "last": "2026-11-02",
 "work": {"start": 7, "end": 19},
 "daily": [38, 36, 51, "... 60 numbers, oldest first"],
 "by": {"user": [{"key": "SVC_DEPLOY", "read": 7, "write": 1500, "ddl": 0, "last": "2026-11-02 08:15", "daily": [25, 24, "..."]}],
        "role": [], "client": [], "type": [], "object": []},
 "rows": [{"user": "SVC_DEPLOY", "role": "F_DEPLOY", "client": "Python", "type": "MERGE", "object": "SALES.CORE.TBL_CUSTOMER",
           "action": "WRITE", "queries": 1500, "days": 60, "first_day": "2026-09-04", "last": "2026-11-02 08:15",
           "daily": [25, 24, "..."], "hours": [0, 0, "... 24 numbers"], "weekend": 0, "weekend_hours": [0, 0, "... 24 numbers"],
           "kind": "service", "interactive": false}],
 "total": 6,
 "ddl": [{"user": "ENGINEER_01", "role": "F_ENGINEER", "client": "Snowsight", "type": "ALTER_TABLE_ADD_COLUMN",
          "object": "SALES.CORE.TBL_CUSTOMER", "action": "DDL", "queries": 3, "days": 1, "last": "2026-10-21 11:15", "daily": [0, "..."]}],
 "findings": [{"num": "24", "title": "Person changed data or a table's definition", "severity": "Medium",
               "grantee": "ENGINEER_01", "detail": "INSERT 28, ALTER_TABLE_ADD_COLUMN 3 on SALES.CORE.TBL_CUSTOMER as F_ENGINEER, last 2026-10-30"}],
 "graph": {"title": "Who used it, through which grant", "header": "User, role used, then the grant path it has now", "lanes": [], "nodes": [], "edges": []},
 "gone": [],
 "sensitive": [{"object": "SALES.CORE.TBL_CUSTOMER", "sensitive": true, "columns": ["BIRTH_DATE", "EMAIL", "PHONE"], "whole": false,
                "masking": {"EMAIL": ["SHARED.GOVERNANCE.MP_EMAIL"]}, "row_policies": [],
                "people": [{"user": "ANALYST_01", "role": "GRP_ANALYSTS", "read": true, "clear": ["BIRTH_DATE", "PHONE"],
                            "masked": ["EMAIL"], "rows": "all"}]}],
 "mark": null,
 "objects": {"SALES.CORE.TBL_CUSTOMER": {"kind": "table", "sensitive": true}},
 "query_sql": "SELECT ... -- one row per query: id and time, no query text",
 "app": null, "refs": {}}
```

`by` has the five groupings (`user`, `role`, `client`, `type` = statement type, `object`), most queries first; `read`,
`write` and `ddl` are query counts per action (a MERGE that reads and changes a table counts in both) and `daily` is
one number per day, oldest first, ending at `last`. `rows` is one row per user, role, client, object, statement type
and action, the first 2000 (`MAX_ACTIVITY`); `total` counts all of them. `ddl` lists the DDL rows. In a row, `days` is
the number of active days and `first_day` the first of them; `hours` is the weekday queries per UTC hour (24 numbers),
`weekend` the queries on a Saturday or Sunday (by the UTC day) and `weekend_hours` those per UTC hour; `dh` is `[[day index, UTC hour, queries], ...]`, from which the page moves every query to its local day and hour for the business-time slider; `kind` is the
user's `person`, `service`, `system` or `app` (a container-runtime Streamlit user, `a.is_runtime`); `interactive` is true for a client where people type queries (Snowsight,
SnowSQL, ...). The page counts off-hours from these: `work` is `WORK_HOURS` (default 7-19, local time, start inclusive,
end exclusive, Monday to Friday), and the UI shifts it from UTC with a business-time slider (UTC-12 to UTC+14). Nothing
off-hours is stored. `objects` has the type (`kind`, lower case, `gone` for an object no longer in the snapshot) and
`sensitive` of every object in `rows`. `query_sql` is SQL to copy and run in Snowflake for the query ids and times
behind the counts (no query text); the app never runs it. `graph` is a Graph
(see Shared shapes): user, role used, then the grant path that role has now, then the table (a person or role page:
role used first, top `MAX_OBJECTS` tables; null for an app or a database or schema); `gone` holds the rows whose role
reaches no grant on the table now (an admin role, or the grant was removed since). `sensitive` has one entry per used table that carries a sensitive tag or
a masking or row access policy; `people[].rows` is `all`, `filtered`, `none` or `unknown`, read from the policy text.
`mark` is `{sql, tf, ticket, tag, value}` for an object that is a table or view without a sensitive tag: text to tag
it, which the app never runs (else null). `findings` are the rule 24-28 findings for the subject (and for `as`).
`section_sql` is `{section key: sql}`, the query behind each section, shown by the `</>` mark in its card's corner (`a.activity_section_sql`; keys
`tiles`, `client`, `kinds`, `matrix`, `type_day`, `by_day`, `hours`, `off`, `touched`, `objects`, `who`, `ddl`); `hours` and `off`
have `WORK_START`, `WORK_END` and `TZ_HOURS` lines for business time. The app never runs them.
`app` is set only for a Streamlit app (else null), from `a.app_use`: `{can: {user: role holding USAGE}, opened:
{user: {queries, last, likely}}, never: [users who can open it and did not], saw: {user: [sensitive objects they opened it for
but cannot read themselves]}, runtime: {runtime user: {queries, last, roles[], people[]}}}`. `runtime` holds the app's own
runtime users (`STPLATSTREAMLIT*`, or the `RUNTIME_USERS` patterns; `a.is_runtime`): Snowflake runs a container-runtime app
as its own user, so they are never in `opened`; `people` are those who can open the app or opened it and ran any query in the
same UTC hour as that user. The page's `housekeeping` is the count of the app's queries on itself and its version stage
(`a.app_self`), left out of `rows`. Rule 24 skips runtime users (`a.is_service`). Opening an app without a table query leaves no row, so `opened` only has users whose
queries touched an object. A user in `opened` but not in `can` opened it without access now.
`through` holds the reads through a view (`a.through`, `BASE` rows of `TBL_ACCESS_ACTIVITY`), never in `daily`, `by`,
`rows` or the findings: `{queries, n, via: [{key, n}], rows: [{object, via, user, role, queries, days, last, daily}]}`,
busiest first, the first 200 (`MAX_THRU`); `n` counts all rows. `via` is the object the query named (the first by name when
it named several: ACCESS_HISTORY does not say which led to which table), null when it named none (an owner's-rights
procedure). `as` and `kinds` narrow it as they do `rows`. `inferred` (an object without `as`, else null) is set when the
object has no direct use but objects built on it were read (`a.used_through`: `TBL_ACCESS_DEPENDENCY` walked up,
cycle-safe, `INFER_MAX` objects): `{tops: [{object, queries, users, last, path}], capped}`, `path` from this object to the
one read; a guess, since Snowflake never records views in between. Null when it was used directly or nothing above it was.
`readers` (an object, else null; `a.readers_of`) counts the direct reads and the reads through a view together, one row per
user: `{n, thru, head: "N read it (M through a view)", rows: [{user, kind, roles, direct, through, via: [{view, between}],
marks, last, daily, tdaily}]}`, most queries first; `marks` are `direct` and `through VIEW > VIEW BETWEEN` (`between` from
`TBL_ACCESS_DEPENDENCY`; a null `view`: `through a procedure or task`). `as` and `kinds` narrow it; rules 24-28 still count
the direct use only. A query without a `QUERY_HISTORY` row is in `rows` with role `(unknown role)` (`a.UNKNOWN_ROLE`), no
statement type, client or warehouse.
Without `name`, `user` or `role` (the Activity page, `days=7|30|60`, `r=` by `c=`; `a.activity_all`) the answer has
`through` too, over the `days` picked (`a.through("", "all", days=...)`), not in its `total`, `dims`, `cross` or `who`.
When `available` is false, only the head fields are returned (`view` to `note`).

For a warehouse (`kind` `WAREHOUSE`) there are no ACCESS_HISTORY rows: the answer is `{view, what: "warehouse", kind, name,
user: null, available, reason, warehouse: {used: [{user, queries, last}], unused: [users who can use or operate it and
did not]}, source}`. It comes from the query-history read (`USAGE` rows; `source` is its state, `demo values` for fake
data); `available` is false when that source is `UNAVAILABLE`, with `reason`.

### GET /api/collineage?view=&names=&cols=&tables=1&between=0|1&act=active|inactive&runs=1

Table lineage (page key `tablelineage`, sends `tables=1`: no columns read) and Column lineage (page key `collineage`).
`names`: up to 5 tables, views, streams or stages (comma list; `name=` too); `cols`: up to 10 ticked
`DB.SCHEMA.OBJECT.COLUMN` (Column lineage only); `between`: show (1) or fold (0) the objects between the picks, default
folded at 3 steps or more. Shared data only: in mine `reason` says so and nothing else is filled. Producers:
`server.collineage_page`, `a.column_lineage`, `server.lineage_objects`, `server.loops`.

```
{ view, names[], days, max_tables, max_cols, reason,
  tables: [{ name, type, fresh, columns: [{ name, up, down, mark }] }],   // every column (TBL_ACCESS_COLUMN), hops first
  picks: [{ k, id, mark }], rows: ColHopRow[],                           // ticked columns, hop by hop
  graph: Graph | null, whole?: Graph,                                    // whole: every table in the lineage, with the column dots
  graphs: [{ name, graph }], common[], apart,                            // picks not on each other's chain: a graph each
  relations: [{ src, dst, steps }], between: { n, shown } | null,
  objects: [{ object, type, way, steps, pick, how: "defined"|"copied"|"joined", path[], fresh, last, freq, loop,
               active, pattern, link, runs[] }],                         // read in 6 months, files pill, stage/pipe link, run by
  loops: [{ src, dst, how, last, path[] }],                              // lines that close a cycle; path = the whole loop
  check_sql, log_sql, act, runs }                                        // GET_LINEAGE and query-log text, never run
```

Every lineage box carries `active` and `pattern` (`server.lin_extra`), every line `link` (a stage or pipe link, drawn as
defined with its own words), `via` (`a.via_of`: who ran the copies) and `runs` (`"via procedure X: n runs/day, last ...,
rows"`, drawn as a label on the line). `act=active|inactive` (Read in 6 months) marks the boxes that do not match `off`
(drawn faded, kept so chains stay whole) and keeps only matching `objects`; `runs=1` (Show procedures and tasks as boxes,
`server.with_runs`) draws each copy a procedure or task ran as source -> its box (`run: true`) -> target in a "Run by"
lane. The same two params work on /api/who's `lineage`.

`objects`: each object once, at its fewest steps from a pick, up to `LINEAGE_MAX` each way per pick (as the graph).
A graph node in the lineage of 2 or more picks on the same side carries `shared` (that count); upstream of one pick and
downstream of another is between, not shared. Graph lines in `loops` carry `loop: true` and a tip.

### GET /api/sql?view=&page=&<the page's own parameters>

The SQL behind a page ("SQL behind this page": the top-bar **SQL** button, or a right-click on the page). `page` is a
page key (`home`, `access`, `object`, `usage`, `sensitive`, `flow`, `review`, `rules`, `whatif`, ...; default `home`);
the other parameters are the page's own (`user=`, `role=`, `name=`, `show=activity`). Producer: `a.page_sql`, which fills
the `SET` lines of the `access_queries/` files, or of a query of its own, for what the page shows. The app never runs
the queries; the viewer copies one into a worksheet and needs IMPORTED PRIVILEGES on database `SNOWFLAKE` (or the
database roles `SNOWFLAKE.SECURITY_VIEWER` and `SNOWFLAKE.GOVERNANCE_VIEWER`); ACCESS_HISTORY needs Enterprise edition.

```json
{"page": "access",
 "queries": [{"title": "Everything ANALYST_01 can reach, through which roles", "sql": "-- ...
SET USER_NAME = 'ANALYST_01';
..."},
             {"title": "Every role ANALYST_01 holds", "sql": "..."}]}
```

`queries` are most useful first, each `{title, sql}`: a person has `2_user_access.sql` and `1_user_roles.sql`; a role
`3_role_access.sql` and `4_role_holders.sql`; an object `5_object_users.sql` and its tags and policies. With
`show=activity`: one query per Activity section plus "Every query, one by one"; for a warehouse, queries per user and
role from QUERY_HISTORY and who can use it. `usage` adds the objects used per week; `sensitive`, `flow` and `review` the
sensitive tags; `rules`, `whatif`, `review` and `home` grants to PUBLIC, admin roles held by users and dormant or
disabled users with roles.

### GET /api/graph?view=&of=user|role|object|check|map|user-tab|role-tab&...&full=0&group=&focus=

Graph alone (the page answers already hold their main graph; this one serves tab diagrams and `full=1` / filter
changes without the rest of the page). Params: those of the page named by `of`, plus `tab` for `*-tab`.
Answer: `Graph`; with `group=<box id>` (a lazy box opened, see Lazy boxes) that box alone as a `GraphGroup` with its
members, `404` when the graph has no such box; with `focus=<node id>` only the lines through that box (see Focus). Producers: as the pages; tab graphs `a.down_graph(start, rows_of_tab, walked)` with
`walked = [x["path"] for x in reach rows of the tab]` for the Granted roles / Database roles tabs.

## Doubts

1. **Tab mapping** (account / warehouses / granted / database_roles on top of `a.priv_cat`) and the RULE_INFO / note
   texts live in server.py (app.py, now only the Streamlit wrapper, no longer has its own copy).
2. **Fold children.** `a.summary()` returns fold boxes but not which roles each hides; `groups[fold].nodes` needs
   them. Without an access.py change the server derives them from the full graph (roles below the granted role that
   are not holders); the cleaner fix is `summary()` returning `members`.
3. **Payload builders for Streamlit.** For SiS to send the same JSON to the React components, the builders must be
   importable without FastAPI: server.py keeps them as plain functions and imports FastAPI only in its app factory /
   `__main__`, so `st_react.py` can `import server` (or the builders move to a module both import).
4. **Database role kind.** CLAUDE.md says kind `"database"`, the run brief says `"database_role"`; the API always says
   `database_role` and maps both. Group-node kinds are renamed (`database_group`, ...) so they never clash.
5. **Shared/mine thrash.** One process, one set of module globals: alternating requests from a shared and a mine tab
   rebuild each time (`build` is keyed). Fine for one local user; a second worker process would avoid it.
6. **Local My access identity** is the `.env` connection user (same as the shared reads when not using a snapshot);
   true per-viewer identity only exists in SiS.
