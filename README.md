# Snowflake access explorer

See who can access what in Snowflake, and through which roles. It runs on your own machine, only reads from Snowflake, and never changes a grant.

**Full guide: [README.html](README.html)**, in this folder. Also: [docs/overview.html](docs/overview.html) (what it is and how it runs) and [docs/technical.html](docs/technical.html) (components, flows, data model). It covers every screen with screenshots, how to read the graphs, all 30 rules, settings and limits. Open it in a browser: double-click it, or run `start README.html`. GitHub shows it as source code, so open your local copy.

## What it does
```mermaid
flowchart LR
  U(["You<br/>browser"]) -- "1 open localhost:8000" --> APP["Access explorer<br/>React + FastAPI on your machine"]
  APP -- "2 log in: SSO or key pair" --> SF[("Snowflake<br/>grants · users · tags · policies")]
  SF -. "3 read only" .-> APP
  APP -. "4 pages · graphs · rule checks · CSV" .-> U
```
Key: solid = calls · dashed = data moves · numbers = order.

- **Every path, at any depth.** It walks the whole role hierarchy, database roles (`DB.ROLE`) included, so access inherited ten roles deep shows up next to direct grants, each with its full chain (`ANALYST_01 > GRP_ANALYSTS > F_ANALYST > T_SALES_CORE_READ > TABLE`).
- **Who reads sensitive data.** It uses classification tags and masking or row access policies to show which columns each role sees in clear.
- **Rule checks.** 30 checks of the role model and of what people did, such as a technical role granted to a person, an admin role held by a user, dormant users, PUBLIC grants, a person changing a table or a service user used from Snowsight. Each finding comes with the fix as infrastructure-as-code text and the matching SQL.
- **What if.** Pick grants to take away (a role from a user or role, a privilege, a whole role, or everything on PUBLIC). See who loses what, who keeps it another way, which objects and roles are left behind, and which findings go away or appear. Fixes from the rule checks collect in one change plan. It is a simulation: it prints the REVOKE text for your infrastructure as code and never runs it.
- **Risks first.** Access, Role paths, Who has access, What they see and Check access open with a risk strip: admin roles held, account privileges, sensitive data read unmasked, findings, dormant logins, very broad access; for an object, unmasked sensitive columns, PUBLIC grants, stale readers and use. A click on a line that lists items opens them as a small table in place (the first 10); **Open all** goes to the screen with every one.
- **Readable graphs.** One lane per depth from the user, many database roles of one database folded into one box, huge boxes grouped by schema and type, crowded people and role lanes folded into one box that opens on click, hover explains each line in words, and each box shows its worst rule finding ("High · 3", click opens them). A click on any box shows only the lines through it (**Show only this**; **Show all** returns), and the top line says who has access to it. Snowflake's own built-in grants that every user gets through PUBLIC are one folded box, not findings.
- **SQL behind every page.** The **SQL** button in the top bar (or a right-click on the page; Shift + right-click keeps the browser menu) lists the read-only queries behind what the page shows, over `SNOWFLAKE.ACCOUNT_USAGE`, with the user, role or object already filled in. Copy one and run it in a worksheet with your own role; the app never runs them. Every card has a `</>` mark in its top-right corner (right-click works too): on the Activity tab it shows that section's own query (the panel's first one there, **Every section from one read**, reads the history views once and answers every section from `RESULT_SCAN` of that result), elsewhere it opens the panel with the queries closest to that card first. The panel finds every user, role and object the page names, whatever the parameter (Check access, Compare roles, Request access, Access map, ...).
- **Read-only.** It only reads from Snowflake. It never runs GRANT, REVOKE, CREATE or ALTER and writes nothing to Snowflake. Locally it keeps a copy of what it read in `.cache/` (git-ignored) until you read again; no passwords.
- **Works with what you have.** It shows the whole account if your role can read it, and only your own access if not (My access).

## Questions it answers
The left menu is grouped by topic: **Access** (Check access, People, Roles, Objects, Access map, Compare roles), **Data flow** (Table lineage, Column lineage, Activity log), **Risk** (Findings, Sensitive data, Waste and savings, Change plan) and **Governance** (Access review, What changed). The open entry lists its page's sections nested under it (a tab bar on the page when the menu is hidden or the window is narrow); the page shows its subject on a tinted header band and its parts as folder tabs (arrow keys move between them). Long pages open on an Overview tab with the main figures, each other tab one part in full.

