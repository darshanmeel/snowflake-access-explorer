"""Synthetic twin of a big account: twin(scale, seed) returns the dict access.fake() returns, shaped like one real
account's profile (counts, histograms and ratios only, below; every name is made up), with findings for all 30 rules.
Every snapshot table is filled: grants, users, tags, policies, object use, a million activity rows (reads, writes and
DDL by procedures, tasks and people; reads through views; copy and join hops; stage commands), object dependencies
(view chains, external tables on stages), column lineage, columns, a year of file loads, Streamlit apps, streams and
objects no role owns.

FAKE=twin loads it instead of access.fake() (FAKE_SCALE, default 1; python run.py --fake twin --scale 0.1), with
ROLE_PREFIXES=R_F_,R_T_ unless set. scale < 1 shrinks every count; the same scale and seed give the same data.
"""
import bisect
import os
import random
from datetime import datetime, timedelta

import access as a

END = datetime(2026, 11, 2, 7, 0)
# the profile at scale 1: (low, high) buckets -> count
USERS, SERVICE, WITH_ROLES, DISABLED_ROLES, DISABLED_LOGIN = 6057, 9, 3721, 47, 81
SNOWFLAKE_SERVICE, TYPED = 77, 1036  # users Snowflake made for its services; persons with a TYPE (the rest have none)
STATUS = dict(never=3037, disabled=2225, dormant=199)  # the other persons are active
LOGIN_ACTIVE = {(0, 7): 232, (8, 30): 181, (31, 89): 128}
LOGIN_OLD = {(91, 180): 90, (181, 365): 156, (366, 386): 17}
ROLES_PER_USER = {(1, 1): 3448, (2, 2): 157, (3, 4): 57, (5, 9): 29}
USERS_PER_ROLE = {(1, 1): 24, (2, 2): 7, (3, 4): 5, (5, 9): 9, (10, 19): 6, (20, 49): 6, (50, 99): 1, (100, 499): 2}
ADMINS = dict(ACCOUNTADMIN=6, ORGADMIN=3, SECURITYADMIN=6, SYSADMIN=15)
# the profile splits names on dots, so a user named like first.last@domain counts as a "schema" with one object and
# its first part as a "database": the 1-49 database buckets and the 1-object schemas are user names (NAME_SHARE)
BIG_DBS, MANAGED_DBS = 108, 100
SCHEMAS = {(1, 1): 18, (2, 2): 25, (3, 4): 34, (5, 9): 50, (10, 19): 1333, (20, 49): 537, (50, 99): 164,
           (100, 499): 386, (500, 999): 40}
MID_DBS = {(50, 99): 9, (100, 499): 18, (500, 999): 12}
NAME_SHARE = {(1, 1): 1933, (2, 2): 324, (3, 4): 255, (5, 9): 164, (10, 19): 66, (20, 49): 28}  # persons per first name
OBJECTS, SCHEMA_OBJECTS, FUTURE_SCHEMAS, MANAGED, NO_WRITE, EXECUTE = 214022, 2718, 3190, 1075, 3, 762
KINDS = {"TABLE": 54000, "PROCEDURE": 47444, "VIEW": 31180, "EXTERNAL TABLE": 26463, "STAGE": 4618, "FILE FORMAT": 545,
         "FUNCTION": 500, "DYNAMIC TABLE": 540, "MATERIALIZED VIEW": 450, "SECRET": 250, "EVENT TABLE": 200,
         "ICEBERG TABLE": 200, "TASK": 120,
         "ROW ACCESS POLICY": 2369, "MASKING POLICY": 832, "NOTEBOOK": 118, "SEMANTIC VIEW": 25}
PREFIX = {"TABLE": "TBL", "PROCEDURE": "SP", "VIEW": "VW", "EXTERNAL TABLE": "EXT", "STAGE": "STG", "FILE FORMAT": "FF",
          "FUNCTION": "FN", "DYNAMIC TABLE": "DT", "MATERIALIZED VIEW": "MV", "SECRET": "SEC", "EVENT TABLE": "EVT",
          "ICEBERG TABLE": "ICE", "TASK": "TSK", "STREAM": "STR", "STREAMLIT": "ST", "ROW ACCESS POLICY": "RAP",
          "MASKING POLICY": "MP", "NOTEBOOK": "NB", "SEMANTIC VIEW": "SV", "SEQUENCE": "SEQ", "TAG": "TAG",
          "PIPE": "PIPE"}
READABLE = {"TABLE", "VIEW", "EXTERNAL TABLE", "DYNAMIC TABLE", "MATERIALIZED VIEW", "EVENT TABLE", "ICEBERG TABLE"}
FUTURE = ["TABLE", "VIEW", "EXTERNAL TABLE", "FILE FORMAT", "FUNCTION", "MATERIALIZED VIEW", "PROCEDURE", "SEQUENCE",
          "STAGE", "STREAM", "TASK"]  # plus DYNAMIC TABLE in 1671 of 2369 schemas
FUNCS = dict(READER=19, ENGINEER=18, STEWARD=18, USAGE=15, VIEWER=12, G=6, CO=5)  # functional roles by suffix
GROUPS, LEGACY, DB_ROLES, WAREHOUSES, INTEGRATIONS, APPS, GONE_APPS = 16, 6, 203, 62, 97, 17, 4
EXT_READ = .5  # external tables a READ role reads; the others only their pipeline
DEPLOY_OWNS = .6  # share of schemas whose objects the build's functional role owns itself
OWNER_UPDATES, OWNER_TRUNCATES, SENS_SCHEMAS, SENS_OBJECTS, SENS_COLUMNS = 17058, 10000, 40, 374, 2068
TAG_SHAPES = {"GOVERNANCE.TAGS.DATA_DOMAIN_CODE": 5555, "GOV_TAG_HUB_DB.TAGS.DATA_OWNER_TEAM": 5552,
              "GOV_DB.TAGS.RETENTION_CLASS_CODE": 2259, "GOV_TAG_HUB_DB_2.TAGS.MASKING_GROUP_KEY": 2238,
              "GOV_TAG_DB.TAGS.SOURCE_SYSTEM_CODE": 2203, "GOV_DB2_TAGS.TAGS.REGION_ACCESS_KEY": 1111}
SCHEMA_TAGS, MASKED, ROW_POLICIES, TAGGED, MASKS, ROW_NAMES = 5, 16943, 8396, 650, 171, 1651  # tagged objects, policy names
OWNER_READS = {(1, 1): 296, (2, 2): 568, (3, 4): 203, (5, 9): 49}  # READ roles of other schemas an owner holds
# account privileges -> holders (ACCOUNTADMIN first); PUBLIC holds the artifact ones Snowflake grants it
ACCOUNT = {"VIEW LINEAGE": 7, "CREATE DATABASE": 6, "MANAGE USER SUPPORT CASES": 5, "USE AI FUNCTIONS": 4,
           "CREATE WAREHOUSE": 4, "CREATE ROLE": 4, "EXECUTE TASK": 4, "MANAGE GRANTS": 4, "CREATE USER": 3,
           "CREATE INTEGRATION": 3, "CREATE NETWORK POLICY": 3, "BIND SERVICE ENDPOINT": 3, "MODIFY EVENT TABLE": 2,
           "MANAGE ACCESS ON FILE ARTIFACTS": 2, "MANAGE BILLING": 2, "PURCHASE DATA EXCHANGE LISTING": 2,
           "APPLY TAG": 2, "MANAGE ACCESS ON CHART ARTIFACTS": 2, "MONITOR USAGE": 2, "CREATE LISTING": 2,
           "MANAGE ARTIFACT PUBLICATION": 2, "MANAGE ACCESS ON THREAD ARTIFACTS": 2,
           "MANAGE ACCESS ON DASHBOARD ARTIFACTS": 2, "MANAGE ACCESS ON REPORT ARTIFACTS": 2,
           "APPLY MASKING POLICY": 2, "EXECUTE AGENT TASK": 2, "MANAGE ORGANIZATION SUPPORT CASES": 1,
           "MONITOR ROLE": 1, "CREATE MIGRATION": 1, "MONITOR SECURITY": 1, "MODIFY SESSION TRACE LEVEL": 1,
           "DELETE LINEAGE": 1, "EXECUTE AUTO CLASSIFICATION": 1, "CREATE SNOWFLAKE INTELLIGENCE": 1,
           "CREATE CATALOG INTEGRATION": 1, "MANAGE CALLER GRANTS": 1, "MODIFY LOG LEVEL": 1,
           "ALTER EVENT ROUTING TABLE": 1, "APPLY JOIN POLICY": 1, "MANAGE EVENT SHARING": 1}
PUBLIC_PRIVS = ["VIEW LINEAGE", "USE AI FUNCTIONS", "BIND SERVICE ENDPOINT", "MANAGE ACCESS ON FILE ARTIFACTS",
                "MANAGE ACCESS ON CHART ARTIFACTS", "MANAGE ACCESS ON THREAD ARTIFACTS",
                "MANAGE ACCESS ON DASHBOARD ARTIFACTS", "MANAGE ACCESS ON REPORT ARTIFACTS", "MANAGE ARTIFACT PUBLICATION"]
ADMIN_ACCOUNT, CUSTOM_ACCOUNT = 142, 33  # account grants held by admin roles, by other roles (PUBLIC aside)
EXTRA = ["CREATE SHARE", "IMPORT SHARE", "CREATE ACCOUNT", "CREATE COMPUTE POOL", "CREATE DATA EXCHANGE LISTING",
         "CREATE APPLICATION", "CREATE APPLICATION PACKAGE", "CREATE CREDENTIAL", "CREATE EXTERNAL VOLUME",
         "CREATE FAILOVER GROUP", "CREATE REPLICATION GROUP", "CREATE ORGANIZATION LISTING", "EXECUTE MANAGED TASK",
         "EXECUTE ALERT", "IMPORT ORGANIZATION LISTING", "MONITOR EXECUTION", "OVERRIDE SHARE RESTRICTIONS",
         "RESOLVE ALL", "APPLY ROW ACCESS POLICY", "APPLY AGGREGATION POLICY", "APPLY PROJECTION POLICY",
         "APPLY SESSION POLICY", "APPLY PASSWORD POLICY", "APPLY AUTHENTICATION POLICY", "APPLY PACKAGES POLICY",
         "ATTACH POLICY", "AUDIT", "MANAGE ACCOUNT SUPPORT CASES", "EXECUTE MANAGED ALERT", "MANAGE WAREHOUSES",
         "MANAGE LISTING AUTO FULFILLMENT"]
# activity (ACCESS_HISTORY + QUERY_HISTORY, 61 days) and object use (27 weeks)
ACT_USERS, INFO_ROWS, APP_ROWS, UNKNOWN_ROWS, PERSON_CHANGES, SPIKES = 534, 10817, 8034, 1359, 1008, 511
ACTIONS = dict(READ=406140, DDL=173535, WRITE=133424, BASE=131173, MOVE=117944, JOIN=41443, FILE=4768)
ROWS_PER_USER = {(1, 1): 21, (2, 2): 24, (3, 4): 72, (5, 9): 98, (10, 19): 180, (20, 49): 83, (50, 99): 28,
                 (100, 499): 30, (500, 999): 9, (1000, 20000): 24}
