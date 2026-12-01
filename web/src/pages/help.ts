// Card tips (the i next to a card title): what the card shows and what to do with it. Short bullets, no repeat of the
// card's own subtitle. Keyed "<page>.<card>"; the Activity section keys its cards by their SQL key.
import type { CardHelp } from "../components";

export const HELP: Record<string, CardHelp> = {
  "activity.ddl": {
    shows: ["Every CREATE, ALTER and DROP in the window", "Who ran it, with which role, and when"],
    use: ["Spot changes made by hand instead of by deployment", "Find who changed an object before an incident"],
  },
  "activity.matrix": {
    shows: ["Queries per pair: role × client, table × client, table × role, statement × client"],
    use: ["Find a role used from an unexpected tool, e.g. a service role from a desktop client", "See which tools really touch each table"],
  },
  "activity.runtime": {
    shows: ["Queries a container-runtime app ran as its own Snowflake user", "The role it ran as, and who can open the app"],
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
    shows: ["Whole databases and schemas where nothing was read or written"],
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
};