| Screen (`?page=`) | Question |
|---|---|
| Home (`home`) | Search a person, role, table or screen, or type "can X read Y". Then three sections. Risks: what needs attention first (Critical and High rules with their names), findings by severity and area, risk cards (admin holders, dormant and disabled people, data protection). At a glance: people, roles, objects by type, chain depth, biggest schemas, daily queries, object activity, and what changed since the read before (the full list is on What changed). |
| People, Roles (`access`) | What can they reach, through every role? Overview (the first tab: risk strip, counts), Objects (where the access is, per database and schema, then one row per object at the most it allows, filtered by type, database or schema), Privileges, Paths (the diagram) and Can run; a role adds Held by and What it holds. Activity shows which tables they used in the last 60 days, with which role and client (What they did, and when last), and the tables they read through a view, marked "through VW_X" and apart from those counts. |
| Objects (`object`) | Who can touch this table or view, and how? The header names the open part (Who has access to, Columns of, Lineage of, Activity on, Changes to); the object's tags, Audit SQL and Export CSV sit above the tabs. Overview (risk strip, counts, admin reach, paths diagram), People (by level, by path, users × privileges), Columns (which are masked for whom) and Lineage (it opens on an Overview: how many objects are upstream and downstream, the nearest five each way with how they link and their last copy, stage and pipe links; **Full lineage** (`lsub=full`) shows a graph like the role graphs, one lane per level, from the stage to the last object built on it: defined hops from view definitions, copied hops from writes over the last 365 days (`LINEAGE_DAYS`), and tables a write only joined or filtered on as their own dotted kind; each object at its fewest steps, 1 level each way by default (a line says when levels are hidden, with a click to show them all); a line that closes a loop gets a loop mark, a note under the graph names it; shaded bands Upstream, This object and Downstream with their counts, tables in blue, upstream boxes with an amber border and downstream ones with a blue one, and a last-load pill on each box (current, recent, stale, old); a copy whose source was loaded after it is amber (it may have missed a refresh); filters by way, how (defined, copied, or joined or filtered only), database, schema and object type, with the boxes kept only to join a match faded; a crowded level folds into schema (or database) boxes that open on a click, Open all draws every box, a Levels view (one band per level, the default above 40 objects) and a Table view list every upstream and downstream object with its level, how it links, what it links to, the last copy run and the roles; readers who see sensitive data only through it, rule 30. Every table, view, stage and stream has the tab, with a line on why when nothing is linked. Stages link to the external tables reading their files and, through a pipe, to the tables it loads (defined lines, listed under the graph); each box carries a read pill (read on a date, or not read in 6 months) and a files or writes pill (its usual cadence, or what is off: missed, late, early, unusual volume, failing); a copy a procedure or task ran is labelled "via SP_X · n/day", and **Show procedures and tasks as boxes** draws them between source and target in a Run by lane; **Read in 6 months** fades the boxes that do not match and narrows the Table view. Below it each column is followed to its first source and its last use, last 365 days, or a line says why there is no column lineage; copies and column lineage come from ACCESS_HISTORY, so a missing link is no proof, and a Before you drop or change box gives Snowflake's `GET_LINEAGE` text for the object to run; an untagged column copied from or into a tagged one shows as Maybe sensitive, and no rule counts it until it is tagged). People also lists who used it though no grant reaches them, apart from the counts. Activity has its parts as tabs (`asub=`): Overview (four figures: who read it, directly or through a view; what writes it; use outside business hours in the picked time zone; checks; then who reads it next to what changes it, a task, a procedure or a person by hand, and the day chart), Who and how, Files and loads, Through views (one card per view the queries named, with the chain view > views in between > this object and who read through it), When, Detail and SQL, and Checks; the period and access kind are two small menus on the answer line. It shows who read it in the last 60 days, once per user, directly or through a view (marked "through VW_X", with the views between; headline "N read it (M through a view)"), who used it with which role and client, and how much of it outside business hours, then the reads through a view per role (apart from the direct counts); a view or table no query named but under views that were read shows as used through them (inferred from the dependencies); for a Streamlit app, who opened it and who saw data they can't read; for a warehouse, who ran queries on it. For a table, Changed by lists each procedure, task or direct writer (statements, DDL operation, usual UTC hours, rows inserted / updated / deleted, seconds, role, warehouse, caller) with the read-only session SQL of its newest run to copy; Files shows each file flow per day against its usual pattern (a square per day: as usual, missed, late, earlier, unusual volume, failures), totals per source, and day by day; a stage adds its file commands (REMOVE in red: it deletes files); a procedure or task lists the tables it reads and writes. **Audit SQL** (tables, external tables, stages) opens a read-only timeline to run in a worksheet. A Streamlit app runs with its owner's rights, so its page says whose data viewers see (rule 29). |
| Table lineage (`tablelineage`) | Where do these tables come from, and what is built on them? Up to 5 tables, views, streams or stages (the Picked bar's **+ Add a table or view**), no columns: each object at its fewest steps from the picks, upstream left, downstream right, Between only when it links two picks; Levels each way (1 by default). Three sections: the graph, Objects in the lineage (way, steps, how, last load, how often, read in 6 months, files or writes pill, run by, path; up to `LINEAGE_MAX` each way per pick) and Loops (each line that closes a cycle, how it links, last run, the whole loop). A box in the lineage of 2 or more picks is marked shared; Show: everything or only what they share, on one graph or a graph each. |
| Column lineage (`collineage`) | Where do these columns come from, and where do they go? Up to 5 tables or views (Picked bar, **+ Add a table or view**; the picker lists tables, views, streams and stages in a schema and shows each one's columns with lineage and its objects one step up and down: "3 columns · 2 up · 5 down") and up to 10 ticked columns from every column the table has (`TBL_ACCESS_COLUMN`), drawn at table level: a box per table, a numbered coloured dot per ticked column on every table it flows through, last 365 days. Ticks apply with **Show these columns** (one reload; **Undo changes** drops ticks not shown yet). With columns ticked, only the tables they flow through by default, or every table in the lineage; a ticked view column with no recorded source goes one level to what the view is built on. Nothing ticked: the tables' lineage, the picked ones in the middle. Shared means upstream of 2 or more picks or downstream of 2 or more; upstream of one and downstream of another is Between. The same Objects and Loops sections as Table lineage. Same bands, last-load pills and Before you drop or change box as Objects > Lineage; shared data only (My access says so). |
| Activity log (`activity`) | Who used what across the account in the last 7 or 30 days or the 60-day window, by user, role, object or client. Overview: figures, a cross table of any two, the busiest five; Who did what (every row, CSV), Through views (reads through a view, apart from the counts) and When (per day, weekday x hour) are tabs of their own. Shared data only. |
| Check access (`check`) | Can X (a person or a role) do SELECT, INSERT, ... on Y? Every privilege Snowflake has on the object's type can be asked, also one nobody holds, plus USAGE on its database and schema. Yes, Partly, Blocked (the grant is there, USAGE on its database or schema is not; one line per fact held or missing and one per grant that fixes it) or No, with every path, where to cut and rows / columns. A No is by the grants in this data: when the activity shows the person or role used it all the same, a line says how often, when and how (the Streamlit app, or likely one); it never counts as access. A No shows the narrowest grant first, then the ways to use it, the ways to own it apart. On a database or schema: each table and view inside, for read, DML or DDL, which they can and cannot use. For a database role: ways in only from database roles of its own database, and no USE ROLE line (a database role can't be activated). |
| Access map (`graph`) | The role graph from a table, role or person, by depth, and a trace graph coloured by what each line grants. Filters above it keep one database or schema, object type or access level. |
| What they see (`see`) | Which columns each person or role sees in clear or masked, and why. |
| Compare roles (`compare`) | Two people or roles side by side as two overlapping circles (only A, only B, both but different, the same), the differences, and Make them equal: make B equal to A (revokes plus grants; a revoke that also took shared access gets that back, so B ends exactly equal to A), only give B what A has, or remove what only A has, as text; the revokes simulate on What if. |
| Request access (`request`) | The smallest existing role that gives it, the approver, and the request as SQL, Terraform or ticket text: `GRANT ROLE x TO USER u` for a person, `GRANT ROLE x TO ROLE r` for a role (with a too broad warning). For a database role: a skeleton for a new database role in its own database (`GRANT DATABASE ROLE ... TO DATABASE ROLE ...`), or why it can't be done when the object is in another database. |
| Findings (`rules`) | Findings by severity and rule (one aligned row each: role or user, what was found, what a fix takes away, the names on a click); All findings (`show=fixes`): risks by rule, by cause (a rule and the role behind its findings, `by=cause`: thousands of findings through one role are one row), person, object or as a heat grid (grantee x rule, `by=grid`) with a plan built from the fixes; Admin holders and Dormant & disabled people still holding roles (`part=admins`, `part=stale`); the Rules list (`show=list`): the 30 rules by area with a severity bar per area (Home's findings-by-area bars open it at `area=`), with On/Off. |
| What if (`whatif`) | If we revoke this, who loses what (people who lose the same thing are one row, the removed link crossed out, a lose-vs-keep bar), who keeps it another way, and which findings go or appear. The picked user, role or object stays when the role changes; Add works only when they hold it. Simulation only. |
| Access review (`review`) | The access review (CSV) and a people x objects grid with Keep / Revoke and a signed CSV. |
| Sensitive data (`sensitive`) | Sensitive objects, who reads them, a catalog of how well each one is protected; a Tags tab sets every column tag against masking and warns when masking hangs on tags `SENSITIVE_TAGS` does not count (with the value to set). |
| Sensitive data flow (`flow`) | People -> roles -> sensitive objects, with the dormant and disabled people first in the graph; the objects and the roles also as tables. |
| Waste and savings (`waste`) | Work spent on data nobody reads (warehouse seconds of writes into tables nobody read, directly, through a view or downstream; copy targets never read; bytes loaded into them) and access nobody uses (dormant holders, roles nobody holds, apps nobody opened). Measured in seconds and bytes: no credits are read. |
| Granted vs used (`usage`) | The third tab of Waste and savings: which granted tables and views were actually used (ACCESS_HISTORY), and what could be trimmed. |
| Unused objects (`objuse`) | Every table, view, warehouse and Streamlit app by last use (30, 90 or 180 days): not used, read but never written, written but never read; above Not used, the last use per database and schema, most days unused first, the unused ones marked (their objects leave the Not used table until List every object); new objects marked, so a fresh one does not pass for a dead one. |
| What changed (`changes`) | This snapshot against the previous one: a strip of new against fixed findings per severity, each gained or lost grant drawn as two boxes and a + or crossed-out link, and watched questions asked again. |
| User paths, Role paths (`user`, `role`) | The detailed pages. A person or role shows their parts; they are not in the nav and open from links. |

Find (top bar) opens any user, role or object; it and every picker search on the server as you type (arrow keys and
Enter pick, Escape or a click elsewhere closes the list; a click puts the caret where clicked, Tab into the box selects all). The graph opens fitted when it has 6 lanes or fewer, else
centred on the selected box (the person, role or object it starts from); Tab reaches each box, Enter opens it, and on a
touch screen the first tap shows the box's tip and the second opens it. The layout code (dagre) loads on the first
graph; the local server answers gzip. Every view is a link (`?page=role&name=F_ANALYST`), so you can share it;
older links (`?page=user&part=sees`, `?page=catalog`, ...) are sent to the screen that now shows that part.
An (i) next to a card's title opens two short lists: what the card shows, and what to use it for.
An object whose own name is empty (`SALES.CORE.`) shows as **(blank name)** in titles, graph boxes, tables and chips.
Streamlit runs the same React app as one component, so it has every screen (My access and What changed only in the local version).

![Home: search, shortcuts, risks and data protection](docs/img/redesign/home.png)
![People and Roles: header, ladder and role hierarchy](docs/img/redesign/access.png)
![Objects: who has access, grouped by level](docs/img/redesign/object_who.png)
![Check access: the answer](docs/img/redesign/check_answer.png)
![Check access for a role: Partly, the row policy returns no rows](docs/img/redesign/check_role.png)
![Request access for a role: GRANT ROLE ... TO ROLE](docs/img/redesign/request_role.png)
![Findings with the change plan](docs/img/redesign/risks.png)
![Findings as a heat grid](docs/img/redesign/risks_grid.png)
![What if: people grouped by what they lose](docs/img/redesign/whatif.png)
![Compare: two overlapping circles](docs/img/redesign/compare_diff.png)
![Sensitive data flow](docs/img/redesign/flow.png)
![Granted vs used](docs/img/redesign/usage.png)
![What changed](docs/img/redesign/changes.png)

More screens, and how to read them: [README.html](README.html).

## Quick start
Needs Python 3.10+ and git. No Node or npm: the web app comes built.
```
git clone https://github.com/darshanmeel/snowflake-access-explorer.git
cd snowflake-access-explorer
python -m venv .venv; .venv\Scripts\activate          # macOS/Linux: python3 -m venv .venv; source .venv/bin/activate
pip install -r requirements-web.txt
python run.py --fake                                  # try it on fake data: open http://localhost:8000
```
For your own account: `copy .env.example .env` (macOS/Linux: `cp`), fill in account, user, role and warehouse (step 3 below), then `python run.py`. A browser tab opens for the Snowflake login. The details follow.

## Which way to run it
Pick by what your Snowflake role can do. When in doubt, start locally: run `python run.py`, and the side menu's
**Incomplete** box lists what your role could not read and which grant would add it.

| Your role has | Run | You get |
|---|---|---|
| Only a warehouse | Locally: `python run.py` | **My access**: your own roles and everything they reach, on almost every screen |
| `MANAGE GRANTS` | Locally | The whole account's grants, read with `SHOW` (slow: one query per role) |
| `IMPORTED PRIVILEGES` on DB `SNOWFLAKE`, or the database roles `SNOWFLAKE.SECURITY_VIEWER` + `SNOWFLAKE.GOVERNANCE_VIEWER` | Locally | The whole account: grants, users, tags, policies, query history and the **Activity** tab (ACCESS_HISTORY, Enterprise edition) |
| The above, plus `CREATE STAGE` and `CREATE STREAMLIT` on a schema (and `CREATE TABLE`, `PROCEDURE`, `FUNCTION`, `TASK` for snapshot mode) | **Streamlit in Snowflake** ([steps](#streamlit-in-snowflake-sis)) | One shared app in Snowsight; viewers only need `USAGE` on it (`APP_ROLE`) |

- Locally the app reads with **your** login and role and creates nothing in Snowflake (direct mode).
- In Snowflake the app runs with its **owner role's rights**: every viewer sees what the owner role reads, not their
  own access, so My access is hidden there. The owner role needs `IMPORTED PRIVILEGES` on the role itself, not through a
  secondary role.
- A setup made before the Activity tab: run `sql/1_setup.sql` again; it adds the new columns (`HOURS`, `APP`).
- If the account blocks Streamlit custom components, the app in Snowflake shows "the React component did not load":
  use the local version.

## Run each mode
Every mode after install ([step 1](#1-install-once-powershell-needs-python-310-and-git-no-node-or-npm)). Commands are PowerShell; on macOS/Linux write
`NAME=value python run.py` instead of `$env:NAME="value"; python run.py`. Stop with Ctrl+C.

| Mode | Needs | Command | Open |
|---|---|---|---|
| Fake data, local web app | nothing | `python run.py --fake` | http://localhost:8000 |
| Fake data, Streamlit | `pip install -r requirements.txt` | `python run.py streamlit --fake` | http://localhost:8501 |
| Your account, read directly (default), web app | `.env` ([step 3](#3-fill-in-env-for-snowflake)) | `python run.py` (same as `python run.py --direct`) | http://localhost:8000 |
| Your account, read directly, Streamlit | `.env`, `requirements.txt` | `python run.py streamlit --direct` | http://localhost:8501 |
| Your account, snapshot objects, web app | `.env` with `ACCESS_SNAPSHOT=<DB>.<SCHEMA>`, the [objects setup](#objects-in-snowflake-sourceobjects) once | `python run.py --objects` | http://localhost:8000 |
| Your account, snapshot objects, Streamlit | the same, `requirements.txt` | `python run.py streamlit --objects` | http://localhost:8501 |
| Both versions side by side | two terminals | `python run.py` and `python run.py streamlit` | :8000 and :8501 |
| Another port | | `python run.py --port 9000` | http://localhost:9000 |
| DuckDB SQL copy | `duckdb` (in both requirements files) | after each Snowflake read; also for fake data: `$env:DUCKDB="1"; python run.py --fake` | `.cache\access.duckdb`, see [Query the data with SQL](#query-the-data-with-sql-duckdb) |
| Memory only, nothing in `.cache/` | | `$env:CACHE_HOURS="0"; python run.py` | |
| Local copies in another folder | | `python run.py --cache-dir D:\copies` (`CACHE_DIR`) | |
| Synthetic big account (`twin.py`: 6,000 users, 4,000 roles, 400,000 grants, a million activity rows, lineage, files, view chains up to 9 deep; every name made up) | nothing | `python run.py --fake twin --scale 0.1` (scale 1 takes a few minutes and some GB of memory) | http://localhost:8000 |
| Shared server for a team | key-pair login in `.env` | `$env:HOST="0.0.0.0"; python run.py` | `http://<server>:8000`, [details](#on-a-shared-server-local-web-app-or-streamlit) |
| Streamlit in Snowflake, snapshot objects | objects setup, `sis/.env` with `INSIDE=1`, `SOURCE=objects`, `ACCESS_SNAPSHOT=<DB>.<SCHEMA>` | `python run_sql.py sql/4_streamlit.sql` | Snowsight > Projects > Streamlit, [details](#streamlit-in-snowflake-sis) |
| Streamlit in Snowflake, read directly (no objects) | `sis/.env` with `INSIDE=1`, `SOURCE=direct`; owner role holds `IMPORTED PRIVILEGES` on DB `SNOWFLAKE` | `python run_sql.py sql/4_streamlit.sql` | Snowsight > Projects > Streamlit |
| Streamlit on another host | key-pair login, `requirements.txt` | `python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true` | `http://<host>:8501`, [details](#streamlit-anywhere-else) |

The same settings can live in `.env` instead of the command line (`SOURCE`, `FAKE`, `DUCKDB`, `HOST`, `WEB_PORT`, ...; see [Settings](#settings)).

## Run it
The **local web app (React)** is the recommended and default version: it runs on your machine and reads Snowflake with your own login. The Streamlit version runs the very same React app inside Streamlit, so both look and work the same. Data comes from Snowflake by default; fake data only with `--fake`. Both use the same code (`access.py`).

| | `SOURCE=direct` (default) | `SOURCE=objects` |
|---|---|---|
| Creates in Snowflake | Nothing: no tables, procedures or functions | Snapshot tables, `SP_ACCESS_SNAPSHOT`, `SP_ACCESS_FINDINGS`, table functions `TF_ACCESS_OF` / `TF_WHO_CAN` / `TF_CAN` (`sql/1_setup.sql`) |
| How the data is read | The app queries Snowflake with your role (`access.live()`) | The procedure reads it with its owner's rights into `TBL_ACCESS_` tables; the app reads the last snapshot |
| Use it when | You can't (or don't want to) create objects, or you just want to try it | A team wants one shared, scheduled copy, viewers with low rights, and SQL in worksheets without the app |
| Settings | nothing more | `ACCESS_SNAPSHOT=<DB>.<SCHEMA>`, or `SNOWFLAKE_DATABASE` and `SNOWFLAKE_SCHEMA` |

With `SOURCE=direct` the shared data is read only when you click **Load shared data** (a saved copy opens at
once), so **My access** works without waiting for it. Each source is read from ACCOUNT_USAGE first. When a view is refused it falls back to INFORMATION_SCHEMA (query history in 7 one-day windows over the last 167 h; tags and policies per object), then to `SHOW` (grants and users, one per role, sent 16 at a
time (`SHOW_THREADS`); the heavy ACCOUNT_USAGE reads run `WORKERS` at a time). `IMPORTED PRIVILEGES` on database `SNOWFLAKE` makes it one fast query. If a full ACCOUNT_USAGE read times out, the app does not fall back, because SHOW would be slower still: Direct mode marks that source unread, and a snapshot run fails. If the session has no warehouse (error 000606), the load stops and says to set `SNOWFLAKE_WAREHOUSE`. The side menu's
**Incomplete** box says what could not be read and which grant fixes it. While it reads, the page shows what the app is
doing line by line (each read, `SHOW` counts, `[w2]` = worker 2, a timeout with the `STATEMENT_TIMEOUT` to set, each step's own time, and every 60 s a Still working line naming the running step and the whole read's time), in both
versions and in the terminal. The terminal also prints a `[timing]` line (path only) for each `/api/` answer slower than half a second. The first load locks the page until the data is there; the **SQL** button shows once there is data.

Data does not need to be real time. Once read, it is kept in memory and in `.cache/` (`CACHE_DIR`) until you read again: `shared_data.pkl` for the shared data and `my_data.pkl` for My access, one of each per folder (another account or role: another `--cache-dir`). When a new read replaces a file of another run, the older one stays as `<name>.prev.pkl`, the previous snapshot that **What changed** compares with, until the next new run replaces it (deleting `.cache/` removes it). The top bar shows **Data from &lt;time&gt;**; **↻** (Read Snowflake again) reads it again; with `objects`, while the last OK run is the one held, one small query keeps that copy. Locally **↻** and **Rebuild snapshot** run in the background: the pages keep the data they have, the top bar shows **Reading again: &lt;last line&gt;** (click for the log), and the new read replaces it only once built; a failed read keeps the old one. Streamlit answers when the read is done. The rule results of the shared data are kept in `.cache/<key>.rules.pkl`, so a restart checks the rules again only when the data, the settings or `access.py` changed. A refresh that brings a new run also compares it with the previous snapshot while the data it replaces is still built (progress line "Comparing with the previous snapshot"; otherwise the first open compares). It keeps the result in `.cache/<key>.diff.pkl`, so **What changed** opens at once, after a restart too. Each change lists its first 200 people and objects. A feed filtered to one person or object says when some may be missing. The side menu's **Data from** box says where the data came from, how long it is kept and where its [SQL copy](#query-the-data-with-sql-duckdb) is. For `objects`, schedule `SP_ACCESS_SNAPSHOT` as a daily task (README.html, Run modes and setup).

### 1. Install once (PowerShell; needs Python 3.10+ and git, no Node or npm)
```
git clone https://github.com/darshanmeel/snowflake-access-explorer.git
cd snowflake-access-explorer
python -m venv .venv; .venv\Scripts\activate          # macOS/Linux: python3 -m venv .venv; source .venv/bin/activate
pip install -r requirements-web.txt
```
If `activate` says running scripts is disabled, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again.
The web app comes built (`web/dist`, and `web/dist-st` for Streamlit), so running it needs only Python. Update: `git pull; pip install -r requirements-web.txt`.
Developers who change `web/src` rebuild both bundles with Node 20+ (`cd web; npm ci; npm run build; npm run build:st`) and commit them.

### 2. Start it
```
python run.py                    # local web app on your Snowflake data: http://localhost:8000
python run.py --fake             # fake data, no Snowflake, no .env
python run.py --fake twin --scale 0.1   # a synthetic big account (twin.py), a tenth of its size
python run.py streamlit          # the Streamlit version (pip install -r requirements.txt): http://localhost:8501
python run.py --direct | --objects   # SOURCE for this run
python run.py --port 9000        # another port
python run.py --export           # stage 1 only: Snowflake -> .cache/reads/ parts, then exit (--fresh: every part again)
python run.py --build            # stage 2 only: build from the parts kept, never read Snowflake, then serve
python run.py --export --zip     # then zip the parts to move them (--zip alone: the parts kept; --max-mb N, default 25)
python run.py --unzip shared_data.zip   # on the other machine (or any one part), then python run.py --build
python run.py --cache-dir D:\copies   # local copies there (CACHE_DIR): used if present, else written there
```
A load runs two stages. **Export** keeps every Snowflake read as a Parquet part in `.cache/reads/<key>/` (`parts.json` lists the finished ones), so a load that stops resumes with only the missing parts. **Build** makes the role graph, the rules and the DuckDB copy from the parts. A part is read again only on a manual **Rebuild snapshot** / **Read Snowflake again**, or `--export --fresh`; a part that timed out is read again on the next load. Parts are written with zstd compression.

To build on another machine, `--zip` writes the parts as `.cache/reads/shared_data.zip`, or as `shared_data.part1of3.zip`, `part2of3` and so on of at most 25 MB each (`--max-mb N`), largest files first. `--unzip` takes any one part, refuses the set when one is missing, and replaces the parts of the same name. Build there with the same `.env` settings (account, user, role, days): they decide the reads, and so the part names. The zip holds the account's grants and activity, so it travels like the data it is. `old.pkl` in it loads only plain values (no code). One file bigger than the limit gets a part of its own, bigger than the limit.
Both apps can run side by side to compare them: `APP=web|streamlit` picks the default, `WEB_PORT` (8000) and `STREAMLIT_PORT` (8501) the ports. Stop with Ctrl+C.

The fake account has users, functional, technical and group roles, admin holders, sensitive tags, masking policies and at least one finding for each of the 30 rules. **My access** shows one demo user's slice (`ENGINEER_01`, or `DEMO_USER=<name>`).

### 3. Fill in `.env` for Snowflake
```
copy .env.example .env                                # macOS/Linux: cp .env.example .env
```
```
SNOWFLAKE_ACCOUNT=<org>-<account>
SNOWFLAKE_USER=<your Snowflake login name>
SNOWFLAKE_ROLE=<role>
SNOWFLAKE_WAREHOUSE=<WH>
```
- `<org>-<account>` is the start of your Snowflake URL: `https://<org>-<account>.snowflakecomputing.com`.
- Login is browser SSO by default: a tab opens. For a key pair add `SNOWFLAKE_PRIVATE_KEY_FILE=C:\keys\rsa_key.p8` (and `SNOWFLAKE_PRIVATE_KEY_PWD=<passphrase>` if encrypted).
- No passwords in the repo; `.env` is git-ignored. No comment after a value on the same line. A name missing or empty in `.env` comes from the environment variable; a variable set in the shell wins.
- One login per new connection. To reuse a login for about 4 h, an admin runs `ALTER ACCOUNT SET ALLOW_ID_TOKEN = TRUE;` once.
- Private connectivity (AWS PrivateLink, Azure Private Link, GCP Private Service Connect): see [PrivateLink](#privatelink).

#### PrivateLink
Keep the account as it is and set the private host in `SNOWFLAKE_HOST`; the connector then connects there instead of the public address.
```
SNOWFLAKE_ACCOUNT=<org>-<account>
SNOWFLAKE_HOST=<org>-<account>.privatelink.snowflakecomputing.com
```
- The host is `regionless-privatelink-account-url` (or the older `privatelink-account-url`) from
  `SELECT SYSTEM$GET_PRIVATELINK_CONFIG();`.
- The machine must resolve `<org>-<account>.privatelink.snowflakecomputing.com` and the OCSP host
  (`privatelink-ocsp-url` in the same output) to the private endpoint (VPN or company network, private DNS).
  A missing OCSP record shows as a hang or a certificate error on connect.
- Key pair: works as is.
- Browser SSO: the SAML integration must use the PrivateLink URLs (`SAML2_SNOWFLAKE_ACS_URL`, `SAML2_SNOWFLAKE_ISSUER_URL`),
  else the identity provider sends the login back to the public URL and it fails. If that can't be changed, use a key pair.
- Check: `python sf.py "select current_user(), current_role(), current_account()"`. `run_sql.py` and both apps use the same login.
- Streamlit in Snowflake needs none of this: it uses the app's own session.

### Settings
| Name | Default | Meaning |
|---|---|---|
| `FAKE` | unset | `1` = fake data (also `python run.py --fake`); `twin` = the synthetic big account, `FAKE_SCALE` its size (`--fake twin --scale 0.1`); anything else = Snowflake |
| `SOURCE` | `direct` (`objects` if `ACCESS_SNAPSHOT` is set) | `direct` or `objects`, see above |
| `ACCESS_SNAPSHOT` | `SNOWFLAKE_DATABASE.SNOWFLAKE_SCHEMA` | `<DB>.<SCHEMA>` of the `TBL_ACCESS_` tables; `SOURCE=objects` without any of these is an error |
| `CACHE_HOURS` | `24` | `0` = memory only, nothing in `.cache/`; any other value keeps the local copy until you read again |
| `CACHE_DIR` | `.cache` | Folder of the local copies, absolute or relative to the app (`--cache-dir`: relative to where you start it); an existing one is used, a missing one is created |
| `INFO_SCHEMA` | `0` | `1` keeps `INFORMATION_SCHEMA` views in activity, Granted vs used and rules 27-28; by default they are left out, since every tool that reads metadata touches them |
| `BUILTIN` | `SNOWFLAKE.*,SYSTEM_COMPUTE_POOL_*,SYSTEM$*` | Names of Snowflake's built-in roles and objects, folded under PUBLIC and left out of rule checks (`?builtin=1`, or Show built-in grants on Can they? and Who has access, shows them); applies to the data read by the app, `access_queries/` has its own patterns |
| `APP`, `WEB_PORT`, `STREAMLIT_PORT` | `web`, `8000`, `8501` | What `run.py` starts, and where |
| `SHOW_THREADS` | `16` | Light statements the app sends at once: the probes, My access, and the SHOW / per-object INFORMATION_SCHEMA fallbacks (`1` = one after another) |
| `WORKERS` | `3` | Heavy reads at once on the one connection or session (no extra logins): the snapshot tables, the Direct-mode ACCOUNT_USAGE reads; `1` = one after another (inside Snowflake too, if it refuses statements side by side). The procedure takes `WORKERS` from `settings.local.sql` (default `3`) for its ACCESS_HISTORY and QUERY_HISTORY jobs |
| `STATEMENT_TIMEOUT` | `300` | Seconds each statement may run, in every mode (SSO, key pair, inside Snowflake); `0` = Snowflake's own. Sent with each statement, no `ALTER SESSION`; not with the snapshot CALL, whose own statements each have a limit (a cut CALL would leave its run RUNNING and the next CALLs SKIPPED for an hour). A statement that stops says which step: "stopped after 5 min (STATEMENT_TIMEOUT=300); set STATEMENT_TIMEOUT=600 for 10 minutes", or, when the limit was the warehouse's or the account's, that an admin can raise it. The procedure's own statements take `STATEMENT_TIMEOUT` from `settings.local.sql` (default `300`) |
| `ACTIVITY` | `1` | `0` = read no ACCESS_HISTORY (object use; activity with its QUERY_HISTORY / SESSIONS join), in Direct mode, when loading the snapshot tables and in the procedure (`ACTIVITY` in `settings.local.sql`). The Activity tabs, rules 24-28 and Granted vs used say "skipped (ACTIVITY=0)"; roles and warehouses used still come from QUERY_HISTORY |
| `HIERARCHY` | `1` | `0` = skip the rule checks that walk role paths (rules 3, 5, 7, 10, 11, 14, 17-24, 29, 30; rule 6 runs without its reader count, and no finding counts who loses access). Risks & fixes lists them as "skipped (HIERARCHY=0)"; every page still draws and walks paths |
| `SNOWFLAKE_HOST` | unset | Snowflake host to connect to instead of `<account>.snowflakecomputing.com`: the PrivateLink host ([PrivateLink](#privatelink)) |
| `HOST` | `127.0.0.1` | Address the local web app (and `run.py streamlit`) listens on; `0.0.0.0` on a shared server ([Deploy](#deploy)) |
| `DUCKDB` | unset | The [SQL copy](#query-the-data-with-sql-duckdb) in `.cache/access.duckdb` follows each read from Snowflake; `1` = also of the fake data |
| `QUERY_TAG` | `access-explorer` | Query tag on the app's own connection; Activity leaves these queries out. Same value in `.env`, `sis/.env` (Direct mode) and `settings.local.sql` |
| `STREAMLIT_APP` | `ST_ACCESS_EXPLORER` | Name of the app inside Snowflake; Activity leaves its queries out. Same value in `.env`, `sis/.env` and `settings.local.sql` |
| `CSV` | unset (on) | `0` = no CSV export: every CSV button is hidden and the CSV downloads are refused, locally and inside Snowflake. Whoever can open the app still reads what is on screen, so who gets `APP_ROLE` or the server is the real control |
| `LINEAGE_DAYS` | `365` | Days of `ACCESS_HISTORY` for copy hops and column lineage (`MOVE`, `JOIN`, `COPY` and `READ` rows of `TBL_ACCESS_LINEAGE`; the procedure keeps 365). The Activity tabs keep `ACTIVITY_DAYS` (60); copies older than that show no statement type or role |
| `LINEAGE_MAX` | `1000` | Objects drawn in one lineage tree, and listed in the Objects in the lineage table, each way per pick; the rest are counted |
| `KEEP_BUILT` | `3` | Data sets kept built in memory besides the loaded one (shared, My access, `builtin=1`): switching back costs no rebuild |

More settings (`ROLE_PREFIXES`, `DORMANT_DAYS`, `MAX_PATHS`, ...): README.html. Path counts are exact and counted over the role graph; full chains are listed up to `MAX_PATHS`, so big accounts stay quick (README.html > Limits). The rule checks over every user and role count role paths in an in-memory DuckDB (5,000 roles and 5,000 users: about 13 s instead of 161 s in Python); without `duckdb`, or when a role loop or `MAX_HOPS` makes the counted walk differ, Python walks. Long tables (Person, Access, Role, Object, Risks & fixes, Sensitive, Review, What changed) are filtered, sorted and paged on the server; CSV still exports every matching row. On a synthetic account with 4,041 roles, 5,941 users and 185,000 objects:

- Object page: 7.2 MB down to 0.38 MB
- Role PUBLIC: 7.9 MB down to 0.42 MB
- Access map: 52 MB down to 0.29 MB
- What changed after a refresh: 65 MB / 23 s down to 0.06 MB / 0.1 s
- Person page with 40 roles: 7-10 s on first open instead of 15 s, under 1 s after that

### Query the data with SQL (DuckDB)
After each read from Snowflake (shared data and My access) the app also writes what it read to `.cache/access.duckdb`, a
local [DuckDB](https://duckdb.org) file you can query with SQL. The app itself keeps using its `.pkl` copy; this file is
only for you. It holds the `TBL_ACCESS_` tables of `sql/1_setup.sql` with the same names and columns (`RUN`, `GRANT`,
`USER_ROLE`, `USER`, `USAGE`, `TAG`, `POLICY`, `STREAM`, `OBJECT_USE`, `ACTIVITY`):
- one **schema per copy in `.cache/`**: `shared_data` and `my_data` (fake data: named after account and source); the table `COPIES` lists them (`SCHEMA_NAME`, `CACHE_KEY`, `RUN_ID`, `READ_AT`, `PREV_RUN_ID`);
- each new read **replaces** that schema's tables, and the read before stays as `TBL_ACCESS_<name>_PREV` (a read of the same
  snapshot run replaces only the current tables). Direct reads and My access get a `RUN_ID` per read (`direct-20261110080000`).
- The side menu's **Data from** box names the file and schema. Not inside Snowflake (no disk there), not with
  `CACHE_HOURS=0`, not for fake data unless `DUCKDB=1`. Without the `duckdb` package (in both requirements files) the
  app runs, slower on big accounts (the rule checks walk in Python), and the box says why there is no copy. While
  another program has the file open for writing, the copy is skipped with a note: close it and read again.

```
duckdb .cache/access.duckdb -readonly        # DuckDB CLI
SELECT SCHEMA_NAME, READ_AT FROM COPIES;
USE shared_data;
-- who holds a role directly, and since which read
SELECT USER_NAME, ROLE_NAME FROM TBL_ACCESS_USER_ROLE WHERE ROLE_NAME = 'F_ANALYST';
-- grants that are new since the previous read
SELECT GRANTEE_ROLE, PRIVILEGE, OBJECT_NAME FROM TBL_ACCESS_GRANT
EXCEPT SELECT GRANTEE_ROLE, PRIVILEGE, OBJECT_NAME FROM TBL_ACCESS_GRANT_PREV;
```
```python
import duckdb
con = duckdb.connect(".cache/access.duckdb", read_only=True)
s = con.sql("SELECT SCHEMA_NAME FROM COPIES ORDER BY READ_AT DESC LIMIT 1").fetchone()[0]
print(con.sql(f'SELECT PRIVILEGE, COUNT(*) AS N FROM "{s}".TBL_ACCESS_GRANT GROUP BY 1 ORDER BY 2 DESC'))
```

### What you see depends on your role
| Your role has | You see |
|---|---|
| Only a warehouse | **My access** (top bar): your own roles and everything they reach, on every screen except Access review, Sensitive data flow and What changed |
| `MANAGE GRANTS` | The whole account, read with `SHOW` (slow: one query per role) |
| `IMPORTED PRIVILEGES` on DB `SNOWFLAKE` | The whole account, including tags, policies and query history (fast) |

- If something can't be read, the app still loads and shows **Incomplete** with what is missing and why.
- Without `.env` (and not `--fake`) the app says to copy `.env.example` to `.env`; it never mistakes your laptop for Snowflake.
- My access reads with your own rights and writes nothing to Snowflake. It has no sensitivity (tags need the governance views), and Findings runs on your own roles only.
- My access is only offered when the login is yours: off inside Snowflake, on a shared server (`HOST` not `127.0.0.1` / `localhost`, or `ALLOWED_HOSTS` naming another host such as a proxy or tunnel) and with a key-pair login (a service user). `MY_ACCESS=1` turns it on when the key pair is your own user, `MY_ACCESS=0` turns it off.
- The local server answers only its own host names (`localhost`, `127.0.0.1`, `HOST`, this machine's names and IP addresses with `HOST=0.0.0.0`, plus `ALLOWED_HOSTS`, comma-separated), refuses a POST from another site's page (its Origin is checked against these names, so a proxy that rewrites Host still works) and any API call another site's page starts (an image or link to `/api/...` cannot start a Snowflake read or the SSO login).

### Objects in Snowflake (`SOURCE=objects`)
A developer whose role can create tables and procedures runs this once, from the same folder and `.env`:
```
copy settings.sql settings.local.sql      # fill in DB, SCHEMA, WH, DEV_ROLE, APP_ROLE (git-ignored)
python run_sql.py sql/1_setup.sql;     python run_sql.py sql/1_setup_verify.sql      # tables, procedures, functions
python run_sql.py sql/2_snapshot.sql;  python run_sql.py sql/2_snapshot_verify.sql   # CALL SP_ACCESS_SNAPSHOT('AUTO')
```
Then set `ACCESS_SNAPSHOT=<DB>.<SCHEMA>` in `.env` (and `SNOWFLAKE_ROLE=<APP_ROLE>` for viewers) and run `python run.py --objects`.
- `run_sql.py` stops with a message when `settings.local.sql` is missing or still has `<placeholders>`, and before any statement when a file a `PUT` needs is missing.
- `DEV_ROLE` needs, on the role itself (`run_sql.py` runs `USE SECONDARY ROLES NONE`): `USAGE` on `<DB>`, `<SCHEMA>` and `<WH>`; on `<DB>.<SCHEMA>` `CREATE TABLE`, `CREATE PROCEDURE`, `CREATE FUNCTION`, `CREATE STAGE`, plus `CREATE STREAMLIT` for Streamlit in Snowflake and `CREATE TASK` with account `EXECUTE TASK` for the daily task; and `IMPORTED PRIVILEGES` on DB `SNOWFLAKE` (or `MANAGE GRANTS`) to see the whole account. Viewers only need `APP_ROLE`.
- Fresh data: the setup scripts create no task. Create the daily task yourself (the owner needs `EXECUTE TASK`; `3_cleanup.sql` drops it), or rerun `sql/2_snapshot.sql`:
  ```sql
  CREATE TASK <DB>.<SCHEMA>.TSK_ACCESS_SNAPSHOT WAREHOUSE = <WH> SCHEDULE = 'USING CRON 0 6 * * * UTC'
    AS CALL <DB>.<SCHEMA>.SP_ACCESS_SNAPSHOT('AUTO');
  ALTER TASK <DB>.<SCHEMA>.TSK_ACCESS_SNAPSHOT RESUME;
  ```
  **Rebuild snapshot** in the app runs the procedure too; a second CALL while one is still running steps back (`SKIPPED`).
- Without the app, in a worksheet: `SELECT * FROM TABLE(TF_ACCESS_OF('<USER>', NULL));`, `TF_WHO_CAN`, `TF_CAN`, `CALL SP_ACCESS_FINDINGS('{}')` (`TBL_ACCESS_FINDING` keeps only the last run).
- SnowSQL instead of `run_sql.py`: `!source` the same `sql/` files in order. Remove everything: `python run_sql.py sql/3_cleanup.sql`.

## Deploy
Four ways to run it. All of them only read; none of them changes grants.

| Where | Who uses it | Login to Snowflake | Data |
|---|---|---|---|
| [Your own machine](#on-your-own-machine) | you | your own (browser SSO or key pair) | what your role can read |
| [A shared server](#on-a-shared-server-local-web-app-or-streamlit) | a team, in the browser | one service user (key pair) | what that user's role can read |
| [Streamlit in Snowflake](#streamlit-in-snowflake-sis) | anyone with the app role, in Snowsight | none extra: Snowflake's own login | what the owner role can read (snapshot tables, or ACCOUNT_USAGE live) |
| [Streamlit elsewhere](#streamlit-anywhere-else) | a team, in the browser | one service user (key pair) | what that user's role can read |

### On your own machine
The [Quick start](#quick-start) and steps 1 to 3 above: `python run.py` (React, http://localhost:8000) or `python run.py streamlit`
(http://localhost:8501). It listens on your machine only (`127.0.0.1`). Nothing to install in Snowflake with `SOURCE=direct`.

### On a shared server (local web app or Streamlit)
A VM or container your team can reach, with Python 3.10+:
```
git clone https://github.com/darshanmeel/snowflake-access-explorer.git
cd snowflake-access-explorer
python3 -m venv .venv; source .venv/bin/activate; pip install -r requirements-web.txt   # Streamlit: -r requirements.txt
HOST=0.0.0.0 python run.py                                                   # React on port 8000
python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true   # or Streamlit
```
- Browser SSO can't work on a server (the login tab would open there): create a service user with a **key pair** and set
  `SNOWFLAKE_PRIVATE_KEY_FILE` (and `SNOWFLAKE_PRIVATE_KEY_PWD`) in `.env`. Everyone then sees what that user's role sees,
  so **My access** is off there (it would show the service user's access as each visitor's own).
- Behind PrivateLink: the same `SNOWFLAKE_HOST` and private DNS on the server ([PrivateLink](#privatelink)).
- With `HOST=0.0.0.0` the server answers this machine's names and IP addresses; for another name (a DNS alias, a proxy) add it to
  `ALLOWED_HOSTS`.
- Prefer `SOURCE=objects` with the daily snapshot task: the service role then needs only `SELECT` on the `TBL_ACCESS_` tables.
- The app has no login of its own and shows who can reach what: put it behind your company sign-in (VPN, a reverse proxy
  with SSO) and never on the open internet.
- Keep it running with your usual tool (systemd, Docker, a Windows service). Update: `git pull; pip install -r requirements-web.txt`, then restart.

### Streamlit in Snowflake (SiS)
The app runs inside Snowflake and opens in Snowsight; nobody installs anything. It runs the same React app as one Streamlit
component (`web/dist-st/`, committed); its data calls are answered in Python by the same code as the local server.
It uses the app's own Snowflake session, keeps data in memory only and writes nothing. Two options:

| | `SOURCE=objects` (recommended for a team) | `SOURCE=direct` |
|---|---|---|
| Creates in Snowflake | the snapshot tables and procedures (`1_setup.sql`, `2_snapshot.sql`; the daily task is your own statement, see above), then the app (`4_streamlit.sql`) | only the stage and the app (`4_streamlit.sql`): no tables, procedures or task |
| How the data is read | the app reads the last snapshot: opens fast, every viewer sees the same run | each viewer's session reads `ACCOUNT_USAGE` live with the owner role on **Load shared data** (seconds to minutes), kept in memory until read again |
| The owner role (`DEV_ROLE`) needs | the [Objects in Snowflake](#objects-in-snowflake-sourceobjects) privileges | `USAGE` on `<DB>`, `<SCHEMA>`, `<WH>`, `CREATE STAGE` and `CREATE STREAMLIT` on the schema, and `IMPORTED PRIVILEGES` on DB `SNOWFLAKE` (or the `SNOWFLAKE` database roles `SECURITY_VIEWER` + `GOVERNANCE_VIEWER`) |
| Missing | as in both: My access and What changed (local version only) | also future grants when Snowflake refuses their `SHOW` in the app (streams too, when `ACCOUNT_USAGE.STREAMS` is not readable): listed under **Incomplete** |

1. `SOURCE=objects`: do the [Objects in Snowflake](#objects-in-snowflake-sourceobjects) setup first (`1_setup.sql`,
   `2_snapshot.sql`, and the daily task you create). `SOURCE=direct`: skip it; step 3 also grants the app role `USAGE` on `<DB>`,
   `<SCHEMA>` and `<WH>`.
2. Settings for the app go in `sis/.env` (required, git-ignored, so the `sis` folder is not in a fresh clone), uploaded
   as the app's `.env`: `mkdir sis; copy sis.env.example sis\.env` (macOS/Linux: `mkdir -p sis && cp sis.env.example sis/.env`)
   and fill in:
   ```
   INSIDE=1
   SOURCE=objects                 # or SOURCE=direct (then no ACCESS_SNAPSHOT)
   ACCESS_SNAPSHOT=<DB>.<SCHEMA>
   ```
   With `SOURCE=direct` the app reads `ACCOUNT_USAGE` with the owner role; `USE SECONDARY ROLES` is refused in there, so
   the owner role itself needs `IMPORTED PRIVILEGES` (not through a secondary role). It uses the app's own session (`INSIDE=1`; it also finds the session by itself). Never put `SNOWFLAKE_ACCOUNT` or a key in this file.
3. Upload the files and create the app, from the repo folder with the same `.env` and `settings.local.sql` as step 1:
   ```
   python run_sql.py sql/4_streamlit.sql;  python run_sql.py sql/4_streamlit_verify.sql
   ```
   It creates the stage `STG_ACCESS_APP`, uploads the Python files, `environment.yml` (packages: `streamlit=1.52.*`,
   pinned so a redeploy can't change it, and `snowflake-snowpark-python`) and `web/dist-st` (the old bundle files removed
   first), creates the Streamlit app named by `STREAMLIT_APP` (default `ST_ACCESS_EXPLORER`) on warehouse `WH` and grants `USAGE` on it to `APP_ROLE`.
   SnowSQL: `!source sql/4_streamlit.sql`, with `HERE` (the repo folder, for the uploads) set in `settings.local.sql`.
4. Open it in Snowsight: **Projects > Streamlit >** the `STREAMLIT_APP` name (`ST_ACCESS_EXPLORER` by default). To update after `git pull`, run step 3 again.

- The app runs with its **owner's rights** (`DEV_ROLE`): every viewer sees what that role reads, not their own access.
  So **My access** (each person's own view) is hidden there; it is a feature of the local version.
- The app needs the React component (`web/dist-st`). If the message "the React component did not load" stays (the
  component blocked in your account, or `web/dist-st` not uploaded), there is no plain Streamlit fallback: use the
  local version.
- Remove it: `python run_sql.py sql/3_cleanup.sql` (drops the app and its stage too).

### Streamlit anywhere else
Any host that runs Python (a VM, Docker, Kubernetes, a Streamlit hosting service):
```
pip install -r requirements.txt
python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true
```
- Settings as environment variables or a `.env` next to `app.py`, with a **key pair** login as on a shared server.
  Hosting services that offer "secrets" usually turn them into environment variables; the key itself must be a file the app
  can read (`SNOWFLAKE_PRIVATE_KEY_FILE`).
- The same warnings as for a shared server: one service user's view, no login of its own, so keep it private, never public.
- Fake data to try a host first: `FAKE=1`.

### Container Services (optional)
Only to give everyone the local web app without each person installing it: run `server.py` as a Snowpark Container Services
service (any container image with Python and `requirements-web.txt`, `HOST=0.0.0.0`). Not needed to use the app.
The repo has no image, service spec or network rule for it, and this route is not yet tested. What it needs: an image
built from the repo, a service spec that runs `python run.py` on port 8000 with a public endpoint, and
`ALLOWED_HOSTS=<the endpoint's host name>` (the server answers only its own host names, else `400 bad_host`).
The app logs in like on a shared server: give the service `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER` and a key pair
(`SNOWFLAKE_PRIVATE_KEY_FILE`, mounted as a secret). Browser SSO can't work there, and My access is off (key pair).

## Data sources
Only metadata, never table data: `ACCOUNT_USAGE` grants, users, query history, tags and policies (then INFORMATION_SCHEMA, then `SHOW`, when
`ACCOUNT_USAGE` is not readable). The object inventory lists objects no grant names: `ACCOUNT_USAGE` DATABASES, SCHEMATA, TABLES,
FUNCTIONS, PROCEDURES, STAGES, PIPES, SEQUENCES, FILE_FORMATS, STREAMS, TASKS, TAGS, MASKING_POLICIES, ROW_ACCESS_POLICIES,
INTEGRATIONS, COMPUTE_POOLS, and `SHOW` STREAMLITS / NOTEBOOKS / ALERTS / WAREHOUSES (names and owners only; each read may fail on its own).
`SHOW GRANTS ON STREAMLIT`, one per app, adds the grants on Streamlit apps the grant read lacks; a refused app, and a grant to a user instead of a role, is noted. `DESCRIBE STREAMLIT`, one per app, gives where it runs (query warehouse, compute pool, runtime) and its source; a refused app is noted. `ACCOUNT_USAGE.OBJECT_DEPENDENCIES` gives what each view, dynamic table or stream is built from (An object > Lineage, rule 30; no `SHOW` fallback, up to 3 hours behind; rows of dropped objects are left out). The copy hops of the lineage (COPY INTO from a stage, CREATE TABLE AS, INSERT, MERGE, UPDATE) come from `ACCESS_HISTORY` only, over 365 days (`LINEAGE_DAYS`): one row per object read and object written by a write in the lineage read (`TBL_ACCESS_LINEAGE`): `MOVE` when a written column came from it (or the write names no column source), `JOIN` when the write only joined or filtered on it (a lookup table is no source), with statement type and roles for the last 60 days from the activity read (`TBL_ACCESS_ACTIVITY`). Column lineage (Lineage > Columns, Column lineage) comes from the same read (`TBL_ACCESS_LINEAGE`, no `QUERY_HISTORY` join, so a year stays cheap): which column a write filled from which source column, and which base columns a query read through a view; a row keeps its last time seen, so a new read takes only the days after the last one (a read finished before joined sources were told apart, `HOPS_SINCE`, is read again whole once; the same for the activity read). `ACCOUNT_USAGE.COLUMNS` gives every table's and view's columns (`TBL_ACCESS_COLUMN`), so Column lineage lists columns with no hop too. What ran outside the window, or outside `ACCESS_HISTORY` (Snowpipe, an outside writer), is missing. The Lineage SQL (`</>`) ends with `SNOWFLAKE.CORE.GET_LINEAGE` up and down for the object and each of its columns, as text: the app never runs it. Granted vs used also reads `ACCOUNT_USAGE.ACCESS_HISTORY` (Enterprise edition),
aggregated per user, object and week (180 days, `USE_DAYS`, in whole weeks; a new read copies the weeks the last one has
and reads only its last two weeks again); without it that screen explains why it is empty. The Activity tabs (object, person,
role) and rules 24-28 read `ACCESS_HISTORY` with `QUERY_HISTORY` (role, statement type; a query without a `QUERY_HISTORY` row is kept with the role `(unknown role)`) and `SESSIONS` (client; only sessions opened from a week before the first day read, so Snowflake does not scan a year of them) for the
last 60 days (`ACTIVITY_DAYS`), aggregated per UTC day, user, role, client, object, Streamlit app (from the query tag) and statement, with the queries
per UTC hour (`HOURS`): query metadata, never query text. Off-hours are worked out in the app from `HOURS` and
`WORK_HOURS`. To keep the cost down, a new read copies the days the last one already has and reads only the days after them
(the last day again, as ACCESS_HISTORY lags up to 3 hours). Each read records the first day it covered (`SOURCES`
`activity_from`, `object_use_from`, `lineage_from`): after a wider window (say `ACTIVITY_DAYS` 30 -> 60) the next read
also reads the missing older days once; a read from before this record reads the days before its earliest row once. Days start at UTC midnight whatever the session's time zone.
A table read only through a view the query named (`BASE_OBJECTS_ACCESSED`) is kept as a `BASE` row with that view as
`SOURCE` (the first by name when a query named several, so each query counts once); the Activity tabs and page show it
as "through VW_X", apart from the direct counts, and rules 24-28 never count it; an object's readers count it (one row
per user, marked direct, through the view, or both). A read finished before these rows
existed (`BASE_SINCE`) is read again whole once. Snowflake records the view a query named and the base tables, never a
view in between: a view or table with no use of its own under views that were read shows as used through them,
inferred from `OBJECT_DEPENDENCIES` and marked so.
The app leaves its own queries out: locally they carry the query tag `QUERY_TAG` (default `access-explorer`), inside Snowflake the app's
Streamlit name `STREAMLIT_APP` (default `ST_ACCESS_EXPLORER`), and the procedure's reads and writes of the `TBL_ACCESS_` tables are skipped. Snowflake does not log result downloads from Snowsight or drivers. The full table, with the fallbacks,
is in [README.html](README.html) > Data sources.

Who ran a change and files, each read may fail alone with a note:
- **Activity, more columns** from the same `QUERY_HISTORY` join: warehouse, rows inserted / updated / deleted (writes), seconds, and the DDL's `operationType` (CREATE, REPLACE, ALTER, REFRESH, DROP). Who ran it comes from `ACCESS_HISTORY.ROOT_QUERY_ID`: the task (`ACCOUNT_USAGE.TASK_HISTORY`, probed: unreadable = no task names) or the procedure of a root `CALL`, its name cut from the CALL inside Snowflake (`REGEXP_SUBSTR`); else direct. A TRUNCATE with neither takes its session's. Only the newest session id per row is kept, for the read-only session SQL the page offers; the steps of one run are not stored. File commands on a stage (LIST, REMOVE, PUT, GET, unload) come from `QUERY_HISTORY` alone, successful ones, the stage name cut inside Snowflake (`FILE` rows, kept out of the rules).
- **Stage links** (`TBL_ACCESS_DEPENDENCY`, `DEPENDENCY_TYPE` `STAGE_LOCATION`, `PIPE_SOURCE`, `PIPE_TARGET`): every read, `ACCOUNT_USAGE.PIPES` (each pipe's stage and table, cut from its COPY inside Snowflake, so the text never comes back) and `ACCOUNT_USAGE.STAGES` (the stages' URLs). Only a **deep read** (`python run.py --deep`, `DEEP=1`, or `CALL SP_ACCESS_SNAPSHOT('DEEP')`) runs `SHOW EXTERNAL TABLES IN ACCOUNT` (each external table's stage: no ACCOUNT_USAGE view has it) and `SHOW STAGES IN ACCOUNT` (which stages have a directory table); on a big account these take minutes. A read that is not deep keeps the last deep read's stage links, and the notes name its day (`SOURCES` `deep_at`). Only what the role may see.
- **Files** (`TBL_ACCESS_FILES`, per object, UTC day and action, counts only, no file names, 365 days `FILES_DAYS`): every read, `ACCOUNT_USAGE.COPY_HISTORY` (per stage and table loaded, failed loads too; a load from an internal stage, whose location is an id, is filed under the table it loads as "internal stage" or "user stage") and `ACCOUNT_USAGE.PIPE_USAGE_HISTORY` with `PIPES` for the pipe's full name. A deep read adds `INFORMATION_SCHEMA.EXTERNAL_TABLE_FILE_REGISTRATION_HISTORY` per external table (Snowflake keeps 30 days; kept longer here) and `DIRECTORY(@stage)` for the stages with a directory table (the files there now, by write time), at most `FILES_MAX` (300) of each, `FILES_BATCH` (50) per statement; other reads keep their rows. The notes say how long the deep reads took. No `LIST @stage`. As the activity read, a new read copies the days the last one has, per source, and reads only the newer ones; a failed read keeps that source's earlier rows.

Each read takes the first level that answers, and the run's SOURCES / NOTES say which one and why:
- Object inventory, per kind: `ACCOUNT_USAGE` view, else `INFORMATION_SCHEMA` DATABASES (once), SCHEMATA, TABLES, FUNCTIONS, PROCEDURES, STAGES, PIPES, SEQUENCES, FILE_FORMATS per database, else `SHOW ... IN ACCOUNT`.
- Compute pools: `ACCOUNT_USAGE.COMPUTE_POOLS`, else `SHOW COMPUTE POOLS`.
- Database list (read once, for database roles, the schema list and the inventory): `ACCOUNT_USAGE.DATABASES` (up to 3 h behind; a database it lists that the role cannot see is skipped without a note), else `INFORMATION_SCHEMA.DATABASES`, else `SHOW DATABASES`.
- Schema list for future grants: `ACCOUNT_USAGE.SCHEMATA` (up to 2 h behind: a schema made since then is missed), else `INFORMATION_SCHEMA.SCHEMATA` per database, else `SHOW SCHEMAS` per database.
- The `INFORMATION_SCHEMA` level costs about one query per kind and database (against one `SHOW` per kind), so it runs only when `INFORMATION_SCHEMA.DATABASES` answered.
- Grants, users, streams, future grants: no `INFORMATION_SCHEMA` view gives them whole, so `ACCOUNT_USAGE`, else `SHOW`.

## Use the queries without the app
Only want the answers, not the app? [`access_queries/`](access_queries/README.md) holds plain SQL over `SNOWFLAKE.ACCOUNT_USAGE`. The app's **SQL** button shows the ones behind the page you are on, already filled in for the user, role or object on screen:

| File | Answers |
|---|---|
| `1_user_roles.sql` | every role a user holds, direct and inherited |
| `2_user_access.sql` | everything a user can finally do, through which role |
| `3_role_access.sql` | everything a role grants, downwards |
| `4_role_holders.sql` | who holds a role, upwards, down to the users |
| `5_object_users.sql` | which roles and users reach an object |
| `functions.sql` | optional: the five as table functions `AQ_USER_ROLES` ... `AQ_OBJECT_USERS` (if functions are not allowed, skip it) |
| `access_examples.ipynb` | Snowflake Notebook with 8 examples, each twice: path A calls the functions, path B runs the query directly |

### How to use them
Pick one of three ways; all read the same views and give the same rows.

**A. Run a query directly (nothing created)**
1. Snowsight > Projects > Worksheets > new SQL worksheet; pick a role with the access below and a warehouse.
2. Paste one file, e.g. `2_user_access.sql`.
3. Change its `SET` lines to your names (names as stored, unquoted names are upper case):
   ```sql
   SET USER_NAME = 'ANALYST_01';   -- 1_user_roles.sql, 2_user_access.sql
   SET MAX_DEPTH = 50;             -- every file; NULL = 50
   SET SHOW_BUILTIN = FALSE;       -- TRUE also lists Snowflake's own grants via PUBLIC
   ```
   Other inputs: `ROLE_NAME` (files 3 and 4), `OBJECT_NAME` = `DB`, `DB.SCHEMA` or `DB.SCHEMA.OBJECT` and
   `PRIVILEGE` (`''` = any) in file 5.
4. Select all and run. Result: one row per answer with `DEPTH`, the shortest `PATH` (`ANALYST_01 > F_ANALYST > ...`)
   and `WAYS` (how many role paths lead there). To filter it, wrap the query: `SELECT * FROM (<query>) WHERE ...`.

**B. Create the functions once, then call them**
1. In `functions.sql` replace `AQ_DB.AQ_SCHEMA` with a schema where your role may create functions; run the file.
2. Call them like tables:
   ```sql
   SELECT * FROM TABLE(MY_DB.MY_SCHEMA.AQ_USER_ROLES('ANALYST_01')) ORDER BY DEPTH;
   SELECT * FROM TABLE(MY_DB.MY_SCHEMA.AQ_USER_ACCESS('ANALYST_01')) WHERE OBJECT_NAME LIKE 'SALES.%';
   SELECT * FROM TABLE(MY_DB.MY_SCHEMA.AQ_ROLE_ACCESS('F_ANALYST'));
   SELECT * FROM TABLE(MY_DB.MY_SCHEMA.AQ_ROLE_HOLDERS('T_SALES_CORE_READ')) WHERE HOLDER_KIND = 'USER';
   SELECT * FROM TABLE(MY_DB.MY_SCHEMA.AQ_OBJECT_USERS('SALES.CORE.TBL_CUSTOMER', 'SELECT'));
   ```
   Optional last arguments: `MAX_DEPTH` (50), `SHOW_BUILTIN` (`FALSE`).
3. If a `CREATE FUNCTION` is refused (functions not allowed, or the account does not accept the recursive query in a
   function), use way A; nothing else changes. To remove them: the commented drop lines at the end of `functions.sql`.

**C. The notebook (8 examples)**
1. Snowsight > Projects > Notebooks > Import .ipynb file > `access_queries/access_examples.ipynb`; pick a warehouse.
2. Run the inputs cell after changing the names.
3. Run path A (creates the functions, then 8 examples calling them) or path B (the same 8 as plain queries).

The names above are the repo's fake data; use your own.

- **Needs:** read access to `SNOWFLAKE.ACCOUNT_USAGE` (`IMPORTED PRIVILEGES` on `SNOWFLAKE`, or the database role `SNOWFLAKE.SECURITY_VIEWER`) and a warehouse; only path A needs `CREATE FUNCTION` on a schema. Read-only, no business data, up to about 2 hours behind.
- **Check:** `python access_queries/test_queries.py` compares them with the app's rules on the fake data.

## Also in this repo
- **Access queries without the app: [`access_queries/`](access_queries/README.md).** Five plain SQL files over `SNOWFLAKE.ACCOUNT_USAGE`, nothing to install or create: a user's roles, a user's access, a role's access, who holds a role, who reaches an object, each with its shortest role path. Optional `functions.sql` makes them table functions (short calls, `MAX_DEPTH` default 50); `access_examples.ipynb` (Snowflake Notebook, 8 examples with or without functions) asks sample questions, running the files or creating and calling the functions; `python access_queries/test_queries.py` checks them against `access.py`.
- **`sf.py` runs plain SQL from your machine.** It uses the same `.env` and logins. Run `python sf.py "select current_user(), current_role()"` or `python sf.py -f query.sql`, or from Python: `from sf import run; cols, rows = run("select 1")`.
- **Tests:** `pip install -r requirements-dev.txt` (both versions plus DuckDB and httpx), then `python test_access.py`, `python test_sql.py`, `python test_server.py` and `python access_queries/test_queries.py` (all set `FAKE=1` themselves): every page answers, and `app.py` hands every page to the Streamlit component. `test_access.py` runs every `test_` function, reports all failures, then reruns with `ROLE_PREFIXES=ZF_,ZT_`. `test_perf` times the big test account with room for a busy machine: `PERF_SCALE=2` doubles its budgets, `PERF=0` skips it. Web: `cd web; npm test`.
- **Roles and grants** are managed as infrastructure as code. This app only reads them and never changes them.

## Where to find more
[README.html](README.html) covers:
- every screen, one by one, with screenshots;
- how to read the graphs;
- the 30 rules;
- run modes and the one-time setup for snapshot tables;
- the role model;
- SQL functions for worksheets;
- data sources;
- all settings, and the limits.

## License

Dual-licensed under either of [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE), at your option.
Unless you say otherwise, any contribution you submit is licensed the same way, with no extra terms. Bundled third-party code keeps its own licenses: [THIRD_PARTY.md](THIRD_PARTY.md).