QUERIES_PER_ROW = {(1, 1): 459913, (2, 2): 69364, (3, 4): 36663, (5, 9): 26300, (10, 19): 10398, (20, 49): 15641,
                   (50, 99): 3475, (100, 499): 6144, (500, 999): 1100, (1000, 3000): 1043}  # 500-999 raised: spikes and the other buckets pull from it
# rows per QUERY_TYPE within each ACTION (READ rows of a write: what it read; BASE rows take their READ row's type)
QTYPES = {"READ": {"SELECT": 194779, "DESCRIBE": 48192, "INSERT": 60000, "MERGE": 45000, "CALL": 25000,
                   "CREATE_VIEW": 20000, "CREATE_TABLE_AS_SELECT": 8000, "SHOW": 2821},
          "DDL": {"CREATE_VIEW": 50000, "EXTERNAL_TABLE_REFRESH": 37435, "CREATE": 30000, "CREATE_TABLE": 20000,
                  "ALTER": 17000, "CREATE_TABLE_AS_SELECT": 8000, "CREATE_EXTERNAL_TABLE": 5446, "DROP": 4249,
                  "GRANT": 2786, "CREATE_MASKING_POLICY": 1654, "CREATE_ROW_ACCESS_POLICY": 1517},
          "WRITE": {"INSERT": 35000, "MERGE": 33000, "TRUNCATE_TABLE": 26159, "COPY": 20000, "UPDATE": 11640, "DELETE": 6297},
          "MOVE": {"INSERT": 50000, "MERGE": 35000, "CREATE_TABLE_AS_SELECT": 8000},  # COPY: the hops from a stage
          "JOIN": {"INSERT": 20000, "MERGE": 19000, "CREATE_TABLE_AS_SELECT": 2443},
          "FILE": {"GET_FILES": 1900, "PUT_FILES": 1800, "LIST_FILES": 900, "REMOVE_FILES": 168}}
OPS = {"CREATE_VIEW": "CREATE", "CREATE": "CREATE", "CREATE_TABLE": "CREATE", "CREATE_TABLE_AS_SELECT": "CREATE",
       "CREATE_EXTERNAL_TABLE": "CREATE", "CREATE_MASKING_POLICY": "CREATE", "CREATE_ROW_ACCESS_POLICY": "CREATE",
       "ALTER": "ALTER", "EXTERNAL_TABLE_REFRESH": "ALTER", "DROP": "DROP", "GRANT": "GRANT", "DESCRIBE": "DESCRIBE",
       "SHOW": "SHOW"}  # OPERATION of a DDL (and of the looks DESCRIBE / SHOW); a fourth of the creates REPLACE, of the grants REVOKE
BUILD_MIX = dict(READ=.55, DDL=.26, WRITE=.19)  # a builder's own rows; persons read
PROC_SHARE, PROCS, TASK_ROWS, TASKS_RUN = .6, 917, 510, 3  # builder rows run by a procedure; procedures and tasks that ran
PAIR_DAYS = [1] * 10 + [2, 2, 3, 4, 6, 10, 20, 40]  # days a user uses one object
CLIENTS = {"Go": 424531, ".NET": 236655, "PythonConnector": 225597, "ODBC": 73174, "PythonSnowpark": 16395,
           "JavaScript": 15994, "JDBC": 12679, "SQLAPI": 95}
PERSON_CLIENTS = {"ODBC": 50, "JavaScript": 15, "JDBC": 12, "PythonConnector": 15, ".NET": 5, "Go": 3}
ACT_WAREHOUSES, SESSIONS, OFF_HOURS = 43, 144290, .03  # warehouses that ran queries; persons' rows outside work hours
USE_ROWS, USE_USERS, USE_WEEKS, USE_WRITE, USE_BASE = 333291, 976, 27, .22, .24
# object dependencies: views on tables and views (chains), external tables on their stage
VIEW_REFS = {(1, 1): 27700, (2, 2): 1565, (3, 4): 2070, (5, 9): 1135, (10, 19): 70, (20, 49): 113, (100, 499): 1}
VIEW_DEPTH = {2: 2495, 3: 450, 4: 193, 5: 70, 6: 35, 7: 20, 8: 12, 9: 6}  # views this many views above a table; the rest 1
OTHER_DEPS = {"FUNCTION": 377, "TASK": 17, "STREAM": 6, "MATERIALIZED VIEW": 5}
STAGE_LOCATION = 20  # external tables a deep read linked to their stage; the others BY_ID only
# column lineage (365 days): READ (a view's base columns), COPY (column copies), MOVE / JOIN (object hops)
LINEAGE = dict(READ=596710, COPY=316682, MOVE=29753, JOIN=12477)
FAN_IN = {(1, 1): 27332, (2, 2): 2403, (3, 4): 6425, (5, 9): 1729, (10, 19): 1195, (20, 49): 293, (50, 99): 10}
HOP_ACTIVE, HOP_DAYS = .6, {(1, 1): 40, (2, 4): 30, (5, 9): 15, (10, 30): 10, (31, 61): 5}  # hops seen in 61 days
# files (COPY_HISTORY, PIPE_USAGE_HISTORY, 365 days; 80,155 rows, 90% from external stages): objects by days seen
FILE_DAYS = {(1, 1): 2312, (2, 2): 38, (3, 4): 27, (5, 9): 26, (10, 19): 15, (20, 49): 25, (50, 99): 21, (100, 364): 30}
TARGETS = {(1, 1): 15, (2, 9): 30, (10, 29): 35, (30, 60): 20}  # tables one stage loads, from REGULAR of them
REGULAR = 800
FAILED, PARTIAL, PIPES = 11, 8, 2
# columns (ACCOUNT_USAGE.COLUMNS): objects by COLUMN_LIST length in characters, shared lists
COLUMN_LEN = {(1, 1): 3, (2, 2): 71, (3, 4): 16, (5, 9): 1851, (10, 19): 520, (20, 49): 13445, (50, 99): 18094,
              (100, 499): 42187, (500, 999): 18913, (1000, 9999): 16134, (10000, 30000): 261}
COLUMN_LISTS = 4913
STREAMS = dict(Table=5, View=4)
UNOWNED = {"PROCEDURE": 648, "SCHEMA": 273, "TABLE": 199, "FUNCTION": 169, "TASK": 139, "DATABASE": 118, "VIEW": 72,
           "TAG": 10, "STREAM": 9, "EVENT TABLE": 8, "SEQUENCE": 5, "INTEGRATION": 2, "STAGE": 1, "STREAMLIT": 1}
USAGE_USERS = 395  # users with a role and warehouse used (1.7 roles, 1.4 warehouses each)
RUNTIMES = ["SYSTEM$ST_CONTAINER_RUNTIME_PY3_11", "SYSTEM$WAREHOUSE_RUNTIME", "SYSTEM$ST_CONTAINER_RUNTIME_PY3_12"]
MAIN_FILES = ["streamlit_app.py", "app.py", "main.py", "Home.py", "dashboard.py", "run.py"]
TEAMS = ["SALES", "FINANCE", "HR", "MARKETING", "RISK", "SUPPLY", "OPS", "PRODUCT", "CLAIMS", "PRICING", "FRAUD",
         "LOGISTICS", "BILLING", "CUSTOMER", "PAYMENTS", "TREASURY", "AUDIT", "LEGAL", "DATA", "PLATFORM", "QUALITY",
         "RESEARCH", "CREDIT", "SERVICE"]
LAYERS = ["RAW", "STAGE", "CLEAN", "CORE", "MART", "REPORT", "SANDBOX", "ARCHIVE", "LANDING", "CURATED", "PUBLISH",
          "AUDIT", "REF", "ODS", "EXPORT", "WORK"]
PII = [("EMAIL", "EMAIL", "IDENTIFIER"), ("PHONE", "PHONE_NUMBER", "IDENTIFIER"), ("BIRTH_DATE", "DATE_OF_BIRTH",
       "QUASI_IDENTIFIER"), ("LAST_NAME", "NAME", "IDENTIFIER"), ("POSTCODE", "POSTAL_CODE", "QUASI_IDENTIFIER"),
       ("IBAN", "BANK_ACCOUNT", "SENSITIVE"), ("NATIONAL_ID", "NATIONAL_IDENTIFIER", "IDENTIFIER"),
       ("CLIENT_IP", "IP_ADDRESS", "QUASI_IDENTIFIER"), ("SALARY", "SALARY", "SENSITIVE")]


ENVS, REGIONS = ["DEV", "TEST", "ACC", "PROD"], ["EMEA", "NORDICS", "AMERICAS", "APAC", "GLOBAL", "CENTRAL_EUROPE"]
DOMAINS = ["SALES", "SUPPLY_CHAIN_PLANNING", "CUSTOMER_SERVICE", "PRODUCT_INFORMATION", "FINANCIAL_CONTROLLING", "ORDER_MANAGEMENT",
           "WORKFORCE", "MARKETING_CAMPAIGNS", "STORE_OPERATIONS", "LOGISTICS_TRACKING"]
COL_WORDS = ["ID", "CODE", "NAME", "DATE", "TS", "AMOUNT", "QTY", "FLAG", "TYPE", "KEY", "DESC", "STATUS", "VALUE", "PCT", "NO"]
SHORT = ["A", "ID", "KEY", "CODE", "VALUE"]  # the columns of a very short list
WORDS = ["CUSTOMER", "ORDER", "LINE", "SNAPSHOT", "DAILY", "STAGING", "HISTORY", "CURRENT", "INVOICE", "SHIPMENT", "PLAN", "FORECAST",
         "PRODUCT", "HIERARCHY", "STORE", "EVENT", "DELTA", "FULL_LOAD", "MAPPING", "REFERENCE"]


def spell(rng, name):
    """One name in a thousand was made in quotes: lower case, with a space."""
    return name.lower().replace("_", " ", 1) if rng.random() < .001 else name


def long_name(rng, i):
    """An object's words: 1 to 5 of them, now and then a very long name (94 characters on the account)."""
    return "_".join(rng.choice(WORDS) for _ in range(rng.choices([1, 2, 3, 4, 10], [30, 35, 24, 10, 1])[0]))


def spread(rng, hist, n):
    """n values drawn from a histogram {(low, high): count}: each bucket's share of n (largest remainders), shuffled."""
    total = sum(hist.values())
    want = {b: c * n / total for b, c in hist.items()}
    got = {b: int(v) for b, v in want.items()}
    for b in sorted(want, key=lambda b: got[b] - want[b])[:n - sum(got.values())]:
        got[b] += 1
    out = [rng.randint(lo, hi) for (lo, hi), c in got.items() for _ in range(c)]
    rng.shuffle(out)
    return out


def draw(rng, hist):
    """One value from a histogram."""
    lo, hi = rng.choices(list(hist), weights=list(hist.values()))[0]
    return rng.randint(lo, hi)


def stamp(t):
    return t.strftime("%Y-%m-%d %H:%M")


def layer(sc):
    """A schema's place in the flow (LAYERS: RAW, STAGE, CLEAN, CORE, MART, ...): data moves to a later one."""
    return LAYERS.index(sc.split("_")[0])


