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
};
