// Card tips (the i next to a card title): what the card shows and what to do with it. Short bullets, no repeat of the
// card's own subtitle. Keyed "<page>.<card>"; the Activity section keys its cards by their SQL key.
import type { CardHelp } from "../components";

export const HELP: Record<string, CardHelp> = {
  "collineage.loops": {
    shows: ["Each line where data comes back to an object it came from", "The whole loop, how the closing line links and when it last ran"],
    use: ["Find jobs that feed each other or a table loaded from a view built on itself", "Check a loop is meant before changing either end"],
  },
  "collineage.graph": {
    shows: ["Each column of the table or view, back to its first source and on to its last use", "Fill: the object's type; border: before or after it"],
    use: ["See where a column's data comes from before trusting or changing it", "Follow sensitive data column by column; click a box to move to that table"],
  },
  "activity.through": {
    shows: ["Tables read only through a view the query named, marked through that view", "Kept out of the direct counts and out of rules 24-28; counted in the object's readers"],
    use: ["See who really reads a table behind a view", "Check a view does not open a table to people with no grant on it"],
  },
  "activity.readers": {
    shows: ["Everyone who read it, once per user: directly, through a view the query named (with the views between), or both", "A read whose query has no QUERY_HISTORY row counts with the role unknown"],
    use: ["See the real readers of a table that BI tools only read through views", "Check who would notice before you change or drop it"],
    how: ["Queries that read the object, per user: directly, or through a view the query named (counted per view)"],
    reads: ["ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "activity.inferred": {
    shows: ["Views built on this one that were read, with the chain down to it", "A guess from the dependencies: Snowflake never records views in between"],
    use: ["Keep a view that looks unused but sits under a used one", "Check what breaks before dropping or changing it"],
  },
  "all.through": {
    shows: ["Tables read only through a view in the period, marked through that view", "Not in the counts above: those count what the query named"],
    use: ["See which tables views open up, and to whom", "Find views that carry most reads of a table"],
  },
  "activity.changed_by": {
    shows: ["Who wrote or changed it: each procedure, task or direct writer, with its statements, usual UTC hours, rows, role, warehouse and caller", "Taken from what Snowflake recorded as modified, never from query text"],
    use: ["Find the job behind a table before changing it", "Copy the session SQL to see the steps of its newest run in a worksheet"],
    how: ["Writes grouped by what ran them (procedure, task or a person), from the objects each query modified, not from the query text"],
    reads: ["ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "activity.files": {
    shows: ["Files per day: external table refreshes, COPY and Snowpipe loads, writes to a stage with a directory table", "The usual cadence, hour and volume, and a square per day marking missed, late, early, unusual or failed days"],
    use: ["Spot a feed that stopped, came late or started failing", "Check the volume before trusting a day's load"],
  },
  "activity.file_commands": {
    shows: ["LIST, REMOVE, PUT, GET and unloads on this stage per day, with who ran them", "REMOVE in red: it deletes real files"],
    use: ["Find who cleans or downloads the stage's files", "Check deletes happen only from the expected job"],
  },
  "activity.runs": {
    shows: ["The tables this procedure or task wrote and read in the activity window", "Statement types, how many queries, on how many days"],
    use: ["See what a job touches before changing or dropping it", "Open a table to see its other writers"],
  },
  "activity.ddl": {
    shows: ["Every CREATE, ALTER and DROP in the window", "Who ran it, with which role, and when"],
    use: ["Spot changes made by hand instead of by deployment", "Find who changed an object before an incident"],
  },
  "activity.matrix": {
    shows: ["Queries per pair: role × client, table × client, table × role, statement × client"],
    use: ["Find a role used from an unexpected tool, e.g. a service role from a desktop client", "See which tools really touch each table"],
  },
  "activity.runtime": {
    shows: ["Queries a container-runtime app ran as its own Snowflake user", "The role it ran as, and who opened the app in the same hour"],
    use: ["Tie these queries back to the app", "Check the app's role is no broader than it needs"],
  },
  "activity.app_open": {
    shows: ["Everyone who can open the app, and through which role", "Next to that: who opened it in the window"],
    use: ["Remove access for people who never open it", "Keep in mind: the app shows its owner's data to every viewer"],
  },
  "activity.wh_who": {
    shows: ["Users and roles that ran queries on this warehouse, most first"],
    use: ["Find who drives its cost", "Check only the expected teams use it"],
  },
  "activity.unused": {
    shows: ["People who can use it but did not in the window"],
    use: ["Candidates to revoke: confirm with the owner first"],
  },
  "activity.off": {
    shows: ["People's queries on weekends or outside business hours", "Grouped by person or by object"],
    use: ["Spot unusual access to check with the person", "Find jobs that run under a person instead of a service user"],
  },
  "activity.touched": {
    shows: ["A grid of query counts: rows × columns you pick (people, roles, objects, clients)"],
    use: ["See at a glance who uses what", "Find one-off use that stands out"],
  },
  "activity.hours": {
    shows: ["Queries by hour of day, business hours shaded", "A slider to set your business time"],
    use: ["Set the business time so off-hours counts are right", "See when the work really happens"],
  },
  "activity.objects": {
    shows: ["Objects used in the window, busiest first", "Click one for its detail below"],
    use: ["Learn what a person or role really needs", "Right-size grants to the objects actually used"],
  },
  "activity.client": {
    shows: ["Reads, writes and DDL per row, summed over the window"],
    use: ["Find which tools or roles change data", "Compare the mix of reads and writes"],
  },
  "activity.kinds": {
    shows: ["Queries per statement type (SELECT, INSERT, MERGE, CREATE, ...)"],
    use: ["Check the mix fits the role: a read-only role with writes stands out"],
  },
  "activity.type_day": {
    shows: ["Queries per day by statement type, weekends marked"],
    use: ["Spot spikes and days with schema changes", "Click a day to pin it in the other cards"],
  },
  "activity.by_day": {
    shows: ["Queries per day for the top 4 and the rest"],
    use: ["Spot a new user or role, or a sudden jump in volume"],
  },
  "activity.who": {
    shows: ["One row per object, role and client: reads, writes, DDL, off-hours queries, last time",
      "On a person: everything this person used; on an object: everyone who used it"],
    use: ["Confirm what someone really uses before changing their access", "Find heavy off-hours or DDL use to ask about"],
  },
  "activity.nogrant": {
    shows: ["Use where no grant path reaches the user now"],
    use: ["Check admin roles used on data", "Confirm access removed after the query was meant to go"],
  },
  "activity.sees": {
    shows: ["For each user and role that used it: which columns are masked or clear, which rows they get"],
    use: ["Check masking and row policies work for the people who actually read it"],
  },
  "activity.mark": {
    shows: ["The statement to tag this table as sensitive"],
    use: ["Copy it into your infrastructure code, so masking and the rules cover it"],
  },
  "activity.checks": {
    shows: ["Rule findings that come from this activity"],
    use: ["Open each finding to see why it fired and how to fix it"],
  },
  "obj.lineage": {
    shows: ["What it is built from (left) and what is built on it (right), one level per lane", "Dashed: defined (a view reads it); blue: copied by a write; crowded levels in schema boxes"],
    use: ["See what breaks if this object changes", "Trace sensitive data back to where it lands first"],
  },
  "obj.lineage_near": {
    shows: ["The objects one step before (upstream) or after (downstream) this one, the five with the most copies first", "How each links: defined (a view reads it), copied or joined by a write, with its queries and last run"],
    use: ["See at a glance what feeds this object and what it feeds", "Open one to follow the chain, or Full lineage for every level"],
  },
  "obj.links": {
    shows: ["Each external table reading this stage's files, and each pipe loading from it into a table", "Pipes from ACCOUNT_USAGE.PIPES on every read; external tables from SHOW EXTERNAL TABLES in a deep read (run.py --deep, or P_SOURCE 'DEEP'), kept until the next one"],
    use: ["See every table that breaks when the stage or its files change", "Open the other end to check its files and loads"],
  },
  "obj.lineage_table": {
    shows: ["Every object before and after it: level, how it links, the last copy and its roles"],
    use: ["Filter or export the full list for an impact check", "Find who runs the loads into it"],
  },
  "obj.columns": {
    shows: ["Which column came from which, followed to both ends", "Sensitive and maybe sensitive columns marked; </> has Snowflake's GET_LINEAGE"],
    use: ["Find untagged copies of sensitive data, then tag them", "Check where a column goes before changing it"],
  },
  "obj.used_nogrant": {
    shows: ["People who used it in the window although no grant path reaches them now"],
    use: ["Check admin roles used on data", "Confirm access removed after the query was meant to go"],
  },
  "obj.pick": {
    shows: ["Every path one picked person or role takes to this object"],
    use: ["Understand one access before changing it", "Find the role to revoke to cut it"],
  },
  "obj.side": {
    shows: ["Everyone with access, side by side, at the most they can do"],
    use: ["Compare levels and spot the odd one out"],
  },
  "obj.clear": {
    shows: ["Per sensitive column: who sees it in the clear, who masked"],
    use: ["Find people who see sensitive values unmasked", "Decide where a masking policy is missing"],
  },
  "obj.admins": {
    shows: ["People holding an admin role or an account privilege, with the path"],
    use: ["Review admin holders: few people, each with a reason"],
  },
  "obj.graph": {
    shows: ["Every grant path from people to this object, by depth", "Folded boxes open on a click"],
    use: ["See all routes in at once", "Click a box to show only what passes through it"],
  },
  "obj.sensitivity": {
    shows: ["Its sensitive tags and how many people, admins and service users can read it"],
    use: ["Judge the exposure of sensitive data in one look"],
  },
  "obj.users": {
    shows: ["Every user, with what they can do here"],
    use: ["Export it for an access review"],
  },
  "obj.roles_see": {
    shows: ["Per role that can read it: columns clear or masked, rows all or filtered"],
    use: ["Check masking and row policies per role"],
  },
  "obj.bypath": {
    shows: ["People and roles that come in through the same chain, as one row"],
    use: ["Find the one link to cut that removes many people"],
  },
  "objuse.when": {
    shows: ["Objects by when they were last used"],
    use: ["Size the cleanup before you start"],
  },
  "objuse.types": {
    shows: ["Last use per object type; a type picks the table below"],
    use: ["Find which kinds of objects go unused"],
  },
  "objuse.table": {
    shows: ["Objects in this tab with last read, last write, queries and readers"],
    use: ["Not used: candidates to drop or archive", "Read, never written: check loads have stopped", "Written, never read: stop loading data nobody reads"],
  },
  "objuse.places": {
    shows: ["Every database and schema: when anything in it was last used, most days unused first", "Not used: nothing in it read or written in the window"],
    use: ["The biggest cleanup wins: archive or drop a whole schema", "Click a name to list its objects"],
  },
  "access.what": {
    shows: ["Every object they can reach, at the most they can do", "Sensitive objects, and how many show in the clear"],
    use: ["Answer \"what can they see and change\"", "Check sensitive data they read unmasked"],
  },
  "access.run": {
    shows: ["Warehouses, tasks, functions and procedures, and account powers"],
    use: ["Check compute and admin-like rights"],
  },
  "access.why": {
    shows: ["The roles granted and the chain each one opens", "The deepest chain"],
    use: ["Find which role gives which access", "Pick the role to revoke"],
  },
  "access.things": {
    shows: ["Warehouses, tasks, functions and procedures they can run"],
    use: ["Check who can spend compute or run jobs"],
  },
  "access.powers": {
    shows: ["Account privileges, and CREATE or MODIFY on a database or schema"],
    use: ["Spot powerful rights to remove"],
  },
  "access.heat": {
    shows: ["Objects per schema, at the most they can do, riskiest first"],
    use: ["See where their access sits", "Start a review with the riskiest schemas"],
  },
  "role.graph": {
    shows: ["Who gets this role, and what it opens, by depth"],
    use: ["See the role's place in the hierarchy"],
  },
  "role.readonly_write": {
    shows: ["A role named like a reader that holds a write privilege"],
    use: ["Remove the write, or rename the role"],
  },
  "role.privs": {
    shows: ["Every privilege it has, its own and inherited, and the roles it holds"],
    use: ["Review it before granting the role to someone"],
  },
  "role.held": {
    shows: ["Who loses what if this role is taken away"],
    use: ["Plan a revoke and warn the people it touches"],
  },
  "role.holds": {
    shows: ["Its privileges per object: green has it, red lacks it"],
    use: ["Compare it with what the role should hold"],
  },
  "user.privs": {
    shows: ["Their privileges, one row per object"],
    use: ["Review or export what they can do"],
  },
  "user.multi": {
    shows: ["Privileges they reach through more than one path"],
    use: ["Remove the extra grants: one path is enough"],
  },
  "user.graph": {
    shows: ["Every path from them to the objects, by depth"],
    use: ["See which role brings which access"],
  },
  "user.sens": {
    shows: ["Sensitive objects they reach, through which granted role"],
    use: ["Find the role that brings sensitive data"],
  },
  "home.me": {
    shows: ["Your own access in short: roles, objects, sensitive data"],
    use: ["Open it to see everything you can do, and why"],
  },
  "home.idle": {
    shows: ["Readers of sensitive data who did not use it in the window"],
    use: ["Revoke sensitive access nobody uses: the safest cut there is"],
    how: ["Every user who reaches a sensitive object by any role path, each once, split by login status (90 days without a login: dormant)"],
    reads: ["GRANTS_TO_ROLES / GRANTS_TO_USERS (about 2 h behind)", "TAG_REFERENCES / POLICY_REFERENCES (about 2 h behind)", "USERS (last login)"],
  },
  "home.todo": {
    shows: ["The changes with the biggest effect first, each with its steps"],
    use: ["Take the first line and copy its steps into a change request"],
    how: ["Findings grouped by rule and severity: Critical first, then masking (rule 6), then High, biggest first"],
    reads: ["GRANTS_TO_ROLES / GRANTS_TO_USERS (about 2 h behind)", "TAG_REFERENCES / POLICY_REFERENCES (about 2 h behind)"],
  },
  "home.risks": {
    shows: ["Findings by severity, and how many rules found them"],
    use: ["Open the worst rules first"],
  },
  "home.admins": {
    shows: ["People holding an admin role or an account privilege"],
    use: ["Keep this number small; each one needs a reason"],
  },
  "home.stale": {
    shows: ["Users with no login for the dormant period, or disabled, who still hold roles"],
    use: ["Remove their roles: access nobody should use"],
  },
  "home.sens": {
    shows: ["Sensitive objects, and how many people read them"],
    use: ["Open Sensitive data to check who sees what"],
  },
  "home.areas": {
    shows: ["Findings per area: people, roles, sensitive data, activity"],
    use: ["See which area needs work first"],
  },
  "home.people": {
    shows: ["People by kind: active, dormant, disabled, service"],
    use: ["Open the list of people"],
  },
  "home.roles": {
    shows: ["Roles by kind: functional, technical, group, admin"],
    use: ["Open the roles"],
  },
  "home.objects": {
    shows: ["Objects by type"],
    use: ["Open an object to see who has access"],
  },
  "home.biggest": {
    shows: ["Who or what has the most access"],
    use: ["Find where access piles up"],
  },
  "home.activity": {
    shows: ["Who used Snowflake in the window, and how much outside business hours"],
    use: ["Open Activity for the detail"],
  },
  "home.changes": {
    shows: ["What changed since the read before: access gained or lost, findings new or fixed"],
    use: ["Review new access and new findings since last time"],
  },
  "home.depth": {
    shows: ["Role chains by depth, shortest to deepest"],
    use: ["Flatten deep chains: they hide where access comes from"],
  },
  "home.objuse": {
    shows: ["Objects not used in the window"],
    use: ["Open Used or not for cleanup candidates"],
  },
  "check.inside": {
    shows: ["The tables and views inside it they can use, and any blocked by missing USAGE"],
    use: ["See their reach across a database or schema"],
  },
  "check.routes": {
    shows: ["One lane per route from them to the object, read left to right"],
    use: ["See every path that gives the access"],
  },
  "check.cuts": {
    shows: ["The places to cut the access, smallest effect on others first"],
    use: ["Pick the cut that removes it with the least side effect"],
  },
  "check.rows": {
    shows: ["Every route, one row per privilege"],
    use: ["Export it; check the path of each privilege"],
  },
  "check.own": {
    shows: ["Access that comes from owning the object"],
    use: ["Ownership gives everything: check the owner role is right"],
  },
  "check.narrow": {
    shows: ["The smallest grant that would give the access, on a role they already reach"],
    use: ["Grant only this to answer an access request"],
  },
  "check.nearest": {
    shows: ["Ways in with the fewest missing grants, then the fewest other people affected"],
    use: ["Pick the grant for an access request"],
  },
  "check.layers": {
    shows: ["The grant, then the row policy, then masking: each decides part of what they see"],
    use: ["Understand why they see what they see"],
  },
  "check.see": {
    shows: ["The rows and columns they would get"],
    use: ["Confirm masking and row filters before granting"],
  },
  "check.blocked": {
    shows: ["The missing USAGE on the database or schema"],
    use: ["Add that USAGE in your infrastructure code"],
  },
  "check.app": {
    shows: ["The app runs with its owner's rights: what viewers see through it"],
    use: ["Check viewers should see the owner's data"],
  },
  "check.cols": {
    shows: ["Each column: clear or masked for them"],
    use: ["Check sensitive columns are masked"],
  },
  "check.did": {
    shows: ["What they did with this object in the window"],
    use: ["Check the access is really used"],
  },
  "check.remove": {
    shows: ["Text to take the access away: revoke or change in your infrastructure code"],
    use: ["Copy it into a change; the app runs nothing"],
  },
  "whatif.people": {
    shows: ["Each person who loses access, with every path that goes"],
    use: ["Confirm nobody who needs it loses it"],
  },
  "whatif.objects": {
    shows: ["Objects nobody reaches any more, or left without an owner"],
    use: ["Catch a change that strands an object"],
  },
  "whatif.roles": {
    shows: ["Roles left with no holder, or that no user reaches"],
    use: ["Drop them too, or keep them on purpose"],
  },
  "whatif.rules": {
    shows: ["Rule findings that go away, appear or change"],
    use: ["Show the change fixes more than it breaks"],
  },
  "whatif.text": {
    shows: ["The revoke and infrastructure-code text for the picked changes"],
    use: ["Copy it into a change request"],
  },
  "whatif.pick": {
    shows: ["The grants, roles or links to take away in the simulation"],
    use: ["Try a change before anyone makes it"],
  },
  "rules.list": {
    shows: ["Findings: what broke the rule, where, and how bad"],
    use: ["Open a finding for its fix"],
    how: ["Each rule walks every role path once; a finding is one grantee (and object) a rule fires on"],
    reads: ["GRANTS_TO_ROLES / GRANTS_TO_USERS (about 2 h behind)", "TAG_REFERENCES / POLICY_REFERENCES (about 2 h behind)", "ACCESS_HISTORY (about 3 h behind)"],
  },
  "rules.who": {
    shows: ["Who is affected, and through which path"],
    use: ["Find the grant to change"],
  },
  "rules.worst": {
    shows: ["The worst findings first"],
    use: ["Fix from the top"],
  },
  "rules.sev": {
    shows: ["Findings per severity"],
    use: ["See how much is high or critical"],
  },
  "rules.worked": {
    shows: ["What they did with the object in the window"],
    use: ["Tell real use from unused access"],
  },
  "all.matrix": {
    shows: ["Query counts for one dimension against another; red: outside business hours"],
    use: ["Find who or what is busiest, and when"],
  },
  "all.who": {
    shows: ["One row per person, object, role and client, busiest first, with the last time"],
    use: ["Find heavy or unusual use to ask about"],
  },
  "all.day": {
    shows: ["Queries per day; red: outside business hours"],
    use: ["Spot spikes and quiet days"],
  },
  "all.hours": {
    shows: ["Queries per weekday and hour, in UTC"],
    use: ["See when the account works, and off-hours load"],
  },
  "flow.people": {
    shows: ["Every person who can read sensitive data, once, in their main group"],
    use: ["Size and check the sensitive audience"],
  },
  "flow.objects": {
    shows: ["Each sensitive object: who can read it, through which roles, what is masked"],
    use: ["Find objects read widely without masking"],
  },
  "flow.idle": {
    shows: ["People who can read sensitive data but did not in the window"],
    use: ["Revoke that access first"],
  },
  "flow.roles": {
    shows: ["Every granted role that leads to sensitive data"],
    use: ["Find the roles to narrow"],
  },
  "review.before": {
    shows: ["What to check before signing off"],
    use: ["Go through it once per review"],
  },
  "review.sign": {
    shows: ["Your decisions with your name and time, as a CSV"],
    use: ["Keep it as the record of the review"],
  },
  "review.grid": {
    shows: ["Each person's access, to keep or revoke"],
    use: ["Decide person by person; the CSV is the outcome"],
  },
  "usage.granted": {
    shows: ["Grants next to their use in the period"],
    use: ["Find grants nobody uses"],
  },
  "usage.trim": {
    shows: ["Revokes of the grants not used in the period"],
    use: ["Copy them into a change; everyone holding the role loses them"],
  },
  "changes.sev": {
    shows: ["New and fixed findings by severity"],
    use: ["See if the account got better or worse"],
  },
  "changes.feed": {
    shows: ["Every change between the two reads: access, people, findings"],
    use: ["Review what changed and who it touches"],
  },
  "changes.answers": {
    shows: ["Your saved questions, answered again on this read"],
    use: ["Spot an answer that changed"],
  },
  "map.graph": {
    shows: ["The access graph for the pick: people, roles, objects by depth"],
    use: ["Click a box to trace everything through it"],
  },
  "map.trace": {
    shows: ["Everything that passes through the picked box"],
    use: ["Follow one role or object end to end"],
  },
  "sens.objects": {
    shows: ["Sensitive objects: tags, masking and who can read them"],
    use: ["Find sensitive objects with no masking"],
  },
  "sens.readers": {
    shows: ["One row per user, with the shortest path to a sensitive object"],
    use: ["Check each reader should be there"],
    how: ["Can read: a role path to SELECT on a sensitive object; did read: the last read of one in the activity and object use"],
    reads: ["GRANTS_TO_ROLES / GRANTS_TO_USERS (about 2 h behind)", "TAG_REFERENCES / POLICY_REFERENCES (about 2 h behind)", "ACCESS_HISTORY (about 3 h behind)"],
  },
  "changes.recent": {
    shows: ["Tables and views created, altered or dropped in the last 7 days, by whom and with which role, from the activity"],
    use: ["Until an earlier copy exists: see what changed in the data's structure; grants need the earlier copy"],
    how: ["CREATE, ALTER and DROP statements on tables and views in the activity's last 7 days"],
    reads: ["ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "home.loads": {
    shows: ["Loads and writes that broke their usual pattern in the last 7 days: failed files, a missed day, late, early or odd volume"],
    use: ["At 2 am: the first place to see what did not arrive; each name opens its Files and loads"],
    how: ["The last 4 weeks of each table, stage and pipe learnt as a pattern (time of day, files or runs a day); the last 7 days checked against it"],
    reads: ["COPY_HISTORY / PIPE_USAGE_HISTORY (about 2 h behind)", "ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "all.loads": {
    shows: ["Every table, stage and pipe whose loads or writes broke their usual pattern in the last 7 days, failures first"],
    use: ["Find what did not arrive and since when; the pattern is learnt from the last 4 weeks"],
    how: ["As on Home: the last 7 days of each load against its usual pattern of the last 4 weeks; one row per load chain"],
    reads: ["COPY_HISTORY / PIPE_USAGE_HISTORY (about 2 h behind)", "ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "home.posture": {
    shows: ["Four figures for the whole account: the causes behind the findings, how much sensitive data is masked, warehouse time on tables nobody reads, and inactive people still holding roles"],
    use: ["See how exposed and how wasteful the account is; each figure opens where it is acted on", "Sensitive means the tags SENSITIVE_TAGS names; when masks hang on other tags the masked share shows amber, and other tags give a different result"],
    how: ["Causes: findings of one rule behind the same role; masked share: sensitive columns with a masking policy; waste: warehouse seconds of writes to tables nobody read"],
    reads: ["GRANTS_TO_ROLES / GRANTS_TO_USERS (about 2 h behind)", "TAG_REFERENCES / POLICY_REFERENCES (about 2 h behind)", "ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "waste.writes": {
    shows: ["Tables written in the activity window that nobody read: not directly, not through a view, not through anything built from them", "Warehouse seconds of those writes, by warehouse and by the procedure, task or user that ran them"],
    use: ["Find pipelines that fill tables nobody uses, and stop or slow them"],
    how: ["Warehouse seconds per table written, from the queries' execution time; never read: no read of it, through a view or anything built from it"],
    reads: ["ACCESS_HISTORY (about 3 h behind)", "QUERY_HISTORY (about 45 min behind)"],
  },
  "waste.copies": {
    shows: ["Tables data is copied into (COPY, INSERT ... SELECT, MERGE, CTAS) that nobody read", "Still there in red; dropped since in amber: the copy time was spent, but nothing is left to remove"],
    use: ["Find copies to drop, and sources copied to many places"],
    how: ["Copy targets: tables filled from another table (column lineage); never read as above; dropped since: not in the inventory now"],
    reads: ["ACCESS_HISTORY (about 3 h behind)"],
  },
  "waste.loads": {
    shows: ["Bytes loaded from stages and pipes into tables nobody read"],
    use: ["Find loads to stop, and files nobody needs"],
  },
  "waste.access": {
    shows: ["Access nobody uses: dormant and disabled people holding roles, roles nobody holds, Streamlit apps nobody opened"],
    use: ["Trim roles and grants; each line opens its finding or page"],
  },
  "sens.tags": {
    shows: ["Every tag on columns: how many columns carry it, how many are masked, and whether SENSITIVE_TAGS counts it as sensitive"],
    use: ["Find tags that masking policies use but this app does not count, and add them to SENSITIVE_TAGS"],
    how: ["Every column tag, the columns carrying it, and whether a masking policy covers them (on the column or through the tag)"],
    reads: ["TAG_REFERENCES / POLICY_REFERENCES (about 2 h behind)"],
  },
  "sens.rows": {
    shows: ["Row access policies and the objects they filter"],
    use: ["Check which rows each role gets"],
  },
  "common.protect": {
    shows: ["Objects with sensitive columns or row policies, and what each role gets"],
    use: ["Check masking and row filters per object"],
  },
  "common.roleuse": {
    shows: ["People holding the role who used it in the query history"],
    use: ["Find holders who never use it"],
  },
  "compare.plan": {
    shows: ["The grants to add or remove to match the other one"],
    use: ["Copy the text for an access request"],
  },
  "compare.diff": {
    shows: ["Objects where the two differ, and where they are the same"],
    use: ["Explain why two people or roles see different things"],
  },
  "plan.cut": {
    shows: ["What the planned changes take away"],
    use: ["Check the plan before raising it"],
  },
  "plan.loses": {
    shows: ["Who loses what under the plan"],
    use: ["Warn the people it touches"],
  },
  "request.text": {
    shows: ["Ready text for an access ticket"],
    use: ["Paste it into the ticket; the app grants nothing"],
  },
};