def columns(rng, n, objs, extra):
    """COLUMN rows: every table-like object's columns, as long as COLUMN_LEN says, from COLUMN_LISTS shared lists;
    extra: {object: columns it has besides (its tagged ones)}. Returns (rows, {object: [columns]})."""
    pool = [f"{w}_{x}" + (f"_{i}" if i else "") for i in range(90) for w in WORDS for x in COL_WORDS]
    rng.shuffle(pool)
    lists = []
    for size in sorted(spread(rng, COLUMN_LEN, n(COLUMN_LISTS))):
        cs, at, k = [], rng.randrange(len(pool)), -1
        while k < size:
            c = pool[at % len(pool)] if size > 12 else rng.choice(SHORT)
            at += 1
            if c in cs:
                break
            cs.append(c)
            k += len(c) + 1
        lists.append((k, cs))
    sizes = [k for k, _ in lists]
    rows, of = [], {}
    for o, size in zip(objs, spread(rng, COLUMN_LEN, len(objs))):
        cs = lists[min(len(lists) - 1, max(0, bisect.bisect_left(sizes, size) + rng.randint(-2, 2)))][1]
        if o in extra:
            cs = cs + [c for c in dict.fromkeys(extra[o]) if c not in cs]
        of[o] = cs
        rows.append(dict(OBJECT_NAME=o, COLUMN_LIST=chr(31).join(cs)))
    return rows, of


def dependencies(rng, n, schemas):
    """DEPENDENCY rows: each view on 1 to 150 tables (VIEW_REFS), some on a view of their database, in chains up to 9
    views deep (VIEW_DEPTH); each external table on a stage of its database (BY_ID, STAGE_LOCATION for a few, as a
    deep read links them); some functions, tasks and materialized views. A few tables of each database are behind
    many views. Returns (rows, {view: the tables under it, through its views})."""
    tabs, near, views, other, stages = {}, {}, [], {}, {}
    for d, sc, objs in schemas:
        for o, k in objs:
            if k == "TABLE":
                tabs.setdefault(d, []).append(o)
                near.setdefault((d, sc), []).append(o)
            elif k == "VIEW":
                views.append((d, sc, o))
            elif k == "STAGE":
                stages.setdefault(d, []).append(o)
            elif k in OTHER_DEPS or k == "EXTERNAL TABLE":
                other.setdefault(k, []).append((d, o))
    every = [t for ts in tabs.values() for t in ts]
    every_stage = [s for ss in stages.values() for s in ss]

    def table(d, sc):
        ts, r = tabs.get(d) or every, rng.random()
        if r < .05:
            return ts[0]
        if r < .2:
            return ts[rng.randrange(min(10, len(ts)))]
        if r < .55 and (d, sc) in near:
            return rng.choice(near[(d, sc)])
        return ts[rng.randrange(len(ts))]
    rows = []

    def link(o, ot, r, rt, how="BY_NAME"):
        rows.append(dict(OBJECT_NAME=o, OBJECT_TYPE=ot, REFERENCED_NAME=r, REFERENCED_TYPE=rt, DEPENDENCY_TYPE=how))
    rng.shuffle(views)
    depth, k = {}, 0
    for dep, c in sorted(VIEW_DEPTH.items()):
        for v in views[k:k + n(c)]:
            depth[v[2]] = dep
        k += n(c)
    level, below = {}, {}
    for d, sc, v in sorted(views, key=lambda x: depth.get(x[2], 1)):
        dep, refs = depth.get(v, 1), {}
        up = level.get((d, dep - 1)) or level.get(dep - 1)
        if dep > 1 and up:
            refs.update((v, "VIEW") for v in rng.sample(up, min(len(up), rng.choice([1, 1, 2, 3]))))
        else:
            dep = 1
        want = draw(rng, VIEW_REFS)
        for _ in range(want * 2):
            if len(refs) >= want:
                break
            refs.setdefault(table(d, sc), "TABLE")
        for r, rt in refs.items():
            link(v, "VIEW", r, rt)
        below[v] = list(dict.fromkeys(t for r, rt in refs.items() for t in (below.get(r, [])[:20] if rt == "VIEW" else [r])))
        level.setdefault((d, dep), []).append(v)
        level.setdefault(dep, []).append(v)
    for i, (d, o) in enumerate(other.get("EXTERNAL TABLE", [])):
        ss = stages.get(d) or every_stage
        if ss:
            s = ss[rng.randrange(min(3, len(ss)))] if rng.random() < .7 else rng.choice(ss)
            link(o, "EXTERNAL TABLE", s, "STAGE", "BY_ID")
            if i < n(STAGE_LOCATION):
                link(o, "EXTERNAL TABLE", s, "STAGE", "STAGE_LOCATION")
    for k, c in OTHER_DEPS.items():
        for d, o in (other.get(k) or [])[:n(c)]:
            if k == "TASK":
                ts = [t for dd, t in other["TASK"] if dd == d and t != o]
                if ts:
                    link(o, k, rng.choice(ts), "TASK")
            elif k == "FUNCTION" and rng.random() < .15:
                link(o, k, rng.choice(other["FUNCTION"])[1], "FUNCTION")
            elif k != "STREAM":  # streams: twin() links its own
                link(o, k, table(d, None), "TABLE")
    return rows, below


def files(rng, n, stages, tables, raw, pipes):
    """FILES rows over 365 days, as COPY_HISTORY and PIPE_USAGE_HISTORY give them: most objects load once
    (FILE_DAYS), a few every day, hour or weekday for months: a stage into several tables (TARGETS), a table from its
    own stage (internal stage, user stage: the table is the object), a pipe (its PIPE rows, and its loads VIA it). A
    few regular flows miss a day, come late or early, carry ten times the files, or fail (LOAD_FAILED,
    PARTIALLY_LOADED) in the last days. pipes: [(pipe, stage, table)]; raw: the tables stages load. Returns (rows,
    flows: [(stage, table, days ago of its loads, UTC hour)])."""
    e, out, flows = END.date(), [], []
    days = sorted(spread(rng, FILE_DAYS, n(sum(FILE_DAYS.values()))), reverse=True)[len(pipes):]
    kinds = ["internal stage"] * n(20) + ["stage"] * n(8) + ["user stage"] * n(2)
    bad_ones = ["missed", "late", "early", "volume", "failed", "partial"]

    def load(obj, kind, tgt, i, h, f, via=None, act="LOADED", hourly=False):
        d = (e - timedelta(days=i)).isoformat()
        hs = {str(x): f for x in range(24)} if hourly else {str(h): f}
        f *= len(hs)
        b = int(f * 10 ** rng.uniform(3.8, 7.4))
        out.append(dict(DAY=d, OBJECT_NAME=obj, KIND=kind, SOURCE="PIPE" if kind == "pipe" else "COPY", ACTION=act,
                        TARGET_NAME=tgt, VIA=via, FILES=f, BYTES=b, ROWS_LOADED=None if kind == "pipe" else
                        0 if act == "LOAD_FAILED" else max(1, int(b / 10 ** rng.uniform(1.6, 2.4))),
                        LAST_AT=f"{d} {max(map(int, hs)):02}:{rng.randrange(60):02}", HOURS=hs))
    for p, stg, tgt in pipes:  # Snowpipe: files all day, every day
        for i in range(1, 361):
            f = rng.randint(1, 4)
            load(p, "pipe", None, i, 0, f, hourly=True)
            load(stg, "stage", tgt, i, 0, f, via=p, hourly=True)
    stg_pool, tab_pool = stages[:], tables[:]
    rng.shuffle(stg_pool)
    rng.shuffle(tab_pool)
    for j, dn in enumerate(days):
        kind = kinds[j] if j < len(kinds) else rng.choices(["stage", "internal stage", "user stage"], [89, 10, 1])[0]
        if kind == "stage":
            obj = stg_pool[j % len(stg_pool)]
            tg = list(dict.fromkeys(rng.choice(raw[:n(REGULAR)] if dn > 1 else raw) for _ in range(draw(rng, TARGETS) if dn > 1 else rng.randint(1, 2))))
        else:
            obj = tab_pool[j % len(tab_pool)]
            tg = [obj]
        h, cadence = rng.choice([1, 2, 3, 4, 5, 6, 22, 23]), rng.choices(["daily", "weekdays", "hourly"], [83, 15, 2])[0]
        start = 1 if dn >= 20 and rng.random() < .8 else None
        if dn >= 20:  # a regular flow: up to yesterday (most) or stopped some time ago
            span = [i for i in range(start or rng.randint(2, max(2, 366 - dn)), 366)
                    if cadence != "weekdays" or (e - timedelta(days=i)).weekday() < 5][:dn]
        else:
            span = sorted(rng.sample(range(1, 366), dn))
        bad = bad_ones.pop(0) if bad_ones and start and kind == "stage" and cadence != "hourly" else None
        f0 = {t: draw(rng, {(1, 1): 40, (2, 2): 25, (3, 8): 30, (9, 100): 4.8, (101, 2000): .2}) for t in tg}
        for i in span:
            if bad == "missed" and i == 3:
                continue
            hh = (h + 4) % 24 if bad == "late" and i == 2 else (h - 5) % 24 if bad == "early" and i == 4 else h
            for t in tg:
                load(obj, kind, t, i, hh, f0[t] * (10 if bad == "volume" and i == 1 else 1), hourly=cadence == "hourly")
            if bad in ("failed", "partial") and i <= 3:
                for _ in range(n(FAILED if bad == "failed" else PARTIAL) // 3 + (i == 1) * (n(FAILED if bad == "failed" else PARTIAL) % 3)):
                    load(obj, kind, tg[0], i, hh, 1, act="LOAD_FAILED" if bad == "failed" else "PARTIALLY_LOADED")
        if kind == "stage":
            flows += [(obj, t, span, h) for t in tg]
    return out, flows


def hops(rng, n, schemas, flows):
    """Object hops (source, target, HOW): every stage flow's stage -> table (MOVE), then tables fed by tables of an
    earlier layer of their database (FAN_IN sources each: the first MOVE, the others MOVE or JOIN), mostly by tables fed
    themselves, so data moves over 3 levels and more (RAW -> STAGE -> CLEAN -> CORE -> MART)."""
    by, ranks = {}, {}
    for d, sc, objs in schemas:
        by.setdefault(d, []).extend((layer(sc), o) for o, k in objs if k == "TABLE")
    for d in by:
        by[d].sort()
        ranks[d] = [r for r, _ in by[d]]
    out = dict.fromkeys((s, t, "MOVE") for s, t, _, _ in flows)
    fed, want = {}, n(LINEAGE["MOVE"]) + n(LINEAGE["JOIN"])
    todo = [(r, d, t) for d, ts in by.items() for r, t in ts if r > 0]
    rng.shuffle(todo)
    for r, d, t in sorted(todo, key=lambda x: x[0]):
        if len(out) >= want:
            break
        top = bisect.bisect_left(ranks[d], r)
        if not top:
            continue
        lower = [x for x in fed.get(d, [])[-50:] if x[0] < r]
        for i in range(draw(rng, FAN_IN)):
            s = rng.choice(lower)[1] if lower and rng.random() < .6 else by[d][rng.randrange(top)][1]
            out.setdefault((s, t, "MOVE" if i == 0 or rng.random() < .4 else "JOIN"))
        fed.setdefault(d, []).append((r, t))
    return list(out)


def lineage(rng, n, pairs, last, below, cols):
    """LINEAGE rows over 365 days: one per object hop (MOVE / JOIN, no columns), the columns each MOVE from a table
    copied (COPY), and the base columns read through a view (READ: once per column without the view's column, some
    with it). last: {(source, target): last seen} of the hops in the activity; the others are older."""
    out, old = [], lambda: stamp(END - timedelta(days=rng.randint(62, 364), hours=rng.randint(0, 23)))  # noqa: E731
    for s, t, how in pairs:
        out.append(dict(OBJECT_NAME=t, COLUMN_NAME=None, SOURCE_NAME=s, SOURCE_COLUMN=None, HOW=how,
                        LAST_USED=last.get((s, t)) or old()))
    k = n(LINEAGE["COPY"])
    for x in out[:]:
        s, t = x["SOURCE_NAME"], x["OBJECT_NAME"]
        if k > 0 and x["HOW"] == "MOVE" and s in cols:
            for c in rng.sample(cols[s][:60], min(k, draw(rng, {(1, 5): 20, (6, 15): 40, (16, 60): 40}), len(cols[s][:60]))):
                out.append(dict(OBJECT_NAME=t, COLUMN_NAME=c, SOURCE_NAME=s, SOURCE_COLUMN=c, HOW="COPY", LAST_USED=x["LAST_USED"]))
                k -= 1
    k = n(LINEAGE["READ"])
    for v, bs in below.items():
        if k <= 0:
            break
        at = stamp(END - timedelta(days=rng.randint(0, 364), hours=rng.randint(0, 23)))
        for b in bs[:5]:
            cs = cols.get(b, [])[:80]
            for c in rng.sample(cs, min(len(cs), draw(rng, {(1, 10): 50, (11, 40): 40, (41, 80): 10}))):
                out.append(dict(OBJECT_NAME=v, COLUMN_NAME=None, SOURCE_NAME=b, SOURCE_COLUMN=c, HOW="READ", LAST_USED=at))
                k -= 1
                if rng.random() < .8:
                    out.append(dict(OBJECT_NAME=v, COLUMN_NAME=c, SOURCE_NAME=b, SOURCE_COLUMN=c, HOW="READ", LAST_USED=at))
                    k -= 1
    return out


def twin(scale=1.0, seed=7):
    rng, F, T = random.Random(seed), a.FUNC, a.TECH
    n = lambda x: max(1, round(x * scale))  # noqa: E731
    pv = []  # (role, privilege, granted on, object, future)
    links, dbr = [], []  # (child, parent): role links, database role links
    # ---- databases, schemas, objects ----
    every_db = [f"{e}_{g}_{m}" for m in DOMAINS for g in REGIONS for e in ENVS]  # 19 to 41 characters, as on the account
    dbs = sorted(rng.sample(every_db, n(BIG_DBS) + n(sum(MID_DBS.values()))), key=lambda d: rng.random())
    big, mid = dbs[:n(BIG_DBS)], dbs[n(BIG_DBS):]
    managed_dbs = big[:n(MANAGED_DBS)]
    users_n, whs_n = n(USERS), n(WAREHOUSES)
    # schema sizes count what the profile counts per schema: its objects, the schema itself and its future grants
    sizes = sorted(spread(rng, SCHEMAS, n(sum(SCHEMAS.values()))))
    small, large = [x for x in sizes if x < 10], [x for x in sizes if x >= 10]
    home = {d: [] for d in big + mid}
    j = 0
    for d, t in zip(mid, spread(rng, MID_DBS, len(mid))):  # a middle database: one big schema or a few small ones
        i = bisect.bisect_right(large, t - 1) - 1
        if t > 10 and i >= 0:
            home[d].append(large.pop(i))
        while j < len(small) and (not home[d] or sum(home[d]) < t):
            home[d].append(small[j])
            j += 1
    for i, x in enumerate(sorted(large + small[j:], reverse=True)):
        home[big[i % len(big)]].append(x)
    named = []  # (db, schema, size)
    for d, ss in home.items():
        seen = {}
        for x in ss:
            w = LAYERS[len(seen) % len(LAYERS)]
            seen[w] = seen.get(w, 0) + 1
            named.append((d, w if seen[w] == 1 else f"{w}_{seen[w]:02}", x))
    cand = [x for x in named if x[0] in managed_dbs and x[2] >= 10] or named[:1]
    managed = rng.sample(cand, min(n(MANAGED), len(cand)))
    for d in managed_dbs:  # every managed database has at least one managed schema
        if not any(x[0] == d for x in managed):
            managed.append(max((x for x in named if x[0] == d), key=lambda x: x[2]))
    mset = {(x[0], x[1]) for x in managed}
    fut = [x for x in managed if x[2] >= 11] + [x for x in named if (x[0], x[1]) not in mset and x[2] >= 11]
    # future grants per schema: they count as its objects, so a schema of 11 may hold only them
    fut = {(x[0], x[1]): FUTURE + ["DYNAMIC TABLE"] * (x[2] > 11 and rng.random() < 1671 / 2369)
           for x in fut[:n(FUTURE_SCHEMAS)]}
    rest = [(x[0], x[1]) for x in named if (x[0], x[1]) not in mset and x[2] >= 2]
    with_schema = mset | set(rng.sample(rest, min(len(rest), max(0, n(SCHEMA_OBJECTS) - len(mset)))))
    kinds, weights = list(KINDS), list(KINDS.values())
    schemas, by = [], {}  # (db, schema, [(object, kind)])
    for d, sc, x in named:
        m = x - len(fut[(d, sc)]) if (d, sc) in fut else x  # its own objects
        objs = [(f"{d}.{sc}.{spell(rng, f'{PREFIX[k]}_{long_name(rng, i)}_{i:04}')}", k) for i, k in enumerate(rng.choices(kinds, weights, k=m), 1)]
        schemas.append((d, sc, objs))
        by[(d, sc)] = objs
    managed = [(d, sc, by[(d, sc)]) for d, sc, _ in managed]
    caps = {}  # (db, schema) -> {cap: role}
    for i, (d, sc, _) in enumerate(managed):
        caps[(d, sc)] = {c: f"{T}{d}_{sc}_{c}" for c in ("OWNER", "READ", "WRITE", "EXECUTE")
                         if not (c == "WRITE" and i < n(NO_WRITE)) and not (c == "EXECUTE" and i >= n(EXECUTE))}
    sens_schemas = [x for x in managed if any(k in ("TABLE", "VIEW") for _, k in x[2])]  # with future grants first (rule 15)
    sens_schemas = sorted(sens_schemas, key=lambda x: (x[0], x[1]) not in fut)[:max(3, n(SENS_SCHEMAS))]
    sens_pool = [o for x in sens_schemas for o, k in x[2] if k in ("TABLE", "VIEW")]
    sens = rng.sample(sens_pool, min(n(SENS_OBJECTS), len(sens_pool)))
    sens += [next(o for o, k in x[2] if k in ("TABLE", "VIEW")) for x in sens_schemas]  # one at least in each
    sens = list(dict.fromkeys(sens))
    sset = {(x[0], x[1]) for x in sens_schemas}
    staff = "AAD_GRP_ALL_STAFF"  # one group nearly everybody is in
    groups = [f"AAD_GRP_{TEAMS[i % len(TEAMS)]}_{i // len(TEAMS) + 1:02}" for i in range(n(GROUPS))]
    legacy = [f"LEGACY_{TEAMS[-1 - i % len(TEAMS)]}_ADMIN" for i in range(n(LEGACY))]
    db_owner = {d: f"{T}{d}_OWNER" if d in managed_dbs else rng.choice(["SYSADMIN"] + legacy) for d in dbs}
    for d in dbs:
        pv.append((db_owner[d], "OWNERSHIP", "DATABASE", d, False))
    for d in managed_dbs:
        links.append((f"{T}{d}_OWNER", F + "DEPLOY"))
    fut_sens, stages = 0, 0
    tables, owner_of = [], {}
    for d, sc, objs in schemas:
        key, name, c = (d, sc), f"{d}.{sc}", caps.get((d, sc), {})
        own = c.get("OWNER") or db_owner[d]
        keeper = F + "DEPLOY" if key not in sset and rng.random() < DEPLOY_OWNS else own
        rd, wr, ex = c.get("READ"), c.get("WRITE"), c.get("EXECUTE")
        if key in with_schema:
            pv.append((own, "OWNERSHIP", "SCHEMA", name, False))
        pv += [(r, "USAGE", p, x, False) for r in (rd, wr, ex) if r for p, x in (("SCHEMA", name), ("DATABASE", d))]
        for o, k in objs:
            owner_of[o] = keeper
            pv.append((keeper, "OWNERSHIP", k, o, False))
            if rd and k in READABLE and (k != "EXTERNAL TABLE" or rng.random() < EXT_READ):  # most are read by their pipeline only
                pv += [(r, "SELECT", k, o, False) for r in ((rd, wr, ex) if k == "DYNAMIC TABLE" else (rd,)) if r]
            elif rd and k == "STAGE" and rng.random() < .2:
                stages += 1
                pv.append((rd, "READ" if stages <= n(41) else "USAGE", k, o, False))
                if wr and stages <= n(29):
                    pv.append((wr, "WRITE", k, o, False))
            elif ex and k == "SECRET":
                pv.append((ex, "USAGE", k, o, False))
            if wr and k == "TABLE":
                pv += [(wr, p, k, o, False) for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")]
            if ex and k in ("PROCEDURE", "FUNCTION"):
                pv.append((ex, "USAGE", k, o, False))
            if k == "TABLE" and c:
                tables.append(o)
        if c:
            links.append((c["OWNER"], f"{T}{d}_OWNER"))
            if wr:
                links.append((rd, wr))
        if key in fut:
            fk = fut[key]
            pv += [(own, "OWNERSHIP", k, f"{name}.<{k}>", True) for k in fk]
            fut_sens += key in sset
            if rd and (key not in sset or fut_sens <= n(3)):  # rule 15 on a few
                pv += [(rd, "SELECT", k, f"{name}.<{k}>", True) for k in ("TABLE", "VIEW", "EXTERNAL TABLE", "MATERIALIZED VIEW", "STREAM")
                       + ("DYNAMIC TABLE",) * ("DYNAMIC TABLE" in fk)]
                pv += [(rd, "USAGE", k, f"{name}.<{k}>", True) for k in ("SEQUENCE", "FILE FORMAT", "STAGE")]
            if wr:
                pv += [(wr, p, "TABLE", f"{name}.<TABLE>", True) for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")]
                pv += [(wr, "USAGE", k, f"{name}.<{k}>", True) for k in ("SEQUENCE", "FILE FORMAT")]
            if ex:
                pv += [(ex, "USAGE", k, f"{name}.<{k}>", True) for k in ("PROCEDURE", "FUNCTION")]
    for i, x in enumerate(managed):  # CREATE on schemas, some held by READ roles (rule 23)
        c = caps[(x[0], x[1])]
        if i < n(53):
            pv.append((c["READ"] if i < n(10) else c.get("WRITE", c["READ"]), "CREATE VIEW", "SCHEMA", f"{x[0]}.{x[1]}", False))
        if i < n(13):
            pv.append((c["READ"] if i % 3 == 0 else c["OWNER"], "CREATE TABLE", "SCHEMA", f"{x[0]}.{x[1]}", False))
    pv += [(f"{T}{d}_OWNER", "CREATE SCHEMA", "DATABASE", d, False) for d in managed_dbs[:n(42)]]
    allcaps = list(caps.values())
    reads = [c["READ"] for c in allcaps]
    writes = [c["WRITE"] for c in allcaps if "WRITE" in c]
    execs = [c["EXECUTE"] for c in allcaps if "EXECUTE" in c]
    owners = [c["OWNER"] for c in allcaps]
    sens_reads = [caps[(x[0], x[1])]["READ"] for x in sens_schemas]
    # an owner reads other schemas (lineage): most READ roles feed one or two owners, a few shared ones many
    slots = [o for o, c in zip(owners, spread(rng, OWNER_READS, len(owners))) for _ in range(c)]
    shared = reads[::-1][:n(90)]  # from the end: the first READ roles carry rule findings
    feed = [r for i, r in enumerate(shared) for _ in range(25 if i < n(30) else 12)]
    feed += [reads[i % max(1, len(reads) - n(90))] for i in range(max(0, len(slots) - len(feed)))]
    rng.shuffle(slots)
    rng.shuffle(feed)
    links += list(dict.fromkeys((r, o) for r, o in zip(feed, slots) if r[:-5] != o[:-6]))
    links += [(o, F + "DEPLOY") for o in owners if rng.random() < .85]  # the build holds the schema owners too
    upd = rng.sample(owners, max(1, len(owners) // 2))
    seen = set()
    for i in range(n(OWNER_UPDATES) * 2):  # rule 18: an OWNER role holds only UPDATE (and TRUNCATE) on tables it does not own
        if len(seen) >= n(OWNER_UPDATES) or not tables:
            break
        r, t = rng.choice(upd), rng.choice(tables)
        if owner_of[t] != r and (r, t) not in seen:
            seen.add((r, t))
            pv.append((r, "UPDATE", "TABLE", t, False))
            if len(seen) <= n(OWNER_TRUNCATES):
                pv.append((r, "TRUNCATE", "TABLE", t, False))
    # ---- functional roles ----
    func = {s: [f"{F}{TEAMS[i % len(TEAMS)]}" + (f"_{i // len(TEAMS) + 1:02}" if i >= len(TEAMS) else "") + f"_{s}"
                for i in range(n(c))] for s, c in FUNCS.items()}
    common, deploy, apps_role = F + "COMMON_USAGE", F + "DEPLOY", F + "APPS_USAGE"
    pick = lambda xs, lo, hi: rng.sample(xs, min(len(xs), rng.randint(lo, hi)))  # noqa: E731
    for r in func["READER"] + func["VIEWER"]:
        links += [(x, r) for x in pick(reads, 8, 35)]
    rv, sh = func["READER"] + func["VIEWER"], set(shared)
    links += [(x, rv[i % len(rv)]) for i, x in enumerate(reads) if x not in sh and rng.random() < .5]  # half: a consumer more
    for i, r in enumerate(func["READER"] + func["VIEWER"]):  # rule 17: read-only by name, with a few write roles
        if i < n(8):
            links += [(x, r) for x in pick(writes, 1, 5)]
    plain = [w for w in writes if w not in {caps[k].get("WRITE") for k in sset}] or writes
    for i, r in enumerate(func["ENGINEER"]):
        ws = pick(plain, 5, 15)  # sensitive schemas are written by the build (rule 10 on a few)
        links += [(x, r) for x in ws + pick(execs, 1, 5)]
        if i < n(5):  # rule 3: READ held directly and inside a WRITE role
            links.append((ws[0].rsplit("_", 1)[0] + "_READ", r))
    links.append((owners[-1], func["ENGINEER"][0]))  # rule 4: an OWNER role on a consumer
    for r in func["STEWARD"]:
        links += [(x, r) for x in pick(sens_reads, 3, 15) + pick(reads, 1, 10)]
    for r in func["USAGE"]:
        links += [(x, r) for x in pick(execs, 3, 15)]
    for r in func["G"]:
        links += [(x, r) for x in pick(reads, 2, 6) + pick(execs, 0, 3)]
    for r in func["CO"]:
        links += [(x, r) for x in pick(func["G"] + func["READER"], 2, 5) + pick(reads, 0, 4)]
    base = F + "BASE_READER"
    links += [(common, staff), (base, common)] + [(x, base) for x in pick(sens_reads, 2, 2) + pick(reads, 5, 12)]
    chain = [f"{F}ORG_L{i}" for i in range(1, 4 + n(4))]  # rule 14: users hold the top n(4) levels
    links += [(c, p) for p, c in zip(chain, chain[1:])] + [(writes[0], chain[-1])]
    for g in groups:
        links += [(x, g) for x in pick(func["READER"] + func["VIEWER"] + func["STEWARD"] + func["G"] + func["CO"]
                                       + func["ENGINEER"] + func["USAGE"], 1, 3)]
    links.append((reads[1 % len(reads)], groups[0]))  # rule 1: a technical role on a group role
    db_roles = []
    for i in range(n(5)):
        d = rng.choice([x[0] for x in schemas if x[0] not in managed_dbs] or dbs)
        r = f"{d}.{['ANALYTICS', 'INGEST', 'CURATED', 'EXPORT', 'CONSUMER', 'PUBLISHER'][i % 6]}{i // 6 or ''}"
        db_roles.append(r)
        pv.append((r, "USAGE", "DATABASE", d, False))
        objs = [(o, k) for x in schemas if x[0] == d for o, k in x[2] if k in READABLE]
        pv += [(r, "SELECT", k, o, False) for o, k in objs[:30]]
        dbr += [(r, x) for x in pick(sum(func.values(), []) + groups, 1, 12)]
    for i in range(n(5), n(DB_ROLES)):  # most: held by SYSADMIN only or nested, their own grants not read
        r = f"{rng.choice(dbs)}.DBR_{WORDS[i % len(WORDS)]}_{i:03}"
        dbr.append((r, "SYSADMIN" if i % 4 or not db_roles else rng.choice(db_roles)))
        db_roles.append(r)
    # rules 20, 22, 29, 30: a pipeline schema with a task, a stream and a view on a sensitive table, and a Streamlit app
    pipe = next((x for x in managed if "EXECUTE" in caps[(x[0], x[1])] and (x[0], x[1]) not in sset), managed[0])
    pc, pname = caps[(pipe[0], pipe[1])], f"{pipe[0]}.{pipe[1]}"
    src = next((o for o in sens if not o.startswith(pname + ".")), sens[0])
    task, stream, view = f"{pname}.TSK_9001", f"{pname}.STR_9001", f"{pname}.VW_9001"
    pv += [(pc["OWNER"], "OWNERSHIP", "TASK", task, False), (pc.get("EXECUTE", pc["READ"]), "OPERATE", "TASK", task, False),
           (pc["OWNER"], "OWNERSHIP", "STREAM", stream, False), (pc["READ"], "SELECT", "STREAM", stream, False),
           (pc["OWNER"], "OWNERSHIP", "VIEW", view, False), (pc["READ"], "SELECT", "VIEW", view, False)]
    every_of = lambda kind: [o for x in schemas for o, k in x[2] if k == kind]  # noqa: E731
    all_tables, all_views, all_stages = every_of("TABLE"), every_of("VIEW"), every_of("STAGE")
    # streams on tables and on views (one view carries two); the first is rule 22's
    vs = rng.sample(all_views, STREAMS["View"] - 1)
    on = [(src, "Table")] + [(t, "Table") for t in rng.sample(all_tables, STREAMS["Table"] - 1)] + [(v, "View") for v in vs + vs[:1]]
    streams = [dict(STREAM_NAME=f"{pname}.STR_{9001 + i}", SOURCE_NAME=s, SOURCE_TYPE=t) for i, (s, t) in enumerate(on)]
    pv += [(pc[c], p, "STREAM", x["STREAM_NAME"], False) for x in streams[1:] for c, p in (("OWNER", "OWNERSHIP"), ("READ", "SELECT"))]
    raw = [o for d, sc, objs in schemas if layer(sc) == 0 for o, k in objs if k == "TABLE"] or all_tables
    pipes = [(f"{pname}.PIPE_{9001 + i}", rng.choice(all_stages), rng.choice(raw)) for i in range(n(PIPES))]
    pv += [(pc["OWNER"], "OWNERSHIP", "PIPE", p, False) for p, _, _ in pipes]
    tasks = [o for x in managed for o, k in x[2] if k == "TASK"]
    tasks = [task] + rng.sample(tasks, min(len(tasks), TASKS_RUN - 1))
    appsch = next((x for x in sens_schemas if caps[(x[0], x[1])]["READ"] not in
                   {c for c, p in links if p == base}), sens_schemas[-1])
    ac = caps[(appsch[0], appsch[1])]
    apps = [f"{appsch[0]}.{appsch[1]}.ST_9001"] + [f"{x[0]}.{x[1]}.ST_{9001 + i}" for i, x in enumerate(managed[1:n(APPS)], 1)]
    app_owner = {}
    for i, app in enumerate(apps):
        o = app_owner[app] = ac["OWNER"] if i == 0 else caps[tuple(app.split(".")[:2])]["OWNER"]
        pv += [(o, "OWNERSHIP", "STREAMLIT", app, False), (apps_role if i == 0 else o, "USAGE", "STREAMLIT", app, False)]
    for i, x in enumerate(managed[-n(GONE_APPS):]):  # dropped since: in the activity only
        app_owner[f"{x[0]}.{x[1]}.ST_{9101 + i}"] = caps[(x[0], x[1])]["OWNER"]
    links.append((pc["READ"], apps_role))
    # ---- account level: warehouses, integrations, account privileges, PUBLIC ----
    whs = [f"WH_{TEAMS[i % len(TEAMS)]}_{['XS', 'S', 'M', 'L', 'XL'][i // len(TEAMS) % 5]}" + (f"_{i // 120 + 1}" if i >= 120 else "")
           for i in range(whs_n)]
    consumers = sum(func.values(), []) + [common]
    for i, w in enumerate(whs):
        pv.append(("SYSADMIN", "OWNERSHIP", "WAREHOUSE", w, False))
        pv += [(r, "USAGE", "WAREHOUSE", w, False) for r in pick(consumers, 2, 2)]
    pv += [(rng.choice(execs), "MONITOR", "WAREHOUSE", rng.choice(whs), False) for _ in range(7)]
    pv += [(deploy, "OPERATE", "WAREHOUSE", w, False) for w in whs[:4]]
    pv += [(func["ENGINEER"][i % len(func["ENGINEER"])], "OPERATE", "WAREHOUSE", whs[-1 - i % len(whs)], False) for i in range(2)]  # rule 21
    for i in range(n(INTEGRATIONS)):
        x = f"INT_{['S3', 'AZURE', 'API', 'NOTIFY', 'GIT', 'OAUTH', 'SAML'][i % 7]}_{i:02}"
        pv += [("ACCOUNTADMIN", "OWNERSHIP", "INTEGRATION", x, False), (rng.choice(execs), "USAGE", "INTEGRATION", x, False)]
    acc = []
    others = ["SECURITYADMIN", "SYSADMIN", "USERADMIN", "ORGADMIN"]
    for p, c in ACCOUNT.items():
        hs = ["ACCOUNTADMIN"] + (["PUBLIC"] if p in PUBLIC_PRIVS else [])
        if p == "EXECUTE TASK":  # rule 19: reaches persons
            hs += func["ENGINEER"][:2]
        if p in ("CREATE DATABASE", "CREATE WAREHOUSE", "MONITOR USAGE"):
            hs.append(legacy[len(acc) % len(legacy)])
        hs += others[:max(0, c - len(hs))]
        acc += [(r, p) for r in hs[:max(c, len(hs))]]
    adm = max(0, ADMIN_ACCOUNT - sum(r in a.ADMIN for r, _ in acc))  # the rest on names held once or twice
    cus = max(0, CUSTOM_ACCOUNT - sum(r not in a.ADMIN and r != "PUBLIC" for r, _ in acc))
    acc += [(others[i // len(EXTRA) % len(others)], EXTRA[i % len(EXTRA)]) for i in range(adm)]
    acc += [((legacy + groups)[i % (len(legacy) + len(groups))], EXTRA[-1 - i % len(EXTRA)]) for i in range(cus)]
    pv += [(r, p, "ACCOUNT", "ACCOUNT", False) for r, p in acc]
    pv += [("PUBLIC", "USAGE", "WAREHOUSE", w, False) for w in whs[:2]] + \
          [("PUBLIC", "USAGE", "DATABASE", d, False) for d in (mid or dbs)[:2]]  # rule 9
    roles = sorted({r for x in links for r in x} | {r for r, *_ in pv} | set(db_roles) | set(chain) | {common, apps_role})
    links += [(r, "SYSADMIN") for r in roles if r.startswith((F, T))]  # every custom role -> SYSADMIN
    links += [("SYSADMIN", "ACCOUNTADMIN"), ("SECURITYADMIN", "ACCOUNTADMIN"), ("USERADMIN", "SECURITYADMIN")]
    pv += [("USERADMIN" if i % 3 else "SECURITYADMIN", "OWNERSHIP", "ROLE", r, False) for i, r in enumerate(roles)]
    # ---- users ----
    svc = [f"SVC_{['ETL', 'DBT', 'BI', 'LOAD', 'SYNC', 'API', 'ML', 'EXPORT'][i % 8]}_{i // 8 + 1:02}" for i in range(n(SERVICE))]
    first = [f"N{k:04}" for k, c in enumerate(spread(rng, NAME_SHARE, n(sum(NAME_SHARE.values())))) for _ in range(c)]
    rng.shuffle(first)  # persons log in with mail-like names (first.last@domain): dots in user names
    persons = [f"{first[i % len(first)]}.{['ANALYST', 'ENGINEER', 'PERSON', 'CONSULTANT'][i % 4]}_{i // 4 + 1:04}@EXAMPLE.TEST"
               for i in range(max(1, users_n - len(svc) - n(SNOWFLAKE_SERVICE)))]
    rng.shuffle(persons)
    k = {s: min(n(c), len(persons)) for s, c in STATUS.items()}
    disabled, never = persons[:k["disabled"]], persons[k["disabled"]:k["disabled"] + k["never"]]
    dormant = persons[len(disabled) + len(never):][:k["dormant"]]
    active = persons[len(disabled) + len(never) + len(dormant):]
    days = {}
    for u, x in zip(active, spread(rng, LOGIN_ACTIVE, len(active))):
        days[u] = x
    for u, x in zip(dormant, spread(rng, LOGIN_OLD, len(dormant))):
        days[u] = x
    for u in disabled[:n(DISABLED_LOGIN)]:
        days[u] = draw(rng, LOGIN_OLD | LOGIN_ACTIVE)
    for u in svc:
        days[u] = 0
    held = {}  # user -> [roles], in grant order
    facing = [staff] + groups + rng.sample(consumers[:-1], min(len(consumers) - 1, max(0, n(50) - 1 - len(groups))))  # + admin, chain, build and app roles: 61
    size = dict(zip(facing[1:], spread(rng, USERS_PER_ROLE, len(facing) - 1)))
    holders = [u for u in active + dormant + never if u not in set(active[:n(40)])]  # n(40) active ones build (DEPLOY)
    holders = holders[:max(1, n(WITH_ROLES) - n(DISABLED_ROLES) - n(40) - len(svc))]
    counts = spread(rng, ROLES_PER_USER, len(holders))
    size[staff] = max(1, sum(counts) - sum(size.values()))
    names = list(size)
    slots = [r for r in names for _ in range(size[r])]  # each role dealt to its size in users
    rng.shuffle(slots)
    for u, c in zip(holders, counts):
        got = []
        while len(got) < min(c, len(names)) and slots:
            r = slots.pop()
            if r not in got:
                got.append(r)
        held[u] = got or [staff]
    for u in disabled[:n(DISABLED_ROLES)]:
        held[u] = [staff]
    for u in svc + active[:n(40)]:
        held.setdefault(u, []).insert(0, deploy)
    admins = [u for u in active if u not in held or held[u][0] != deploy]
    adm_users = []
    for r, c in ADMINS.items():
        for u in rng.sample(admins[:60], min(n(c), len(admins[:60]))):
            held.setdefault(u, []).append(r)
            adm_users.append((u, r))
    for i, c in enumerate(chain[:n(4)]):
        for u in rng.sample(active[n(40):], min(2, len(active[n(40):]))):
            held.setdefault(u, []).append(c)
    busy = {u for u, rs in held.items() if set(rs) & ({*a.ADMIN, *chain})}
    viewers = [u for u in reversed(active[n(40):]) if u not in busy][:n(3) + 1] or persons[-1:]
    for u in viewers:  # they open the app and hold nothing else (rule 29)
        held[u] = [apps_role]
    held.setdefault(active[n(40)], []).append(reads[0])  # rule 1: a technical role on a user
    default = {u: rs[0] for u, rs in held.items()}
    for u, r in adm_users[:n(7)]:  # rule 12
        default[u] = r
    user_rows, off = [], set(disabled)
    made = [f"SNOWFLAKE_SVC_{i:03}" for i in range(n(SNOWFLAKE_SERVICE))]  # no login, no role
    typ = dict.fromkeys(svc, "SERVICE") | dict.fromkeys(made, "SNOWFLAKE_SERVICE")
    typ |= dict.fromkeys(active[:n(TYPED)] + dormant + never[:max(0, n(TYPED) - len(active) - len(dormant))], "PERSON")
    for i, u in enumerate(persons + svc + made):
        last = None if u not in days else stamp(END - timedelta(days=days[u], hours=rng.randint(0, 12)))
        user_rows.append(dict(USER_NAME=u, TYPE=typ.get(u), DISABLED=u in off,
                              DEFAULT_ROLE=default.get(u) or (staff if rng.random() < .93 else None),
                              DEFAULT_SECONDARY_ROLES='[]' if i % 1514 == 7 else '["ALL"]' if i == 11 else '[ALL]',
                              DEFAULT_WAREHOUSE=rng.choice(whs), DEFAULT_NAMESPACE=None, LAST_SUCCESS_LOGIN=last))
    pv += [("USERADMIN", "OWNERSHIP", "USER", u, False) for u in persons + svc]
    user_role = [dict(USER_NAME=u, ROLE_NAME=r, GRANTED_BY="SECURITYADMIN") for u, rs in held.items() for r in rs]
    # ---- tags and policies ----
    tags, policies, cols = [], [], []
    sem, pcat = "SNOWFLAKE.CORE.SEMANTIC_CATEGORY", "SNOWFLAKE.CORE.PRIVACY_CATEGORY"
    for i in range(n(SENS_COLUMNS)):  # sensitive columns: classified, never masked (rule 6)
        o = sens[i % len(sens)]
        c, s, p = PII[i // len(sens) % len(PII)]
        c += f"_{i // (len(sens) * len(PII)) + 1}" if i >= len(sens) * len(PII) else ""
        tags += [dict(OBJECT_NAME=o, DOMAIN="COLUMN", COLUMN_NAME=c, TAG_NAME=sem, TAG_VALUE=s, APPLY_METHOD="CLASSIFIED"),
                 dict(OBJECT_NAME=o, DOMAIN="COLUMN", COLUMN_NAME=c, TAG_NAME=pcat, TAG_VALUE=p, APPLY_METHOD="CLASSIFIED")]
    data = [o for x in schemas for o, k in x[2] if k in ("TABLE", "VIEW", "EXTERNAL TABLE")]
    marked = rng.sample(data, min(n(TAGGED), len(data)))  # a few hundred objects carry every tag
    for t, c in TAG_SHAPES.items():
        for i in range(n(c)):
            o = rng.choice(marked)
            col = f"{WORDS[rng.randrange(len(WORDS))]}_{WORDS[rng.randrange(len(WORDS))]}_{rng.randint(1, 3)}"
            tags.append(dict(OBJECT_NAME=o, DOMAIN="COLUMN", COLUMN_NAME=col, TAG_NAME=t,
                             TAG_VALUE=f"{t.split('.')[-1][:4]}_{rng.randint(1, 40):02}", APPLY_METHOD="MANUAL"))
            cols.append((o, col, t))
    for x in rng.sample(schemas, min(n(SCHEMA_TAGS), len(schemas))):
        tags.append(dict(OBJECT_NAME=f"{x[0]}.{x[1]}", DOMAIN="SCHEMA", COLUMN_NAME=None, TAG_NAME="GOV_TAG_DB.TAGS.OWNER",
                         TAG_VALUE="data owner", APPLY_METHOD="MANUAL"))
    stewards = func["STEWARD"]
    for i, (o, col, t) in enumerate(cols[:n(MASKED)]):  # set through the column's tag
        st = stewards[i % len(stewards)]
        policies.append(dict(POLICY_NAME=f"GOV_DB.POLICIES.MP_{i % n(MASKS):03}", POLICY_KIND="MASKING_POLICY", OBJECT_NAME=o,
                             COLUMN_NAME=col, ARG_COLUMNS=None, TAG_NAME=t,
                             POLICY_BODY=f"CASE WHEN IS_ROLE_IN_SESSION('{st}') THEN VAL ELSE '***MASKED***' END"))
    for i, o in enumerate(rng.sample(data, min(n(ROW_POLICIES), len(data)))):
        st = stewards[i % len(stewards)]
        policies.append(dict(POLICY_NAME=f"GOV_DB.POLICIES.RAP_{i % n(ROW_NAMES):04}", POLICY_KIND="ROW_ACCESS_POLICY",
                             OBJECT_NAME=o, COLUMN_NAME=None, ARG_COLUMNS="REGION", TAG_NAME=None,
                             POLICY_BODY=f"IS_ROLE_IN_SESSION('{st}') OR CURRENT_ROLE() = '{deploy}'"))
    # ---- columns, dependencies, files, lineage ----
    extra = {}
    for x in tags:
        if x["COLUMN_NAME"]:
            extra.setdefault(x["OBJECT_NAME"], []).append(x["COLUMN_NAME"])
    column, cols_of = columns(rng, n, [o for x in schemas for o, k in x[2] if k in READABLE], extra)
    deps, below = dependencies(rng, n, schemas)
    deps += [dict(OBJECT_NAME=view, OBJECT_TYPE="VIEW", REFERENCED_NAME=src, REFERENCED_TYPE="TABLE", DEPENDENCY_TYPE="BY_NAME")]
    deps += [dict(OBJECT_NAME=x["STREAM_NAME"], OBJECT_TYPE="STREAM", REFERENCED_NAME=x["SOURCE_NAME"],
                  REFERENCED_TYPE=x["SOURCE_TYPE"].upper(), DEPENDENCY_TYPE="BY_ID") for x in streams[:OTHER_DEPS["STREAM"]]]
    deps += [dict(OBJECT_NAME=p, OBJECT_TYPE="PIPE", REFERENCED_NAME=s, REFERENCED_TYPE="STAGE", DEPENDENCY_TYPE="PIPE_SOURCE")
             for p, s, _ in pipes] + [dict(OBJECT_NAME=t, OBJECT_TYPE="TABLE", REFERENCED_NAME=p, REFERENCED_TYPE="PIPE",
                                           DEPENDENCY_TYPE="PIPE_TARGET") for p, _, t in pipes]
    below[view] = [src]
    file_rows, flows = files(rng, n, all_stages, all_tables, raw, pipes)
    pairs = hops(rng, n, schemas, flows)
    # ---- usage, object use, activity ----
    act, use, last = activity(rng, n, held, svc, active, dormant, [u for u in persons if u in days], deploy, links, caps,
                              schemas, adm_users, viewers, apps, app_owner, sens, dbs, whs, below, pairs, flows, tasks, all_stages)
    lin = lineage(rng, n, pairs, last, below, cols_of)
    usage, inner = [], {}
    for c, up in links:
        inner.setdefault(up, []).append(c)
    for u in [u for u in svc + active if held.get(u)][:n(USAGE_USERS)]:
        at = stamp(END - timedelta(days=days[u], hours=rng.randint(0, 9)))
        rs = list(dict.fromkeys(held[u] + [c for r in held[u] for c in inner.get(r, [])[:2]]))  # USE ROLE on an inherited one too
        usage += [dict(USER_NAME=u, KIND="ROLE", NAME=r, QUERIES=int(10 ** rng.uniform(1, 4.2)), LAST_USED=at)
                  for r in rs[:rng.choice([1, 1, 2, 3])]]
        usage += [dict(USER_NAME=u, KIND="WAREHOUSE", NAME=w, QUERIES=int(10 ** rng.uniform(1, 4.2)), LAST_USED=at)
                  for w in rng.sample(whs, min(len(whs), rng.choice([1, 1, 2])))]
    unowned = []  # objects whose owner role is gone: no role owns them
    for k, c in UNOWNED.items():
        for i in range(n(c)):
            d, sc, _ = schemas[rng.randrange(len(schemas))]
            o = (f"{d}_OLD_{i:03}" if k == "DATABASE" else f"{d}.OLD_{i:03}" if k == "SCHEMA" else f"INT_OLD_{i:02}"
                 if k == "INTEGRATION" else f"{d}.{sc}.{PREFIX.get(k, k[:3])}_OLD_{i:04}")
            unowned.append(dict(GRANTEE_ROLE=None, PRIVILEGE="OWNERSHIP", GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=False,
                                GRANT_OPTION=False, GRANTED_BY=None))
    app_rows = [dict(APP_NAME=x, QUERY_WAREHOUSE=whs[i % min(10, len(whs))],
                     COMPUTE_POOL=None if i % 3 else ("SYSTEM_COMPUTE_POOL_CPU", "CP_APPS_01")[i % 2],
                     RUNTIME_NAME=None if i % 2 else RUNTIMES[i % len(RUNTIMES)], MAIN_FILE=MAIN_FILES[i % len(MAIN_FILES)],
                     SOURCE_LOCATION=None if i == 1 else f"snow://streamlit/{x}/versions/live/" if i % 2 else
                     f"@{x.rsplit('.', 1)[0]}.STG_APPS/{x.rsplit('.', 1)[1].lower()}") for i, x in enumerate(apps)]
    grants = [dict(GRANTEE_ROLE=p, PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=c, IS_FUTURE=False,
                   GRANTED_BY="SECURITYADMIN") for c, p in dict.fromkeys(links)]
    grants += [dict(GRANTEE_ROLE=p, PRIVILEGE="USAGE", GRANTED_ON="DATABASE_ROLE", OBJECT_NAME=c, IS_FUTURE=False,
                    GRANTED_BY="SECURITYADMIN") for c, p in dict.fromkeys(dbr)]
    grants += [dict(GRANTEE_ROLE=r, PRIVILEGE=p, GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=fu,
                    GRANTED_BY="SECURITYADMIN") for r, p, k, o, fu in dict.fromkeys(pv)]
    run = dict(RUN_ID="twin", FINISHED_AT=stamp(END), SOURCES={}, NOTES={})
    return dict(run=run, GRANT=grants, USER_ROLE=user_role, USER=user_rows, USAGE=usage, TAG=tags, POLICY=policies,
                STREAM=streams, OBJECT_USE=use, ACTIVITY=act, DEPENDENCY=deps, APP=app_rows, LINEAGE=lin, COLUMN=column,
                FILES=file_rows, UNOWNED=unowned)


def fill(rows, total):
    """Rows per user from a histogram, the open top bucket topped up (or cut) to total."""
    top = [i for i, x in enumerate(rows) if x >= 1000] or [0]
    f = max(0, total - sum(rows) + sum(rows[i] for i in top)) / max(1, sum(rows[i] for i in top))
    for i in top:
        rows[i] = max(1, round(rows[i] * f))
    return rows


def written(rng, qt):
    """ROWS_INSERTED / UPDATED / DELETED of a write: a TRUNCATE or DELETE removes rows, an UPDATE changes them, the
    rest add (a MERGE now and then changes one)."""
    return dict(ROWS_INSERTED=0 if qt in ("TRUNCATE_TABLE", "UPDATE", "DELETE") else int(10 ** rng.uniform(0, 7.3)),
                ROWS_UPDATED=int(10 ** rng.uniform(0, 5)) if qt == "UPDATE" else rng.choice((0, 0, 1)) if qt == "MERGE" else 0,
                ROWS_DELETED=int(10 ** rng.uniform(3, 7.5)) if qt in ("TRUNCATE_TABLE", "DELETE") else 0)


def activity(rng, n, held, svc, active, dormant, logged, deploy, links, caps, schemas, adm_users, viewers, apps, app_owner,
             sens, dbs, whs, below, pairs, flows, tasks, stages):
    """(ACTIVITY rows, OBJECT_USE rows, {(source, target): last copy seen}): builders (service users, DEPLOY holders)
    load and change their schemas, mostly through a procedure (RUN_BY), a few tables through a task; the others read
    what their roles reach, now and then off hours. A read of a view also reads the tables under it (BASE, SOURCE the
    view; none when a procedure named it); the hops copy and join (MOVE, JOIN; COPY from a stage, on its load days);
    LIST, GET, PUT and REMOVE on stages (FILE). Plus person changes (rule 24), spikes (28), admin roles (26), a service
    user in Snowsight (25), the apps' viewers (29) and reads without a QUERY_HISTORY row."""
    objs = {(d, sc): [o for o, k in x if k in READABLE] for d, sc, x in schemas}  # ACCESS_HISTORY names tables and views
    every = [o for v in objs.values() for o in v]
    built = [o for k in caps for o in objs[k]]
    kind_of = {o: k for _, _, x in schemas for o, k in x}
    built_k = {}
    for o in built:
        built_k.setdefault(kind_of[o] if kind_of[o] in ("VIEW", "EXTERNAL TABLE") else "TABLE", []).append(o)
    procs = [o for d, sc, x in schemas if (d, sc) in caps for o, k in x if k == "PROCEDURE"] or [deploy]
    procs, proc_of = rng.sample(procs, min(len(procs), n(PROCS))), {}
    kids = {}
    for c, p in links:
        kids.setdefault(p, []).append(c)
    where = {r: k for k, c in caps.items() for r in c.values()}

    def pool(u):
        seen, todo = {}, list(held.get(u, []))  # a dict: the same order every run
        for _ in range(3):  # three hops down is enough for a pool of objects
            todo = [c for r in todo if r not in seen and not seen.setdefault(r, 0) for c in kids.get(r, [])]
        got = [o for r in seen if r in where for o in objs[where[r]]]
        return got or every

    def proc(o):  # the procedure that loads a schema
        k = o.rsplit(".", 1)[0]
        if k not in proc_of:
            proc_of[k] = procs[rng.randrange(len(procs))]
        return proc_of[k]
    builders = [u for u in svc + active if deploy in held.get(u, [])]
    bset = set(builders)

    def cycle(xs):  # every object once before any twice: builders touch most of the account
        xs = xs[:]
        rng.shuffle(xs)
        while True:
            yield from xs

    ev, bt, ev2, bt2 = cycle(every), cycle(built), cycle(every), cycle(built)
    cyc = {k: cycle(v) for k, v in built_k.items()}
    ops = {f"{d}.{sc}": c["OWNER"] for (d, sc), c in rng.sample(sorted(caps.items()), min(len(caps), n(50)))}
    readers = [u for u in active if u not in bset]
    users = (builders + readers + dormant)[:n(ACT_USERS)]
    rows = fill(sorted(spread(rng, ROWS_PER_USER, len(users)), reverse=True),
                sum(n(ACTIONS[k]) for k in ("READ", "DDL", "WRITE")) - n(INFO_ROWS) - n(APP_ROWS) - n(UNKNOWN_ROWS) - n(TASK_ROWS))
    qmix = {k: (list(v), list(v.values())) for k, v in QTYPES.items()}
    clients, cw = list(CLIENTS), list(CLIENTS.values())
    pclients, pw = list(PERSON_CLIENTS), list(PERSON_CLIENTS.values())
    wh_used, wh_of, main = whs[:n(ACT_WAREHOUSES)], {}, {}
    e, out, long, change, sid = END.date(), [], [], [], 287_325_000_000_000

    def add(u, r, cl, o, act, qt, day_list, base, app_name=None, src=None, hour=None, run=None):
        if run is None:
            run = ("procedure", proc(o), None) if u in bset and rng.random() < PROC_SHARE else ("direct", None, None)
        if u not in wh_of:
            wh_of[u] = rng.sample(wh_used, min(len(wh_used), rng.choice([1, 1, 2])))
        op = OPS.get(qt) if act == "DDL" or qt in ("DESCRIBE", "SHOW") else None
        op = "REPLACE" if op == "CREATE" and rng.random() < .24 else "REVOKE" if op == "GRANT" and rng.random() < .13 else op
        lo, hi = next((b for b in QUERIES_PER_ROW if b[0] <= base <= b[1]), (base, base))
        got = []
        for i in day_list:
            d = (e - timedelta(days=i)).isoformat()
            h = hour if hour is not None else rng.randint(0, 23) if u in svc else \
                rng.choice((5, 6, 20, 21, 22, 23)) if rng.random() < OFF_HOURS else rng.randint(7, 19)
            q = min(hi, max(lo, round(base * rng.uniform(.7, 1.3))))  # same bucket every day
            x = dict(DAY=d, USER_NAME=u, ROLE_NAME=r, CLIENT=cl, OBJECT_NAME=o, ACTION=act, QUERY_TYPE=qt, QUERIES=q,
                     LAST_USED=f"{d} {h:02}:{rng.randrange(60):02}", HOURS={str(h): q}, APP=app_name, SOURCE=src,
                     WAREHOUSE_NAME=None if act == "FILE" else rng.choice(wh_of[u]), ROWS_INSERTED=None,
                     ROWS_UPDATED=None, ROWS_DELETED=None, SECONDS=round(q * 10 ** rng.uniform(-1.5, 2), 3),
                     OPERATION=op, RUN_BY=run[1], RUN_KIND=run[0], RUN_TASK=run[2],
                     LAST_SESSION_ID=sid + 7 * rng.randrange(n(SESSIONS)))
            if act == "WRITE":
                x.update(written(rng, qt))
            got.append(x)
        out.extend(got)
        return got

    for u, want in zip(users, rows):
        build = u in bset
        p = None if build else pool(u)
        p = p and (ev if p is every else cycle(p))  # no copy of every object per user
        rs = [r for r in held.get(u, []) if r not in a.ADMIN] or [deploy if build else a.FUNC + "COMMON_USAGE"]
        main[u] = rng.choices(pclients, pw)[0]
        while want > 0:
            d = min(want, rng.choice(PAIR_DAYS))
            want -= d
            act = rng.choices(list(BUILD_MIX), list(BUILD_MIX.values()))[0] if build else "READ"
            qt = rng.choices(*qmix[act])[0] if build else "DESCRIBE" if rng.random() < .1 else "SELECT"
            cl = rng.choices(clients, cw)[0] if build else main[u] if rng.random() < .8 else rng.choices(pclients, pw)[0]
            recent = d == 1 and rng.random() < .02  # new tables: a first use in the last week (rule 27)
            if not build:
                o = next(p)
            elif act == "READ":
                o = next(ev)
            else:  # builders change only what DEPLOY owns, a view by CREATE_VIEW, an external table by its refresh
                o = next(cyc.get("VIEW" if qt == "CREATE_VIEW" else "EXTERNAL TABLE" if "EXTERNAL" in qt else "TABLE") or bt)
            r = ops.get(o.rsplit(".", 1)[0], rs[0]) if build else rng.choice(rs)  # some build as the schema owner
            got = add(u, r, cl, o, act, qt, [rng.randrange(7)] if recent else rng.sample(range(61), d), draw(rng, QUERIES_PER_ROW))
            if d >= 5:
                long.append(got)
            elif not build and qt == "SELECT":
                change.append(got)
    for got in rng.sample(change, min(n(PERSON_CHANGES), len(change))):  # rule 24: a person changes a table
        for x in got:
            x.update(ACTION="WRITE", QUERY_TYPE="INSERT", **written(rng, "INSERT"))
    for got in rng.sample(long, min(n(SPIKES), len(long))):  # rule 28: one day far above the usual
        x = got[0]
        x["QUERIES"] = max(60, 6 * max(y["QUERIES"] for y in got))
        x["HOURS"] = {next(iter(x["HOURS"])): x["QUERIES"]}
    for u, r in adm_users:  # rule 26: admin role used on data
        add(u, r, "JDBC", rng.choice(every), "READ", "SELECT", rng.sample(range(61), 2), 3)
    add(svc[0], deploy, "Snowflake UI", rng.choice(built), "READ", "SELECT", [1, 2], 4, run=("direct", None, None))  # rule 25
    views = ["TABLES", "COLUMNS", "VIEWS", "SCHEMATA", "TABLE_PRIVILEGES"]
    tools = [u for u, x in zip(users, rows) if x >= 1000 and u not in svc] or users  # metadata reads come from tools
    for i in range(n(INFO_ROWS)):
        u = rng.choice(tools)
        add(u, (held.get(u) or [a.FUNC + "COMMON_USAGE"])[0], "JDBC", f"{rng.choice(dbs)}.INFORMATION_SCHEMA.{rng.choice(views)}",
            "READ", "SELECT", [rng.randrange(61)], 1)
    tab, per = built_k.get("TABLE") or built, max(1, n(TASK_ROWS) // len(tasks))
    for t in tasks:  # a task merges into a few tables every day
        k = per
        for o in rng.sample(tab, min(3, len(tab))):
            k -= len(add(svc[0], deploy, "Go", o, "WRITE", "MERGE", list(range(min(61, k))), 2, hour=rng.randint(0, 5),
                         run=("task", t, t)))
    names, seen, watch = list(app_owner), [o for o in sens if o.startswith(apps[0].rsplit(".", 1)[0] + ".")] or sens, {}
    for i in range(n(APP_ROWS)):  # an app's queries run as its owner role; the first one's viewers are rule 29's
        app = names[0] if i % 3 == 0 else (names[1:] or names)[i // 3 % max(1, len(names) - 1)]
        vs = viewers if app == names[0] else watch.get(app) or watch.setdefault(app, rng.sample(readers or users, min(len(readers or users), rng.randint(1, 8))))
        o = seen[i % len(seen)] if app == names[0] else rng.choice(objs.get(tuple(app.split(".")[:2])) or every)
        add(vs[i % len(vs)], app_owner[app], "PythonSnowpark", o, "READ", "SELECT", [i % 61], 2, app, run=("direct", None, None))
    plain = [x for x in out if x["ACTION"] == "READ" and x["USER_NAME"] not in bset and not x["APP"]]
    for x in rng.sample(plain, min(len(plain), n(UNKNOWN_ROWS))):  # in ACCESS_HISTORY, not in QUERY_HISTORY
        out.append(x | dict(ROLE_NAME=a.UNKNOWN_ROLE, CLIENT=None, QUERY_TYPE=None, WAREHOUSE_NAME=None, SECONDS=None,
                            LAST_SESSION_ID=None, OPERATION=None, RUN_KIND="direct", RUN_BY=None, HOURS=dict(x["HOURS"])))
    k, order = n(ACTIONS["BASE"]), list(range(len(out)))
    rng.shuffle(order)
    for i in order:  # the tables a view read reads
        x = out[i]
        if k > 0 and x["ACTION"] == "READ" and x["OBJECT_NAME"] in below and not x["APP"]:
            named = None if x["RUN_KIND"] == "procedure" and rng.random() < .4 else x["OBJECT_NAME"]
            for b in below[x["OBJECT_NAME"]][:3]:
                out.append(x | dict(OBJECT_NAME=b, ACTION="BASE", SOURCE=named, HOURS=dict(x["HOURS"])))
                k -= 1
    last, want, runner = {}, {h: n(ACTIONS[h]) for h in ("MOVE", "JOIN")}, {}
    loads = {(s, t): ([i for i in span if i < 61], h) for s, t, span, h in flows}
    for s, t, how in pairs:
        if (s, t) in loads:
            ds, h = loads[(s, t)]
        elif rng.random() < HOP_ACTIVE:
            ds, h = sorted(rng.sample(range(61), min(61, draw(rng, HOP_DAYS)))), rng.randint(0, 23)
        else:
            continue
        ds = ds[:max(0, want[how])]
        if ds:
            sc = t.rsplit(".", 1)[0]
            qt = "COPY" if kind_of.get(s) == "STAGE" else rng.choices(*qmix[how])[0]
            run = ("procedure", proc(t), None) if rng.random() < .85 else ("direct", None, None)
            got = add(runner.setdefault(sc, rng.choice(builders)), ops.get(sc, deploy), rng.choices(clients, cw)[0], t, how,
                      qt, ds, 1, src=s, hour=h, run=run)
            want[how] -= len(got)
            last[(s, t)] = max(x["LAST_USED"] for x in got)
    k, fs = n(ACTIONS["FILE"]), list(dict.fromkeys(s for s, *_ in flows)) or stages
    while k > 0:  # stage commands: mostly the build, now and then a person
        u = rng.choice(builders) if rng.random() < .8 else rng.choice(readers or builders)
        r = ([x for x in held.get(u, []) if x not in a.ADMIN] or [deploy])[0]
        k -= len(add(u, r, rng.choices(clients, cw)[0], rng.choice(fs), "FILE", rng.choices(*qmix["FILE"])[0],
                     rng.sample(range(61), min(k, rng.randint(1, 5))), 1, run=("direct", None, None)))
    # object use: per user, object, week and READ / WRITE
    use, w0 = [], a.monday(END)
    users2 = list(dict.fromkeys(users + dormant + logged + list(held)))[:n(USE_USERS)]
    per = fill(sorted(spread(rng, ROWS_PER_USER, len(users2)), reverse=True), n(USE_ROWS))
    for u, want in zip(users2, per):
        build = u in bset
        p = None if build else pool(u)
        p = p and (ev2 if p is every else cycle(p))
        while want > 0:
            k = min(want, rng.choice([1] * 10 + [2, 3, 5, 10, 27]))
            want -= k
            act = "WRITE" if build and rng.random() < USE_WRITE else "BASE" if rng.random() < USE_BASE else "READ"
            o = (next(bt2) if act == "WRITE" else next(ev2)) if build else next(p)
            for i in rng.sample(range(USE_WEEKS), k):
                wk = w0 - timedelta(weeks=i)
                use.append(dict(USER_NAME=u, OBJECT_NAME=o, WEEK=wk.isoformat(), ACTION=act, QUERIES=draw(rng, QUERIES_PER_ROW),
                                LAST_USED=f"{(wk + timedelta(days=min(4, (END.date() - wk).days))).isoformat()} 10:00"))
    return out, use, last


def previous(scale=1.0, seed=7):
    """The twin a week earlier (What changed): some grants not there yet, some role links removed since."""
    d, rng = twin(scale, seed), random.Random(seed + 1)
    g, fs = d["GRANT"], sorted({x["GRANTEE_ROLE"] for x in d["GRANT"] if x["GRANTEE_ROLE"].startswith(a.FUNC)})
    plain = [i for i, x in enumerate(g) if x["PRIVILEGE"] in ("SELECT", "INSERT", "UPDATE", "USAGE") and x["GRANTED_ON"] != "ROLE"]
    new = set(rng.sample(plain, min(len(plain), max(1, len(g) // 500))))  # object grants added this week
    gone = [dict(x, GRANTEE_ROLE=rng.choice(fs)) for x in g[:2000] if x["GRANTED_ON"] == "ROLE"][:max(1, len(g) // 2000)]
    run = dict(d["run"], RUN_ID="twin-previous", FINISHED_AT=stamp(END - timedelta(days=7)))
    return d | dict(GRANT=[x for i, x in enumerate(g) if i not in new] + gone, run=run)


def scale():
    return float(os.environ.get("FAKE_SCALE") or 1)


def data():
    """What FAKE= loads: the twin for FAKE=twin, else access.fake()."""
    return twin(scale()) if os.environ.get("FAKE") == "twin" else a.fake()


def data_previous():
    return previous(scale()) if os.environ.get("FAKE") == "twin" else a.fake_previous()
