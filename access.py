"""Snowflake grants + recursive access lookups and rule checks. No Streamlit import, so it can be tested alone.

Data: fake() (layered RBAC model), snapshot() (the TBL_ACCESS_ tables filled by SP_ACCESS_SNAPSHOT, sql/1_setup.sql)
or mine() (the logged-in user's own access, live). All return the same dict; build() turns it into the lookups below.
"""
import atexit
import bisect
import contextvars
import difflib
import fnmatch
import functools
import gc
import hashlib
import heapq
import itertools
import json
import operator
import os
import pathlib
import re
import statistics
import threading
import time
import weakref
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta

# A loaded account holds millions of objects, and a big page builds a million more (200k grant rows with their paths):
# with the default 10, every such page paid one to three full collections over the whole data set (1-2 s each).
# Young objects are still collected as usual; only the full sweep waits for far more allocations.
gc.set_threshold(700, 10, 1000)

# .env (template .env.example) fills in what the environment lacks: no file, a missing name or an empty value
# leaves the environment variable (or the default) in place, and a variable set in the shell wins.
ENV = pathlib.Path(__file__).with_name(".env")
for line in ENV.read_text(encoding="utf-8-sig").splitlines() if ENV.is_file() else []:
    k, _, v = line.partition("=")
    k, v = k.strip(), v.strip().strip("\"'")
    if k and v and not k.startswith("#"):
        os.environ.setdefault(k, v)


def in_snowflake():
    """Streamlit in Snowflake: the app has an active Snowpark session (its own, with the owner's rights). INSIDE=1/0
    in the settings says so explicitly. Not a missing SNOWFLAKE_ACCOUNT: a local run without .env is not inside."""
    if os.environ.get("FAKE") in ("1", "twin"):
        return False
    if os.environ.get("INSIDE") in ("0", "1"):
        return os.environ["INSIDE"] == "1"
    try:
        from snowflake.snowpark.context import get_active_session
        return get_active_session() is not None
    except Exception:  # no snowpark (a local install) or no session
        return False


INSIDE = in_snowflake()

ADMIN = {"ACCOUNTADMIN", "SECURITYADMIN", "SYSADMIN", "USERADMIN", "ORGADMIN"}
# account privileges Snowflake grants to PUBLIC by default (plus the SNOWFLAKE.* database roles): not rule 9
DEFAULT_PUBLIC = set(os.environ.get("DEFAULT_PUBLIC",
                                    "VIEW LINEAGE,USE AI FUNCTIONS,INGEST LINEAGE,BIND SERVICE ENDPOINT").split(","))
# Snowflake's own roles and objects every account gets through PUBLIC (fnmatch on the name): the SNOWFLAKE.* database
# roles and application role, system compute pools and warehouses. Their grants are hidden by default
# (build(builtin=False)): no counts, one fold box in graphs, never rule 9 or 13. The learning role is not one: people
# use its database and warehouse, so it counts like any role; only its default link from PUBLIC is no rule 9 finding
BUILTIN = os.environ.get("BUILTIN", "SNOWFLAKE.*,SYSTEM_COMPUTE_POOL_*,SYSTEM$*").split(",")
BUILTIN_RE = re.compile("|".join(fnmatch.translate(b) for b in BUILTIN))
BUILTIN_NODE = "Snowflake built-in (via PUBLIC)"
# INFORMATION_SCHEMA views: every query of a tool or driver that reads metadata touches them, so they flood activity,
# Granted vs used and rules 27-28 without being data; left out unless INFO_SCHEMA=1
INFO_SCHEMA = os.environ.get("INFO_SCHEMA", "0") == "1"
MAX_HOPS = int(os.environ.get("MAX_HOPS", "50"))  # safety cap on role hops per walk
# functional and technical role prefixes; another naming: ROLE_PREFIXES=<functional>,<technical>
if os.environ.get("FAKE") == "twin":  # the synthetic twin (twin.py) is named R_F_ / R_T_
    os.environ.setdefault("ROLE_PREFIXES", "R_F_,R_T_")
FUNC, TECH = os.environ.get("ROLE_PREFIXES", "F_,T_").split(",")
# may hold OWNER roles (rule 4): the build identity; fnmatch patterns, e.g. BUILD_ROLES=F_DEPLOY,F_*_STEWARD
BUILD = os.environ.get("BUILD_ROLES", FUNC + "DEPLOY").split(",")
TABLES = ["GRANT", "USER_ROLE", "USER", "USAGE", "TAG", "POLICY", "STREAM"]
HISTORY = ["OBJECT_USE", "ACTIVITY", "LINEAGE"]  # from ACCESS_HISTORY: not read with ACTIVITY=0
OPTIONAL = HISTORY + ["APP", "DEPENDENCY", "COLUMN", "FILES"]  # snapshot tables an older setup may lack: read when there, else empty
# the TBL_ACCESS_ tables of sql/1_setup.sql, same names and columns (test_duckdb checks them against that file)
COLUMNS = {
    "RUN": "RUN_ID VARCHAR, STARTED_AT TIMESTAMPTZ, FINISHED_AT TIMESTAMPTZ, STATUS VARCHAR, SOURCES JSON, "
           "ROW_COUNTS JSON, NOTES JSON",
    "GRANT": "RUN_ID VARCHAR, GRANTEE_ROLE VARCHAR, PRIVILEGE VARCHAR, GRANTED_ON VARCHAR, OBJECT_NAME VARCHAR, "
             "IS_FUTURE BOOLEAN, GRANT_OPTION BOOLEAN, GRANTED_BY VARCHAR",
    "USER_ROLE": "RUN_ID VARCHAR, USER_NAME VARCHAR, ROLE_NAME VARCHAR, GRANTED_BY VARCHAR",
    "USER": "RUN_ID VARCHAR, USER_NAME VARCHAR, TYPE VARCHAR, DISABLED BOOLEAN, DEFAULT_ROLE VARCHAR, "
            "DEFAULT_SECONDARY_ROLES VARCHAR, DEFAULT_WAREHOUSE VARCHAR, DEFAULT_NAMESPACE VARCHAR, "
            "LAST_SUCCESS_LOGIN TIMESTAMPTZ",
    "USAGE": "RUN_ID VARCHAR, USER_NAME VARCHAR, KIND VARCHAR, NAME VARCHAR, QUERIES BIGINT, LAST_USED TIMESTAMPTZ",
    "TAG": "RUN_ID VARCHAR, OBJECT_NAME VARCHAR, DOMAIN VARCHAR, COLUMN_NAME VARCHAR, TAG_NAME VARCHAR, "
           "TAG_VALUE VARCHAR, APPLY_METHOD VARCHAR",
    "POLICY": "RUN_ID VARCHAR, POLICY_NAME VARCHAR, POLICY_KIND VARCHAR, OBJECT_NAME VARCHAR, COLUMN_NAME VARCHAR, "
              "ARG_COLUMNS VARCHAR, TAG_NAME VARCHAR, POLICY_BODY VARCHAR",
    "STREAM": "RUN_ID VARCHAR, STREAM_NAME VARCHAR, SOURCE_NAME VARCHAR, SOURCE_TYPE VARCHAR",
    "OBJECT_USE": "RUN_ID VARCHAR, USER_NAME VARCHAR, OBJECT_NAME VARCHAR, WEEK DATE, ACTION VARCHAR, QUERIES BIGINT, "
                  "LAST_USED TIMESTAMPTZ",
    "ACTIVITY": "RUN_ID VARCHAR, DAY DATE, USER_NAME VARCHAR, ROLE_NAME VARCHAR, CLIENT VARCHAR, OBJECT_NAME VARCHAR, "
                "ACTION VARCHAR, QUERY_TYPE VARCHAR, QUERIES BIGINT, LAST_USED TIMESTAMPTZ, HOURS JSON, "
                "APP VARCHAR, SOURCE VARCHAR, WAREHOUSE_NAME VARCHAR, ROWS_INSERTED BIGINT, ROWS_UPDATED BIGINT, "
                "ROWS_DELETED BIGINT, SECONDS DOUBLE, OPERATION VARCHAR, RUN_BY VARCHAR, RUN_KIND VARCHAR, RUN_TASK VARCHAR, "
                "LAST_SESSION_ID BIGINT",
    "APP": "RUN_ID VARCHAR, APP_NAME VARCHAR, QUERY_WAREHOUSE VARCHAR, COMPUTE_POOL VARCHAR, RUNTIME_NAME VARCHAR, "
           "SOURCE_LOCATION VARCHAR, MAIN_FILE VARCHAR",
    "DEPENDENCY": "RUN_ID VARCHAR, OBJECT_NAME VARCHAR, OBJECT_TYPE VARCHAR, REFERENCED_NAME VARCHAR, "
                  "REFERENCED_TYPE VARCHAR, DEPENDENCY_TYPE VARCHAR",
    "COLUMN": "RUN_ID VARCHAR, OBJECT_NAME VARCHAR, COLUMN_LIST VARCHAR",
    "LINEAGE": "RUN_ID VARCHAR, OBJECT_NAME VARCHAR, COLUMN_NAME VARCHAR, SOURCE_NAME VARCHAR, SOURCE_COLUMN VARCHAR, "
               "HOW VARCHAR, LAST_USED TIMESTAMPTZ",
    "FILES": "RUN_ID VARCHAR, DAY DATE, OBJECT_NAME VARCHAR, KIND VARCHAR, SOURCE VARCHAR, ACTION VARCHAR, TARGET_NAME VARCHAR, "
             "VIA VARCHAR, FILES BIGINT, BYTES BIGINT, ROWS_LOADED BIGINT, LAST_AT TIMESTAMPTZ, HOURS JSON",
}
USE_DAYS = int(os.environ.get("USE_DAYS", "180"))  # object usage read from ACCESS_HISTORY (Granted vs used)
ACTIVITY_DAYS = int(os.environ.get("ACTIVITY_DAYS", "60"))  # Activity tabs and rules 24-28: days of ACCESS_HISTORY
# lineage: column lineage and copy hops (ACCESS_HISTORY only, no QUERY_HISTORY join, so a year stays cheap to keep)
LINEAGE_DAYS = int(os.environ.get("LINEAGE_DAYS", "365"))
# Files (TBL_ACCESS_FILES): files registered, loaded, written and piped per object and day, counts only
FILES_DAYS = int(os.environ.get("FILES_DAYS", "365"))
FILES_MAX = int(os.environ.get("FILES_MAX", "300"))  # external tables and directory stages read
FILES_BATCH = 50  # per-object Files reads per statement (UNION ALL, one database)
# a deep read (run.py --deep; the procedure: P_SOURCE 'DEEP'): SHOW EXTERNAL TABLES / STAGES IN ACCOUNT (minutes on a
# big account) and the per-object Files reads; other reads keep the last deep read's stage links and rows
DEEP = os.environ.get("DEEP") == "1"
QUERY_TAG = os.environ.get("QUERY_TAG", "access-explorer")  # set on the app's own connection; its queries are left out of the activity
APP_ST = os.environ.get("STREAMLIT_APP", "ST_ACCESS_EXPLORER")  # the app inside Snowflake (sql/4_streamlit.sql): its queries carry this StreamlitName
STATEMENT_TIMEOUT = int(os.environ.get("STATEMENT_TIMEOUT", "300"))  # seconds per statement the app runs, 0 = Snowflake's own
WORKERS = max(1, int(os.environ.get("WORKERS", "3")))  # heavy reads at once on the one connection (SHOW_THREADS: the light ones)
ACTIVITY_ON = os.environ.get("ACTIVITY", "1") != "0"  # 0: no ACCESS_HISTORY reads (object use, activity, rules 24-28)
HIERARCHY_ON = os.environ.get("HIERARCHY", "1") != "0"  # 0: the rule checks that walk role paths are skipped (WALKS)
SKIP_ACTIVITY, SKIP_HIERARCHY = "skipped (ACTIVITY=0)", "skipped (HIERARCHY=0)"
# SESSIONS.CLIENT_APPLICATION_ID without its version: people type queries there (rule 25), and short labels for all
INTERACTIVE = set(os.environ.get("INTERACTIVE_CLIENTS", "Snowflake UI,SnowSQL,Snowflake CLI").split(","))
CLIENTS = {"Snowflake UI": "Snowsight", "PythonConnector": "Python", "JavaScript": "Node.js", "Go": "Go",
           "SnowSQL": "SnowSQL", "Snowflake CLI": "Snowflake CLI", "JDBC": "JDBC", "ODBC": "ODBC", ".NET": ".NET"}
# business hours, local time (start inclusive, end exclusive), Monday to Friday: outside them or at a weekend is off-hours; the Activity tab shifts UTC to local with a business-time slider
WORK_HOURS = tuple(int(x) for x in os.environ.get("WORK_HOURS", "7-19").split("-"))
SPIKE = (3, 50)  # rule 28: a day over 3x the usual (median) day on a table, and at least 50 queries
NEW_DAYS = 7  # rule 27: first access in the last 7 days
# tag (last part of its name) = values that make a column/object sensitive; no "=" means any value
SENSITIVE_TAGS = os.environ.get("SENSITIVE_TAGS",
                                "PRIVACY_CATEGORY=IDENTIFIER|QUASI_IDENTIFIER|SENSITIVE,SENSITIVITY=PII|CONFIDENTIAL")
READ_PRIVS = set(os.environ.get("READ_PRIVS", "SELECT,OWNERSHIP").split(","))  # privileges that let you read data
DORMANT_DAYS = int(os.environ.get("DORMANT_DAYS", "90"))  # no login for this long (from the run's FINISHED_AT)
MAX_DEPTH_RULE = int(os.environ.get("MAX_DEPTH_RULE", "5"))  # rule 14
# rule 17: read-only roles by name (capability words only) and by behaviour (mostly read, a few writes)
READ_ROLE_PATTERNS = re.compile(os.environ.get(
    "READ_ROLE_PATTERNS", r"_READ$|_READ_|_R$|_R_|_RO$|_RO_|READONLY|READ_ONLY|VIEWER|_VIEW$|REPORTING|_RPT"), re.I)
READ_SHARE = float(os.environ.get("READ_SHARE", "0.8"))
READ_MIN_OBJECTS = int(os.environ.get("READ_MIN_OBJECTS", "5"))
MAX_PATHS = int(os.environ.get("MAX_PATHS", "200"))  # full chains listed per row; counts are always exact
# rule 18: standard privileges per capability suffix (<TECH>..._READ, ...), JSON {"READ": [...], ...}
_READ = ["SELECT", "REFERENCES", "USAGE", "READ"]  # READ / WRITE: the privileges of an internal stage
CAP_PRIVS = {k: set(v) for k, v in json.loads(os.environ.get("CAP_PRIVS") or json.dumps({
    "READ": _READ, "WRITE": _READ + ["INSERT", "UPDATE", "DELETE", "TRUNCATE", "WRITE"], "EXECUTE": ["USAGE"],
    "OWNER": ["OWNERSHIP"]})).items()}
RULES = {  # number -> (title, why); severity in SEVERITY
    "1": ("Technical role granted to a user or group role", "Technical roles belong under functional roles only."),
    "2": ("Direct privilege on a functional role", "Privileges sit on technical roles, so the role model stays reviewable."),
    "3": ("READ held directly and through another role", "The direct grant is redundant and survives when the other one is removed."),
    "4": ("OWNER role held by a consumer", "Owners can drop and re-grant objects; only the build identity should own."),
    "5": ("Admin role held by a person", "Admin roles bypass the role model; use them through break-glass only."),
    "6": ("Sensitive column without a masking policy", "Everyone who can read the object sees the value in clear."),
    "7": ("Dormant or disabled person can read sensitive data", "Unused access to sensitive data is pure risk."),
    "8": ("Disabled user still holds roles", "Re-enabling the user brings all access back at once."),
    "9": ("Privilege granted to PUBLIC", "Every user, present and future, gets it."),
    "10": ("Person can write to a sensitive object", "Writes to sensitive data should come from the build or a service user."),
    "11": ("Sensitive object reachable through a group role", "Group membership is managed outside Snowflake, so reviews miss it."),
    "12": ("Admin role is a user's default role", "Every session starts with admin rights."),
    "13": ("Orphan role: no users and no parent roles", "Unused roles hide access that nobody reviews."),
    "14": (f"Chain deeper than {MAX_DEPTH_RULE} roles", "Long chains are hard to review and hide where access comes from."),
    "15": ("Future grant in a schema that holds sensitive data", "New tables there are readable before anyone classifies them."),
    "16": (f"Dormant user (no login for {DORMANT_DAYS} days) still holds roles", "Unused accounts are an easy way in."),
    "17": ("Read-only role can write", "The role name or its use says read-only, but it can change data."),
    "18": ("Unusual privilege set", "The role holds more or fewer privileges than its capability (READ, WRITE, ...) "
                                    "stands for, so its name no longer tells what it can do."),
    "19": ("EXECUTE TASK held by a person or consumer role", "Running tasks belongs to the build or a service user."),
    "20": ("OPERATE on a task outside owner/build roles", "The task runs with its owner's privileges, so whoever can "
                                                          "start or resume it borrows them."),
    "21": ("Warehouse MODIFY or OPERATE outside owner/build roles", "Resizing, suspending or resuming a warehouse "
                                                                     "changes cost and availability for everyone."),
    "22": ("Stream on sensitive table readable without the table", "A stream returns the table's changed rows, so it "
                                                                    "leaks data its reader cannot read in the table."),
    "23": ("CREATE privilege on a schema held by a read-only role", "A read-only role that can create objects can "
                                                                     "copy data or change the schema."),
    "24": ("Person changed data or a table's definition", "Changes should come from the build or a pipeline's service "
                                                          "user, so they are reviewed and repeatable."),
    "25": ("Service user used from an interactive client", "A person is typing queries with the service user's "
                                                            "credentials: nobody can tell who did what."),
    "26": ("Admin role used to read or change data", "Admin roles bypass the role model; data work belongs to "
                                                     "functional roles."),
    "27": (f"First access to a table in the last {NEW_DAYS} days", "New use of a table nobody expected is worth a "
                                                                    "look, most of all on sensitive data."),
    "28": ("Unusual volume on a table", "A day far above the usual can be an export, a runaway job or misuse."),
    "29": ("Streamlit app shows its owner's sensitive data to people who cannot read it", "The app runs with its "
           "owner's rights, so everyone who can open it sees what the owner role reads, not what their own roles read."),
    "30": ("View on sensitive data readable without the data", "A view runs with its owner's rights, so its readers "
           "see what it selects from the tables below it, even with no grant on them."),
}
SEVERITY = {"1": "Medium", "2": "Medium", "3": "Low", "4": "High", "5": "High", "6": "Medium", "7": "Critical", "8": "Low",
            "9": "High", "10": "Medium", "11": "Low", "12": "High", "13": "Low", "14": "Low", "15": "Medium",
            "16": "Medium", "17": "High", "18": "Low", "19": "Medium", "20": "High", "21": "Medium", "22": "High",
            "23": "High", "24": "Medium", "25": "High", "26": "Critical", "27": "Low", "28": "Medium", "29": "High",
            "30": "Medium"}  # rule number ->
# severity, edit freely; Critical = act now. Rules 5 and 9 raise some findings to Critical (CRITICAL_WHEN)
SEV_ORDER = ("Critical", "High", "Medium", "Low")
CRITICAL_WHEN = {"5": "the holder is disabled, dormant or never logged in",
                 "9": "it is an admin-level account privilege"}
# and lower some to Low: a role that is read-only only by how it is used, not by its name, is no clear mistake
LOW_WHEN = {"17": "only its use looks read-only: the role is not named as a reader",
            "23": "only its use looks read-only: the role is not named as a reader"}
# account privileges that change who can do what (grants, roles, users, policies, shares): red in Admin holders,
# Critical when granted to PUBLIC (rule 9)
ADMIN_LEVEL = {"MANAGE GRANTS", "CREATE ROLE", "CREATE USER", "APPLY MASKING POLICY", "APPLY ROW ACCESS POLICY", "APPLY TAG",
               "APPLY AGGREGATION POLICY", "APPLY PROJECTION POLICY", "APPLY PASSWORD POLICY", "APPLY SESSION POLICY",
               "APPLY AUTHENTICATION POLICY", "CREATE DATABASE", "CREATE INTEGRATION", "CREATE SHARE", "IMPORT SHARE",
               "CREATE ACCOUNT", "CREATE NETWORK POLICY", "ATTACH POLICY", "OVERRIDE SHARE RESTRICTIONS"}


def sev_of(f):
    """A finding's severity: its own (rules 5 and 9 can be Critical), else its rule's; findings kept from before the
    per-finding severity have none."""
    return f.get("severity") or SEVERITY.get(f["num"], "Low")

# ---------- fake data: users -> group role -> functional roles -> technical roles -> objects ----------

SCHEMAS = {
    "SALES": {"RAW": ["TBL_ORDER_RAW", "EXT_ORDER_FILES"], "CLEAN": ["TBL_ORDER"],
              "CORE": ["TBL_CUSTOMER", "SP_LOAD_CUSTOMER"], "MART": ["VW_CUSTOMER", "ST_CUSTOMER_LOOKUP"],
              "PIPELINE": ["TSK_LOAD_CUSTOMER", "STR_CUSTOMER", "STG_LANDING", "FN_MASK_EMAIL", "SEQ_ORDER_ID",
                           "PIPE_ORDER_RAW", "DT_CUSTOMER_DAILY", "TBL_CUSTOMER_CHANGES"]},
    "SHARED": {"LOGGING": ["TBL_LOGGING"], "MONITORING": ["SP_LOG_RUN"],
               "GOVERNANCE": ["SP_APPLY_RLS"]},
    "FINANCE": {"REPORT": ["TBL_REVENUE", "VW_REVENUE_MONTHLY", "STR_MONTH_CLOSE"]},
}
# demo of deep nesting: group role -> 8 nested functional roles -> WRITE -> READ, 10 role hops from the user
CHAIN = ["GRP_EMEA_ALL", "EMEA", "EMEA_DE", "EMEA_DE_FINANCE", "EMEA_DE_FINANCE_CONTROLLING", "FINANCE",
         "FINANCE_REPORTING", "FINANCE_EDITOR"]
FIN_USERS = [f"FIN_{i:02}" for i in range(1, 15)]  # more than 12 users in one graph column


def fake():
    def kind(obj):
        return {"TBL": "TABLE", "VW": "VIEW", "SP": "PROCEDURE", "TSK": "TASK", "STR": "STREAM", "STG": "STAGE",
                "FN": "FUNCTION", "SEQ": "SEQUENCE", "PIPE": "PIPE", "DT": "DYNAMIC TABLE", "ST": "STREAMLIT",
                "EXT": "EXTERNAL TABLE"}[obj.split("_")[0]]

    F, T = FUNC, TECH
    rg, ur, pv = [], [], []  # (granted role, grantee role), (role, user), (role, privilege, type, object)
    for db, schemas in SCHEMAS.items():
        pv += [(f"{T}{db}_OWNER", p, "DATABASE", db) for p in ("USAGE", "CREATE SCHEMA")]
        for sc, objs in schemas.items():
            base = f"{T}{db}_{sc}"
            rg += [(f"{base}_OWNER", f"{T}{db}_OWNER"), (f"{base}_READ", f"{base}_WRITE")]
            for cap in ("OWNER", "READ", "WRITE", "EXECUTE"):
                pv.append((f"{base}_{cap}", "USAGE", "DATABASE", db))
            pv.append((f"{base}_OWNER", "OWNERSHIP", "SCHEMA", f"{db}.{sc}"))
            pv += [(f"{base}_{c}", "USAGE", "SCHEMA", f"{db}.{sc}") for c in ("READ", "WRITE", "EXECUTE")]
            for o in objs:
                name, k = f"{db}.{sc}.{o}", kind(o)
                pv.append((f"{base}_OWNER", "OWNERSHIP", k, name))
                if k in ("TABLE", "VIEW", "STREAM", "DYNAMIC TABLE", "EXTERNAL TABLE"):
                    pv.append((f"{base}_READ", "SELECT", k, name))
                if k in ("STAGE", "SEQUENCE"):
                    pv.append((f"{base}_READ", "USAGE", k, name))
                if k == "TABLE":  # fake: partial write set on TBL_CUSTOMER_CHANGES (rule 18, has / lacks)
                    pv += [(f"{base}_WRITE", p, k, name) for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")
                           if not (o == "TBL_CUSTOMER_CHANGES" and p in ("DELETE", "TRUNCATE"))]
                if k in ("PROCEDURE", "FUNCTION", "STREAMLIT"):
                    pv.append((f"{base}_EXECUTE", "USAGE", k, name))
    pv += [(f"{T}SALES_CORE_READ", "SELECT", "FUTURE TABLE", "SALES.CORE.<TABLE>"),
           (f"{T}SALES_CORE_OWNER", "OWNERSHIP", "FUTURE TABLE", "SALES.CORE.<TABLE>"),  # the IaC owner: no rule 15
           (f"{T}SHARED_STAGE_READ", "USAGE", "SCHEMA", "SHARED.STAGE"),  # schema not modelled above
           (f"{F}SECURITY", "MANAGE GRANTS", "ACCOUNT", "ACCOUNT"),  # fake: account privilege on a functional role
           (f"{F}ANALYST", "USAGE", "WAREHOUSE", "WH_SALES_XS"),  # fake: direct privilege on a functional role
           ("PUBLIC", "USAGE", "WAREHOUSE", "WH_SALES_XS"),  # fake: grant to PUBLIC (rule 9)
           ("PUBLIC", "VIEW LINEAGE", "ACCOUNT", "ACCOUNT"),  # Snowflake's default on PUBLIC: no rule 9
           (f"{T}SHARED_LOGGING_READ", "INSERT", "TABLE", "SHARED.LOGGING.TBL_LOGGING"),  # fake: READ role writes (17)
           (f"{T}SALES_CORE_WRITE", "CREATE TABLE", "SCHEMA", "SALES.CORE"),
           (f"{T}FINANCE_REPORT_READ", "CREATE VIEW", "SCHEMA", "FINANCE.REPORT"),  # fake: read-only role creates (23)
           (f"{T}WAREHOUSE_OWNER", "OWNERSHIP", "WAREHOUSE", "WH_SALES_XS"),
           (f"{T}WAREHOUSE_OWNER", "OWNERSHIP", "WAREHOUSE", "WH_FINANCE_XS"),
           (f"{T}WAREHOUSE_OWNER", "MODIFY", "WAREHOUSE", "WH_FINANCE_XS"),
           (f"{T}SHARED_MONITORING_EXECUTE", "MONITOR", "WAREHOUSE", "WH_SALES_XS"),
           (f"{T}SALES_CORE_EXECUTE", "OPERATE", "WAREHOUSE", "WH_SALES_XS"),  # fake: not the owner (21)
           (f"{T}SALES_PIPELINE_EXECUTE", "OPERATE", "TASK", "SALES.PIPELINE.TSK_LOAD_CUSTOMER"),  # fake: (18, 20)
           (f"{T}SALES_PIPELINE_EXECUTE", "EXECUTE TASK", "ACCOUNT", "ACCOUNT"),  # fake: reaches a person (19)
           # fake: only their owner, no other grant (on an account the object inventory adds them: inventory_rows)
           (f"{T}SALES_PIPELINE_OWNER", "OWNERSHIP", "STREAMLIT", "SALES.PIPELINE.ST_ORDER_BOARD"),
           (f"{T}SALES_PIPELINE_OWNER", "OWNERSHIP", "NOTEBOOK", "SALES.PIPELINE.NB_CHURN")]
    rg += [
        # technical -> technical (same and cross database)
        (f"{T}SALES_RAW_OWNER", f"{T}SALES_CLEAN_OWNER"),
        (f"{T}SALES_CLEAN_READ", f"{T}SALES_CORE_OWNER"),
        (f"{T}SHARED_MONITORING_EXECUTE", f"{T}SALES_CORE_OWNER"),
        # technical -> functional
        (f"{T}SALES_MART_READ", f"{F}ANALYST"),
        (f"{T}SALES_CORE_READ", f"{F}ANALYST"),
        (f"{T}SALES_OWNER", f"{F}DEPLOY"),
        (f"{T}SHARED_OWNER", f"{F}DEPLOY"),
        (f"{T}SALES_CORE_WRITE", f"{F}ENGINEER"),
        (f"{T}SALES_CORE_READ", f"{F}ENGINEER"),  # fake: READ plus WRITE (rule 3)
        (f"{T}SALES_CORE_EXECUTE", f"{F}ENGINEER"),
        (f"{T}SHARED_LOGGING_READ", f"{F}ENGINEER"),
        (f"{T}SALES_MART_OWNER", f"{F}ENGINEER"),  # fake: OWNER role on a consumer (rule 4)
        (f"{T}SHARED_GOVERNANCE_EXECUTE", f"{F}SECURITY"),
        (f"{T}SHARED_MONITORING_EXECUTE", f"{F}SECURITY"),
        (f"{T}SHARED_STAGE_READ", f"{F}SECURITY"),
        (f"{T}SALES_PIPELINE_EXECUTE", f"{F}ENGINEER"),
        (f"{T}SALES_PIPELINE_READ", f"{F}SUPPORT"),  # fake: reads the stream, not its sensitive table (22)
        (f"{T}SALES_MART_EXECUTE", f"{F}SUPPORT"),  # fake: opens a Streamlit app whose owner reads sensitive data (29)
        (f"{T}WAREHOUSE_OWNER", f"{F}DEPLOY"),
        # functional -> group role (synced from the identity provider)
        (f"{F}ANALYST", "GRP_ANALYSTS"),
        (f"{T}SHARED_LOGGING_READ", "GRP_ANALYSTS"),  # fake: technical role on a group role
        (f"{T}FINANCE_OWNER", f"{F}DEPLOY"),
        (f"{T}FINANCE_REPORT_WRITE", f"{F}{CHAIN[-1]}"),
        (f"{T}SALES_MART_READ", f"{F}LEGACY_REPORTING"),  # fake: orphan role, no users or parents (rule 13)
    ]
    # fake: read-only by name, with one write role inside (rule 17, name + behaviour heuristic)
    rg += [(f"{T}{x}", f"{F}REPORTING_RO") for x in ("SALES_CORE_READ", "SALES_MART_READ", "FINANCE_REPORT_READ",
                                                      "SALES_RAW_WRITE")]
    # fake: mostly read, no read-only name, one write role inside (rule 17, behaviour heuristic)
    rg += [(f"{T}{x}", f"{F}MARKETING") for x in ("SALES_CORE_READ", "SALES_MART_READ", "SALES_CLEAN_READ",
                                                   "FINANCE_REPORT_READ", "SHARED_GOVERNANCE_EXECUTE",
                                                   "SALES_CLEAN_WRITE")]
    chain = [CHAIN[0]] + [F + c for c in CHAIN[1:]]
    rg += [(child, parent) for parent, child in zip(chain, chain[1:])]
    rg += [(r, "SYSADMIN") for r in sorted({g for x in rg for g in x}) if r.startswith((F, T))]  # custom roles -> SYSADMIN
    rg += [("SYSADMIN", "ACCOUNTADMIN"), ("SECURITYADMIN", "ACCOUNTADMIN"),
           ("SYSADMIN", f"{F}SECURITY")]  # fake: functional role holding an admin role
    ur += [
        ("GRP_ANALYSTS", "ANALYST_01"),
        ("GRP_ANALYSTS", "ANALYST_02"),
        (f"{T}SALES_MART_READ", "ANALYST_02"),  # fake: technical role on a user
        (f"{F}ENGINEER", "ENGINEER_01"),
        (f"{F}ANALYST", "ENGINEER_01"),
        (f"{F}SECURITY", "ADMIN_01"),
        (f"{F}DEPLOY", "SVC_DEPLOY"),
        ("SECURITYADMIN", "ADMIN_01"),  # fake: user with an admin role directly
        (f"{F}REPORTING_RO", "REPORT_01"),
        (f"{F}MARKETING", "MARKETING_01"),
        ("SYSADMIN", "OPS_01"),  # fake: admin role that is also the default role (rules 5, 12)
        (f"{F}SUPPORT", "SUPPORT_01"),
    ]
    ur += [(CHAIN[0], u) for u in FIN_USERS]
    # database roles (DB.ROLE): hold grants inside their database, held by account roles like any role; schema
    # HR.PEOPLE is reachable only through them. SC_W holds SC_R; F_ENGINEER holds SC_W
    pv += [("HR.SC_R_PEOPLE", p, k, o) for p, k, o in [("USAGE", "DATABASE", "HR"), ("USAGE", "SCHEMA", "HR.PEOPLE"),
                                                         ("SELECT", "TABLE", "HR.PEOPLE.TBL_EMPLOYEE")]]
    pv += [("HR.SC_W_PEOPLE", p, "TABLE", "HR.PEOPLE.TBL_EMPLOYEE") for p in ("INSERT", "UPDATE")]
    dbr = [("HR.SC_R_PEOPLE", "HR.SC_W_PEOPLE"), ("HR.SC_W_PEOPLE", f"{F}ENGINEER")]
    # HR_01 reads 15 objects of one schema through a database role: over MAX_OBJECTS, so its graph groups them
    # (by schema, and scoped to HR.PAYROLL by type: TABLE and VIEW boxes that open with ?otype=)
    pay = [f"HR.PAYROLL.TBL_PAY_{i:02}" for i in range(13)] + ["HR.PAYROLL.VW_PAY_MONTH", "HR.PAYROLL.VW_PAY_YEAR"]
    pv += [("HR.SC_R_PAYROLL", "USAGE", "DATABASE", "HR"), ("HR.SC_R_PAYROLL", "USAGE", "SCHEMA", "HR.PAYROLL")]
    pv += [("HR.SC_R_PAYROLL", "SELECT", "VIEW" if ".VW_" in o else "TABLE", o) for o in pay]
    dbr += [("HR.SC_R_PAYROLL", f"{F}HR")]
    ur += [(f"{F}HR", "HR_01")]
    # a database granted through database roles only: read / write / manage / create per schema (W holds R, M holds
    # W), 18 of them, held by two group roles (engineers: manage + create, readers: read)
    for sc in ("ODS", "STG", "CORE", "MART", "SANDBOX"):
        r, w, m, c = (f"DW.SC_{x}_{sc}" for x in "RWMC")
        caps = (r, w) if sc == "SANDBOX" else (r, w, m, c)
        # fake: the SANDBOX read role lacks USAGE on its schema, so its readers hold SELECT but are blocked
        pv += [(x, "USAGE", k, o) for x in caps for k, o in (("DATABASE", "DW"), ("SCHEMA", f"DW.{sc}"))
               if not (x == r and sc == "SANDBOX" and k == "SCHEMA")]
        for i in range(1, 4):
            o = f"DW.{sc}.TBL_{sc}_{i:02}"
            pv += [(r, "SELECT", "TABLE", o)] + [(w, p, "TABLE", o) for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")]
        dbr += [(r, w), (w, m)] if m in caps else [(r, w), (w, "GRP_DW_ENGINEERS")]
        dbr += [(r, "GRP_DW_READERS")] + [(x, "GRP_DW_ENGINEERS") for x in (m, c) if x in caps]
        pv += [(m, p, "SCHEMA", f"DW.{sc}") for p in ("MODIFY", "MONITOR") if m in caps]
        pv += [(c, p, "SCHEMA", f"DW.{sc}") for p in ("CREATE TABLE", "CREATE VIEW") if c in caps]
    ur += [("GRP_DW_ENGINEERS", "DW_DEV_01"), ("GRP_DW_READERS", "DW_BI_01"), ("GRP_DW_READERS", "DW_BI_02")]
    # Snowflake's own grants to PUBLIC (BUILTIN, hidden by default): system database roles reaching a few hundred
    # functions and views, the application role, system compute pools and warehouse; the learning role is visible
    for r, sc, k, n in [("CORE_VIEWER", "CORE", "VIEW", 12), ("DATA_METRIC_USER", "CORE", "FUNCTION", 260),
                        ("CORTEX_USER", "CORTEX", "FUNCTION", 40), ("ML_USER", "ML", "FUNCTION", 20),
                        ("ALERT_VIEWER", "ALERT", "VIEW", 5), ("SPCS_VIEWER", "SPCS", "VIEW", 5)]:
        dbr.append((f"SNOWFLAKE.{r}", "PUBLIC"))
        pv += [(f"SNOWFLAKE.{r}", "USAGE", "DATABASE", "SNOWFLAKE"), (f"SNOWFLAKE.{r}", "USAGE", "SCHEMA", f"SNOWFLAKE.{sc}")]
        pv += [(f"SNOWFLAKE.{r}", "USAGE" if k == "FUNCTION" else "SELECT", k,
                f"SNOWFLAKE.{sc}.{'FN' if k == 'FUNCTION' else 'VW'}_{r}_{i:03}") for i in range(n)]
    pv += [("PUBLIC", "USAGE", "APPLICATION_ROLE", "SNOWFLAKE.PUBLIC"),
           ("PUBLIC", "USAGE", "COMPUTE POOL", "SYSTEM_COMPUTE_POOL_CPU"),  # spelled as the snapshot stores it (spell)
           ("PUBLIC", "USAGE", "COMPUTE POOL", "SYSTEM_COMPUTE_POOL_GPU"),
           ("PUBLIC", "USAGE", "WAREHOUSE", "SYSTEM$STREAMLIT_NOTEBOOK_WH"),
           ("SNOWFLAKE_LEARNING_ROLE", "USAGE", "WAREHOUSE", "SNOWFLAKE_LEARNING_WH"),
           ("SNOWFLAKE_LEARNING_ROLE", "USAGE", "DATABASE", "SNOWFLAKE_LEARNING_DB"),
           ("SNOWFLAKE_LEARNING_ROLE", "CREATE SCHEMA", "DATABASE", "SNOWFLAKE_LEARNING_DB")]
    rg.append(("SNOWFLAKE_LEARNING_ROLE", "PUBLIC"))
    grants = [dict(GRANTEE_ROLE=p, PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=c, IS_FUTURE=False) for c, p in rg]
    grants += [dict(GRANTEE_ROLE=p, PRIVILEGE="USAGE", GRANTED_ON="DATABASE_ROLE", OBJECT_NAME=c, IS_FUTURE=False)
               for c, p in dbr]
    grants += [dict(GRANTEE_ROLE=r, PRIVILEGE=p, GRANTED_ON=k.replace("FUTURE ", ""), OBJECT_NAME=o,
                    IS_FUTURE=k.startswith("FUTURE")) for r, p, k, o in pv]
    for g in grants:  # fake: the deploy role granted the READ role its INSERT (What changed: "by")
        g["GRANTED_BY"] = F + "DEPLOY" if g["PRIVILEGE"] == "INSERT" and g["GRANTEE_ROLE"] == f"{T}SHARED_LOGGING_READ"             else "SECURITYADMIN"
    logins = {"ANALYST_01": "2026-11-01 08:40", "ANALYST_02": "2026-07-15 10:05", "ENGINEER_01": "2026-11-02 06:55",
              "ADMIN_01": "2026-10-28 14:20", "SVC_DEPLOY": "2026-11-02 06:00", "FIN_12": None,
              "FIN_13": "2026-05-04 09:30", "FIN_14": "2026-03-02 11:00", "REPORT_01": "2026-10-31 09:15",
              "MARKETING_01": "2026-11-01 13:30", "OPS_01": "2026-10-29 16:45"}  # ANALYST_02, FIN_12/13/14 dormant
    users = [dict(USER_NAME=u, TYPE=t, DISABLED=u == "FIN_14", DEFAULT_ROLE=d, DEFAULT_SECONDARY_ROLES=s,
                  DEFAULT_WAREHOUSE=w, DEFAULT_NAMESPACE=None, LAST_SUCCESS_LOGIN=logins.get(u, "2026-10-30 08:12"))
             for u, t, d, s, w in [("ANALYST_01", "PERSON", "GRP_ANALYSTS", '["ALL"]', "WH_SALES_XS"),
                                   ("ANALYST_02", "PERSON", "GRP_ANALYSTS", "[]", "WH_SALES_XS"),
                                   ("ENGINEER_01", "PERSON", f"{F}ENGINEER", '["ALL"]', "WH_SALES_XS"),
                                   ("ADMIN_01", "PERSON", f"{F}SECURITY", '["ALL"]', None),
                                   ("SVC_DEPLOY", "SERVICE", f"{F}DEPLOY", None, "WH_SALES_XS"),
                                   ("REPORT_01", "PERSON", f"{F}REPORTING_RO", '["ALL"]', "WH_SALES_XS"),
                                   ("MARKETING_01", "PERSON", f"{F}MARKETING", '["ALL"]', "WH_SALES_XS"),
                                   ("OPS_01", "PERSON", "SYSADMIN", '["ALL"]', None),
                                   ("SUPPORT_01", "PERSON", f"{F}SUPPORT", '["ALL"]', "WH_SALES_XS"),
                                   ("HR_01", "PERSON", f"{F}HR", '["ALL"]', None),
                                   ("DW_DEV_01", "PERSON", "GRP_DW_ENGINEERS", '["ALL"]', None),
                                   ("DW_BI_01", "PERSON", "GRP_DW_READERS", '["ALL"]', None),
                                   ("DW_BI_02", "PERSON", "GRP_DW_READERS", '["ALL"]', None)]
             + [(u, "PERSON", CHAIN[0], '["ALL"]', "WH_FINANCE_XS") for u in FIN_USERS]]  # FIN_14 disabled
    usage = [dict(USER_NAME=u, KIND=k, NAME=n, QUERIES=q, LAST_USED="2026-10-30 09:00")
             for u, k, n, q in [("ANALYST_01", "ROLE", "GRP_ANALYSTS", 412),
                                ("ANALYST_01", "WAREHOUSE", "WH_SALES_XS", 412),
                                ("ENGINEER_01", "ROLE", f"{F}ENGINEER", 95),
                                ("ENGINEER_01", "SECONDARY ROLE", f"{F}ANALYST", 40),
                                ("ENGINEER_01", "WAREHOUSE", "WH_SALES_XS", 95),
                                ("ADMIN_01", "ROLE", "SECURITYADMIN", 7),
                                ("SVC_DEPLOY", "ROLE", f"{F}DEPLOY", 1300),
                                ("FIN_01", "ROLE", CHAIN[0], 58),
                                ("FIN_01", "WAREHOUSE", "WH_FINANCE_XS", 58)]]
    sem, pc, sens = "SNOWFLAKE.CORE.SEMANTIC_CATEGORY", "SNOWFLAKE.CORE.PRIVACY_CATEGORY", "SHARED.GOVERNANCE.SENSITIVITY"
    tags = [dict(OBJECT_NAME=o, DOMAIN=dm, COLUMN_NAME=c, TAG_NAME=t, TAG_VALUE=v, APPLY_METHOD=m)
            for o, dm, c, t, v, m in [
                ("SALES.CORE.TBL_CUSTOMER", "COLUMN", "EMAIL", sem, "EMAIL", "CLASSIFIED"),
                ("SALES.CORE.TBL_CUSTOMER", "COLUMN", "EMAIL", pc, "IDENTIFIER", "CLASSIFIED"),
                ("SALES.CORE.TBL_CUSTOMER", "COLUMN", "PHONE", sem, "PHONE_NUMBER", "CLASSIFIED"),
                ("SALES.CORE.TBL_CUSTOMER", "COLUMN", "PHONE", pc, "IDENTIFIER", "CLASSIFIED"),
                ("SALES.CORE.TBL_CUSTOMER", "COLUMN", "BIRTH_DATE", sem, "DATE_OF_BIRTH", "CLASSIFIED"),
                ("SALES.CORE.TBL_CUSTOMER", "COLUMN", "BIRTH_DATE", pc, "QUASI_IDENTIFIER", "CLASSIFIED"),
                ("SALES.MART.VW_CUSTOMER", "COLUMN", "EMAIL", sens, "PII", "MANUAL"),
                ("SHARED.LOGGING.TBL_LOGGING", "COLUMN", "CLIENT_IP", sem, "IP_ADDRESS", "CLASSIFIED"),
                ("SHARED.LOGGING.TBL_LOGGING", "COLUMN", "CLIENT_IP", pc, "QUASI_IDENTIFIER", "CLASSIFIED"),
                ("FINANCE", "DATABASE", None, sens, "CONFIDENTIAL", "MANUAL"),  # inherited by every FINANCE object
                ("SALES.RAW.TBL_ORDER_RAW", "TABLE", None, sens, "INTERNAL", "MANUAL"),  # tagged, not sensitive
                # masked through its tag, but SENSITIVE_TAGS does not count the tag (Sensitive data > Tags)
                ("SALES.RAW.TBL_ORDER_RAW", "COLUMN", "SOURCE_IP", "SHARED.GOVERNANCE.NETWORK_DATA", "IP", "MANUAL"),
                ("HR.PEOPLE", "SCHEMA", None, "SHARED.GOVERNANCE.OWNER", "HR data owner", "MANUAL")]]  # approver
    email = f"CASE WHEN IS_ROLE_IN_SESSION('{F}ENGINEER') THEN VAL ELSE '***MASKED***' END"
    policies = [dict(POLICY_NAME="SHARED.GOVERNANCE." + n, POLICY_KIND=k, OBJECT_NAME=o, COLUMN_NAME=c, ARG_COLUMNS=a,
                     TAG_NAME=t, POLICY_BODY=b) for n, k, o, c, a, t, b in [
        ("MP_EMAIL", "MASKING_POLICY", "SALES.CORE.TBL_CUSTOMER", "EMAIL", None, None, email),
        ("MP_EMAIL", "MASKING_POLICY", "SALES.MART.VW_CUSTOMER", "EMAIL", None, None, email),
        # never uses REGION: every role not listed sees no rows
        ("RAP_REGION", "ROW_ACCESS_POLICY", "FINANCE.REPORT.TBL_REVENUE", None, "REGION", None,
         f"IS_ROLE_IN_SESSION('{F}FINANCE') OR CURRENT_ROLE() = '{F}DEPLOY'"),
        ("RAP_ORDER_REGION", "ROW_ACCESS_POLICY", "SALES.CLEAN.TBL_ORDER", None, "REGION", None,  # really filters
         f"IS_ROLE_IN_SESSION('{F}DEPLOY') OR (CURRENT_ROLE() = '{F}MARKETING' AND REGION = 'EU')"),
        ("RAP_ORDER_MAP", "ROW_ACCESS_POLICY", "SALES.RAW.TBL_ORDER_RAW", None, "REGION", None,  # mapping table: unknown
         "EXISTS (SELECT 1 FROM SHARED.GOVERNANCE.TBL_REGION_MAP M WHERE M.ROLE_NAME = CURRENT_ROLE() "
         "AND M.REGION = REGION)"),
        ("MP_IP", "MASKING_POLICY", None, None, None, "SHARED.GOVERNANCE.NETWORK_DATA",  # on a tag only a raw column carries
         "CASE WHEN EXISTS (SELECT 1 FROM SHARED.GOVERNANCE.TBL_UNMASK U WHERE U.ROLE_NAME = CURRENT_ROLE()) "
         "THEN VAL ELSE '0.0.0.0' END")]]
    run = dict(RUN_ID="fake", FINISHED_AT="2026-11-02 07:00", SOURCES={}, NOTES={})
    streams = [dict(STREAM_NAME="SALES.PIPELINE.STR_CUSTOMER", SOURCE_NAME="SALES.CORE.TBL_CUSTOMER", SOURCE_TYPE="Table"),
               dict(STREAM_NAME="FINANCE.REPORT.STR_MONTH_CLOSE", SOURCE_NAME="FINANCE.REPORT.VW_REVENUE_MONTHLY",
                    SOURCE_TYPE="View")]
    # one app on the container runtime, one on a warehouse its owner role can't use
    apps = [dict(APP_NAME="SALES.MART.ST_CUSTOMER_LOOKUP", QUERY_WAREHOUSE="WH_SALES_XS", COMPUTE_POOL="SYSTEM_COMPUTE_POOL_CPU",
                 RUNTIME_NAME="SYSTEM$ST_CONTAINER_RUNTIME_PY3_11", MAIN_FILE="streamlit_app.py",
                 SOURCE_LOCATION="snow://streamlit/SALES.MART.ST_CUSTOMER_LOOKUP/versions/live/"),
            dict(APP_NAME="SALES.PIPELINE.ST_ORDER_BOARD", QUERY_WAREHOUSE="WH_FINANCE_XS", COMPUTE_POOL=None,
                 RUNTIME_NAME=None, MAIN_FILE="app.py", SOURCE_LOCATION="@SALES.PIPELINE.STG_APPS/order_board")]
    return dict(run=run, GRANT=grants, USER_ROLE=[dict(USER_NAME=u, ROLE_NAME=r, GRANTED_BY="SECURITYADMIN") for r, u in ur],
                USER=users, USAGE=usage, TAG=tags, POLICY=policies, STREAM=streams, OBJECT_USE=fake_use(run["FINISHED_AT"]),
                ACTIVITY=fake_activity(run["FINISHED_AT"]), APP=apps, DEPENDENCY=fake_deps(), LINEAGE=fake_lineage(),
                COLUMN=fake_columns(), FILES=fake_files(run["FINISHED_AT"]),
                UNOWNED=[dict(GRANTEE_ROLE=None, PRIVILEGE="OWNERSHIP", GRANTED_ON="PROCEDURE", OBJECT_NAME="SALES.CORE.SP_LOAD_OLD",
                              IS_FUTURE=False, GRANT_OPTION=False, GRANTED_BY=None)])  # its owner role was dropped


def fake_columns():
    """The fake pipeline's columns (ACCOUNT_USAGE.COLUMNS), more than its column lineage names."""
    return [dict(OBJECT_NAME=o, COLUMN_LIST=chr(31).join(cs)) for o, cs in [
        ("SALES.RAW.TBL_ORDER_RAW", ["ORDER_ID", "EMAIL", "PHONE", "AMOUNT", "LOADED_AT"]),
        ("SALES.CLEAN.TBL_ORDER", ["ORDER_ID", "CUSTOMER_EMAIL", "PHONE", "AMOUNT", "ORDER_DATE"]),
        ("SALES.CORE.TBL_CUSTOMER", ["CUSTOMER_ID", "NAME", "EMAIL", "PHONE", "BIRTH_DATE", "CITY", "CREATED_AT"]),
        ("SALES.MART.VW_CUSTOMER", ["CUSTOMER_ID", "NAME", "EMAIL", "CITY"])]]


def fake_lineage():
    """Column lineage of the fake pipeline: the clean orders copied from the raw ones, customers' email and phone merged
    from the orders, and VW_CUSTOMER read through to the customer columns behind it."""
    rows = [("SALES.CLEAN.TBL_ORDER", "ORDER_ID", "SALES.RAW.TBL_ORDER_RAW", "ORDER_ID", "COPY"),
            ("SALES.CLEAN.TBL_ORDER", "CUSTOMER_EMAIL", "SALES.RAW.TBL_ORDER_RAW", "EMAIL", "COPY"),
            ("SALES.CORE.TBL_CUSTOMER", "EMAIL", "SALES.CLEAN.TBL_ORDER", "CUSTOMER_EMAIL", "COPY"),
            ("SALES.CORE.TBL_CUSTOMER", "PHONE", "SALES.CLEAN.TBL_ORDER", "PHONE", "COPY"),
            ("SALES.MART.VW_CUSTOMER", None, "SALES.CORE.TBL_CUSTOMER", "CUSTOMER_ID", "READ"),
            ("SALES.MART.VW_CUSTOMER", None, "SALES.CORE.TBL_CUSTOMER", "EMAIL", "READ"),
            ("SALES.RAW.TBL_ORDER_RAW", None, "SALES.PIPELINE.STG_LANDING", None, "MOVE"),
            ("SALES.CLEAN.TBL_ORDER", None, "SALES.RAW.TBL_ORDER_RAW", None, "MOVE"),
            ("SALES.CORE.TBL_CUSTOMER", None, "SALES.CLEAN.TBL_ORDER", None, "MOVE"),
            ("SALES.CORE.TBL_CUSTOMER", None, "SALES.PIPELINE.TBL_CUSTOMER_CHANGES", None, "JOIN")]
    out = [dict(OBJECT_NAME=o, COLUMN_NAME=c, SOURCE_NAME=s, SOURCE_COLUMN=sc, HOW=h, LAST_USED="2026-11-02 06:15")
           for o, c, s, sc, h in rows]
    # a copy older than the activity window: in the lineage, with no statement type or role
    return out + [dict(OBJECT_NAME="FINANCE.REPORT.TBL_REVENUE", COLUMN_NAME=None, SOURCE_NAME="SALES.CLEAN.TBL_ORDER",
                       SOURCE_COLUMN=None, HOW="MOVE", LAST_USED="2026-05-10 02:00")]


def fake_deps():
    """OBJECT_DEPENDENCIES of the fake account: views on views on tables, streams on a table and on a view, one table
    this data lacks."""
    return [dict(OBJECT_NAME=o, OBJECT_TYPE=ot, REFERENCED_NAME=r, REFERENCED_TYPE=rt, DEPENDENCY_TYPE=dt) for o, ot, r, rt, dt in [
        ("SALES.MART.VW_CUSTOMER", "VIEW", "SALES.CORE.TBL_CUSTOMER", "TABLE", "BY_NAME"),
        ("FINANCE.REPORT.VW_REVENUE_MONTHLY", "VIEW", "FINANCE.REPORT.TBL_REVENUE", "TABLE", "BY_NAME"),
        ("FINANCE.REPORT.VW_REVENUE_MONTHLY", "VIEW", "FINANCE.REF.TBL_FX_RATE", "TABLE", "BY_NAME"),
        ("HR.PAYROLL.VW_PAY_YEAR", "VIEW", "HR.PAYROLL.VW_PAY_MONTH", "VIEW", "BY_NAME"),
        ("HR.PAYROLL.VW_PAY_MONTH", "VIEW", "HR.PAYROLL.TBL_PAY_00", "TABLE", "BY_NAME"),
        ("SALES.PIPELINE.STR_CUSTOMER", "STREAM", "SALES.CORE.TBL_CUSTOMER", "TABLE", "BY_ID"),
        ("FINANCE.REPORT.STR_MONTH_CLOSE", "STREAM", "FINANCE.REPORT.VW_REVENUE_MONTHLY", "VIEW", "BY_ID"),
        ("SALES.MART.VW_GONE", "VIEW", "SALES.CORE.TBL_CUSTOMER", "TABLE", "BY_NAME"),  # dropped: not in the grants
        # file_links(): the external table on the landing stage, and stage -> pipe -> raw orders
        ("SALES.RAW.EXT_ORDER_FILES", "EXTERNAL TABLE", "SALES.PIPELINE.STG_LANDING", "STAGE", "STAGE_LOCATION"),
        ("SALES.PIPELINE.PIPE_ORDER_RAW", "PIPE", "SALES.PIPELINE.STG_LANDING", "STAGE", "PIPE_SOURCE"),
        ("SALES.RAW.TBL_ORDER_RAW", "TABLE", "SALES.PIPELINE.PIPE_ORDER_RAW", "PIPE", "PIPE_TARGET")]]


def fake_use(end):
    """Demo ACCESS_HISTORY, per user, object, week and READ / WRITE / BASE: some grants never used (Granted vs used: Trim),
    REPORT_01 reads SALES.CORE.TBL_CUSTOMER only through SALES.MART.VW_CUSTOMER (BASE),
    ENGINEER_01 read HR.PEOPLE.TBL_EMPLOYEE only 20+ weeks ago, ANALYST_02 (dormant) nothing since July."""
    w0 = monday(end)
    rd, wr = "READ", "WRITE"
    plan = [("ENGINEER_01", "SALES.CORE.TBL_CUSTOMER", rd, range(26)), ("ENGINEER_01", "SALES.CORE.TBL_CUSTOMER", wr, range(26)),
            ("ENGINEER_01", "SALES.MART.VW_CUSTOMER", rd, range(26)), ("ENGINEER_01", "SHARED.LOGGING.TBL_LOGGING", rd, range(0, 26, 2)),
            ("ENGINEER_01", "HR.PEOPLE.TBL_EMPLOYEE", rd, range(20, 25)),
            ("ANALYST_01", "SALES.CORE.TBL_CUSTOMER", rd, range(26)), ("ANALYST_01", "SALES.MART.VW_CUSTOMER", rd, range(26)),
            ("ANALYST_02", "SALES.MART.VW_CUSTOMER", rd, range(17, 26)),
            ("FIN_01", "FINANCE.REPORT.TBL_REVENUE", rd, range(26)), ("FIN_01", "FINANCE.REPORT.VW_REVENUE_MONTHLY", rd, range(0, 26, 3)),
            ("REPORT_01", "SALES.MART.VW_CUSTOMER", rd, range(26)), ("REPORT_01", "SALES.CORE.TBL_CUSTOMER", "BASE", range(26)),
            ("REPORT_01", "FINANCE.REPORT.TBL_REVENUE", rd, range(0, 12)),
            ("SVC_DEPLOY", "SALES.CORE.TBL_CUSTOMER", wr, range(26)), ("SVC_DEPLOY", "SALES.CLEAN.TBL_ORDER", wr, range(26)),
            ("SVC_DEPLOY", "SALES.RAW.TBL_ORDER_RAW", rd, range(26)), ("HR_01", "HR.PAYROLL.TBL_PAY_00", rd, range(26)),
            ("HR_01", "HR.PAYROLL.VW_PAY_MONTH", rd, range(0, 26, 4)),
            ("DW_BI_01", "SALES.PIPELINE.DT_CUSTOMER_DAILY", rd, range(6, 12)),  # Object activity: last used 31-90 days ago
            ("DW_DEV_01", "SALES.PIPELINE.TBL_CUSTOMER_CHANGES", wr, range(15, 20))]  # 91-180 days ago, written only
    out = []
    for u, o, act, weeks in plan:
        for i in weeks:
            wk = w0 - timedelta(weeks=i)
            n = 1 + (i * 5 + len(o) + len(u)) % (4 if act == wr else 9)
            last = datetime.combine(wk, datetime.min.time()) + timedelta(days=min(4, (day(end) - wk).days), hours=6)
            out.append(dict(USER_NAME=u, OBJECT_NAME=o, WEEK=wk.isoformat(), ACTION=act, QUERIES=n,
                            LAST_USED=last.strftime("%Y-%m-%d %H:%M")))
    return out


def fake_activity(end):
    """Demo of activity_sql(): ACTIVITY_DAYS of table use per day, user, role, client and statement, with one finding
    for each of rules 24-28: ENGINEER_01 changes TBL_CUSTOMER and alters it, SVC_DEPLOY from Snowsight, OPS_01 reads
    revenue as SYSADMIN, ENGINEER_01 reads TBL_EMPLOYEE for the first time, REPORT_01's busy day on VW_CUSTOMER;
    SUPPORT_01 opens the Streamlit app ST_CUSTOMER_LOOKUP, whose queries run as its owner role. Reads of VW_CUSTOMER
    and VW_PAY_YEAR also read their base tables (BASE rows): REPORT_01 reads TBL_CUSTOMER only through VW_CUSTOMER,
    ANALYST_01 both ways (readers_of); VW_PAY_MONTH, between VW_PAY_YEAR and TBL_PAY_00, has no row of its own
    (used_through). One ANALYST_01 read has no QUERY_HISTORY row: UNKNOWN_ROLE, no statement or client."""
    e, F, T, n = day(end), FUNC, TECH, ACTIVITY_DAYS
    rd, wr = ("READ", "SELECT"), ("WRITE", "MERGE")
    plan = [("ENGINEER_01", F + "ENGINEER", "PythonConnector", "SALES.CORE.TBL_CUSTOMER", rd, range(n), 12),
            ("ENGINEER_01", F + "ENGINEER", "Snowflake UI", "SALES.CORE.TBL_CUSTOMER", ("WRITE", "INSERT"), range(3, n, 9), 2),
            ("ENGINEER_01", F + "ENGINEER", "Snowflake UI", "SALES.CORE.TBL_CUSTOMER", ("DDL", "ALTER_TABLE_ADD_COLUMN"), [12], 1),
            ("ENGINEER_01", F + "ENGINEER", "Snowflake UI", "SHARED.LOGGING.TBL_LOGGING", rd, range(0, n, 2), 4),
            ("ENGINEER_01", F + "ENGINEER", "Snowflake UI", "HR.PEOPLE.TBL_EMPLOYEE", rd, [1, 3], 3),
            ("ANALYST_01", "GRP_ANALYSTS", "Snowflake UI", "SALES.MART.VW_CUSTOMER", rd, range(n), 9),
            ("ANALYST_01", "GRP_ANALYSTS", "JDBC", "SALES.CORE.TBL_CUSTOMER", rd, range(0, n, 3), 5),
            ("REPORT_01", F + "REPORTING_RO", "JDBC", "SALES.MART.VW_CUSTOMER", rd, range(n), 20),
            ("REPORT_01", F + "REPORTING_RO", "JDBC", "FINANCE.REPORT.TBL_REVENUE", rd, range(n), 6),
            ("FIN_01", F + "FINANCE_EDITOR", "ODBC", "FINANCE.REPORT.TBL_REVENUE", rd, range(0, n, 2), 7),
            ("HR_01", F + "HR", "Snowflake UI", "HR.PAYROLL.TBL_PAY_00", rd, range(n), 4),
            ("HR_01", F + "HR", "Snowflake UI", "HR.PAYROLL.VW_PAY_YEAR", rd, range(n), 2),
            ("OPS_01", "SYSADMIN", "Snowflake UI", "FINANCE.REPORT.TBL_REVENUE", rd, [5, 6], 3),
            ("SVC_DEPLOY", F + "DEPLOY", "PythonConnector", "SALES.CORE.TBL_CUSTOMER", wr, range(n), 24),
            ("SVC_DEPLOY", F + "DEPLOY", "PythonConnector", "SALES.RAW.TBL_ORDER_RAW", rd, range(n), 24),
            ("SVC_DEPLOY", F + "DEPLOY", "Snowflake UI", "SALES.CORE.TBL_CUSTOMER", rd, [2, 9], 2),
            ("SUPPORT_01", T + "SALES_MART_OWNER", "Snowflake UI", "SALES.MART.VW_CUSTOMER", rd, range(0, 20, 3), 5)]
    out = []
    for u, r, cl, o, (act, qt), days, k in plan:
        for i in days:
            dd = e - timedelta(days=i)
            q = 400 if (u, o, i) == ("REPORT_01", "SALES.MART.VW_CUSTOMER", 4) else k + (i * 7 + len(o)) % 3
            h, late = 8 + (i + len(u)) % 9, q if u == "OPS_01" else q // 3 if cl == "Snowflake UI" else 0
            hours = {str(h): q - late, "22": late} if late else {str(h): q}
            out.append(dict(DAY=dd.isoformat(), USER_NAME=u, ROLE_NAME=r, CLIENT=cl, OBJECT_NAME=o, ACTION=act,
                            QUERY_TYPE=qt, QUERIES=q, LAST_USED=f"{dd.isoformat()} {22 if late else h:02}:15", HOURS=hours,
                            APP="SALES.MART.ST_CUSTOMER_LOOKUP" if u == "SUPPORT_01" else None, SOURCE=None))
    base = {"SALES.MART.VW_CUSTOMER": "SALES.CORE.TBL_CUSTOMER", "HR.PAYROLL.VW_PAY_YEAR": "HR.PAYROLL.TBL_PAY_00"}
    out += [x | dict(OBJECT_NAME=base[x["OBJECT_NAME"]], ACTION="BASE", SOURCE=x["OBJECT_NAME"])
            for x in out if x["OBJECT_NAME"] in base]  # the same queries read the table under the view
    # the pipeline's copy hops (MOVE): stage -> raw orders -> clean orders -> customers, which VW_CUSTOMER reads
    for src, o, qt in [("SALES.PIPELINE.STG_LANDING", "SALES.RAW.TBL_ORDER_RAW", "COPY"),
                       ("SALES.RAW.TBL_ORDER_RAW", "SALES.CLEAN.TBL_ORDER", "INSERT"),
                       ("SALES.CLEAN.TBL_ORDER", "SALES.CORE.TBL_CUSTOMER", "MERGE"),
                       ("SALES.PIPELINE.TBL_CUSTOMER_CHANGES", "SALES.CORE.TBL_CUSTOMER", "MERGE")]:
        for i in range(0, n, 7):
            dd = e - timedelta(days=i)
            out.append(dict(DAY=dd.isoformat(), USER_NAME="SVC_DEPLOY", ROLE_NAME=F + "DEPLOY", CLIENT="PythonConnector",
                            OBJECT_NAME=o, ACTION="JOIN" if src.endswith("_CHANGES") else "MOVE", QUERY_TYPE=qt, QUERIES=24, LAST_USED=f"{dd.isoformat()} 06:15",
                            HOURS={"6": 24}, APP=None, SOURCE=src) | (dict(RUN_BY="SALES.CORE.SP_LOAD_CUSTOMER", RUN_KIND="procedure",
                                                                         RUN_TASK=None) if o == "SALES.CLEAN.TBL_ORDER" else {}))
    # the procedure SP_LOAD_CUSTOMER truncates and fills the clean orders at 02, 10 and 18 UTC, and did not run the last
    # two days before today (a missed load, Home's loads to look at); SVC_DEPLOY removes the
    # loaded files from the landing stage once a week (REMOVE: real files gone), ENGINEER_01 lists them (FILE rows)
    proc, tsk = "SALES.CORE.SP_LOAD_CUSTOMER", "SALES.PIPELINE.TSK_LOAD_CUSTOMER"
    for i in (i for i in range(n) if i not in (1, 2)):
        dd, hs = (e - timedelta(days=i)).isoformat(), [h for h in (2, 10, 18) if i or h < day_hour(end)]
        out += [dict(DAY=dd, USER_NAME="SVC_DEPLOY", ROLE_NAME=F + "DEPLOY", CLIENT="PythonConnector",
                     OBJECT_NAME="SALES.CLEAN.TBL_ORDER", ACTION="WRITE", QUERY_TYPE=qt, QUERIES=len(hs),
                     LAST_USED=f"{dd} {hs[-1]:02}:00", HOURS={str(h): 1 for h in hs}, APP=None, SOURCE=None, RUN_BY=proc,
                     RUN_KIND="procedure", RUN_TASK=None) for qt in ("TRUNCATE_TABLE", "INSERT")]
    # waste (Waste and savings): every Sunday the procedure copies the clean orders into DW.ODS.TBL_ODS_01, which
    # nobody reads, and builds a scratch table it drops again (not in the inventory)
    for i in range(0, n, 7):
        dd = (e - timedelta(days=i)).isoformat()
        out += [dict(DAY=dd, USER_NAME="SVC_DEPLOY", ROLE_NAME=F + "DEPLOY", CLIENT="PythonConnector", OBJECT_NAME=o,
                     ACTION=act, QUERY_TYPE=qt, QUERIES=1, LAST_USED=f"{dd} 03:00", HOURS={"3": 1}, APP=None, SOURCE=src,
                     RUN_BY=proc, RUN_KIND="procedure", RUN_TASK=None)
                for o, act, qt, src in [("DW.ODS.TBL_ODS_01", "MOVE", "INSERT", "SALES.CLEAN.TBL_ORDER"),
                                        ("DW.ODS.TBL_ODS_01", "WRITE", "INSERT", None),
                                        ("DW.STG.TMP_ORDER_SCRATCH", "WRITE", "CREATE_TABLE_AS_SELECT", None)]]
    for u, r, qt, days in [("SVC_DEPLOY", F + "DEPLOY", "REMOVE_FILES", range(3, n, 7)),
                           ("ENGINEER_01", F + "ENGINEER", "LIST_FILES", [2, 9])]:
        out += [dict(DAY=(e - timedelta(days=i)).isoformat(), USER_NAME=u, ROLE_NAME=r, CLIENT="Snowflake UI",
                     OBJECT_NAME="SALES.PIPELINE.STG_LANDING", ACTION="FILE", QUERY_TYPE=qt, QUERIES=1,
                     LAST_USED=f"{(e - timedelta(days=i)).isoformat()} 06:30", HOURS={"6": 1}, APP=None, SOURCE=None)
                for i in days]
    for k, x in enumerate(out):  # QUERY_HISTORY's columns; the task TSK_LOAD_CUSTOMER runs the customer merge
        q, w = x["QUERIES"], x["ACTION"] == "WRITE"
        task = x["ACTION"] in ("WRITE",) + HOPS and (x["USER_NAME"], x["OBJECT_NAME"], x["QUERY_TYPE"]) == (
            "SVC_DEPLOY", "SALES.CORE.TBL_CUSTOMER", "MERGE")
        x.setdefault("RUN_BY", tsk if task else None)
        x.setdefault("RUN_KIND", "task" if task else "direct")
        x.setdefault("RUN_TASK", tsk if task else None)
        x.update(WAREHOUSE_NAME=None if x["ACTION"] == "FILE" else
                 "WH_FINANCE_XS" if x["OBJECT_NAME"].startswith("FINANCE.") else "WH_SALES_XS",
                 ROWS_INSERTED=q * 100 if w and x["QUERY_TYPE"] in ("INSERT", "MERGE") else None,
                 ROWS_UPDATED=q * 40 if w and x["QUERY_TYPE"] == "MERGE" else None, ROWS_DELETED=None,
                 SECONDS=round(q * 1.5, 1), OPERATION="ALTER" if x["ACTION"] == "DDL" else None,
                 LAST_SESSION_ID=7_000_000_000 + k)
    # a query ACCESS_HISTORY has and QUERY_HISTORY lacks: kept, with no role, statement, client, warehouse or seconds
    d2 = (e - timedelta(days=2)).isoformat()
    x = dict(DAY=d2, USER_NAME="ANALYST_01", ROLE_NAME=UNKNOWN_ROLE, CLIENT=None, OBJECT_NAME="SALES.MART.VW_CUSTOMER",
             ACTION="READ", QUERY_TYPE=None, QUERIES=1, LAST_USED=f"{d2} 10:15", HOURS={"10": 1}, APP=None, SOURCE=None,
             RUN_BY=None, RUN_KIND="direct", RUN_TASK=None, WAREHOUSE_NAME=None, ROWS_INSERTED=None, ROWS_UPDATED=None,
             ROWS_DELETED=None, SECONDS=None, OPERATION=None, LAST_SESSION_ID=None)
    return out + [x, x | dict(OBJECT_NAME=base[x["OBJECT_NAME"]], ACTION="BASE", SOURCE=x["OBJECT_NAME"])]


def day_hour(v):
    """The hour of a time given as text 'YYYY-MM-DD HH:MM' (fake data)."""
    return int(str(v)[11:13] or 0)


def fake_files(end):
    """Demo of the Files reads (TBL_ACCESS_FILES), ACTIVITY_DAYS long: files land on STG_LANDING every evening at 22:00
    UTC (DIRECTORY), the external table EXT_ORDER_FILES registers them at 23:00 (REGISTRATION), the pipe PIPE_ORDER_RAW
    loads them into TBL_ORDER_RAW at 23:00 (COPY, PIPE). Nothing came 5 days ago (a missed day), the files of 4
    days ago landed late (01:00), and some loads failed the last 2 days (file_pattern's flags). TBL_PAY_00 loads from
    its own table stage (internal stage) at 05:00, 3 days ago early (the evening before, 23:00), 6 days ago only partly;
    FIN_01 uploads TBL_REVENUE from a user stage once a week."""
    e, out = day(end), []
    stg, ext, pipe, raw = ("SALES.PIPELINE.STG_LANDING", "SALES.RAW.EXT_ORDER_FILES", "SALES.PIPELINE.PIPE_ORDER_RAW",
                           "SALES.RAW.TBL_ORDER_RAW")
    for i in range(1, ACTIVITY_DAYS):  # the end day's evening has not come yet
        if i == 5:
            continue
        d, bad = (e - timedelta(days=i)).isoformat(), 2 * (i < 3)
        for o, kind, src, act, tgt, via, h, n, rows in [
                (stg, "stage", "DIRECTORY", "WRITTEN", None, None, 1 if i == 4 else 22, 24, None),
                (ext, "external table", "REGISTRATION", "REGISTERED", None, None, 23, 24, None),
                (stg, "stage", "COPY", "LOADED", raw, pipe, 23, 24 - bad, (24 - bad) * 1000),
                (pipe, "pipe", "PIPE", "LOADED", None, None, 23, 24 - bad, None)] + (
                [(stg, "stage", "COPY", "LOAD_FAILED", raw, pipe, 23, bad, 0)] if bad else []):
            out.append(dict(DAY=d, OBJECT_NAME=o, KIND=kind, SOURCE=src, ACTION=act, TARGET_NAME=tgt, VIA=via, FILES=n,
                            BYTES=n * 1_500_000, ROWS_LOADED=rows, LAST_AT=f"{d} {h}:05", HOURS={str(h): n}))
    pay, rev = "HR.PAYROLL.TBL_PAY_00", "FINANCE.REPORT.TBL_REVENUE"
    for i in range(1, ACTIVITY_DAYS):  # an internal stage and a user stage: the table is the object (copy_sql)
        d = (e - timedelta(days=i)).isoformat()
        h = 23 if i == 3 else 5
        loads = [(pay, "internal stage", "LOADED", 2)] + [(pay, "internal stage", "PARTIALLY_LOADED", 1)] * (i == 6)
        loads += [(rev, "user stage", "LOADED", 1)] * (i % 7 == 3)
        out += [dict(DAY=d, OBJECT_NAME=o, KIND=k, SOURCE="COPY", ACTION=act, TARGET_NAME=o, VIA=None, FILES=n,
                     BYTES=n * 400_000, ROWS_LOADED=n * 900, LAST_AT=f"{d} {9 if k == 'user stage' else h:02}:10",
                     HOURS={str(9 if k == "user stage" else h): n}) for o, k, act, n in loads]
        if i % 7 == 1:  # a weekly load into a staging table nobody reads (Waste and savings)
            out.append(dict(DAY=d, OBJECT_NAME=stg, KIND="stage", SOURCE="COPY", ACTION="LOADED", TARGET_NAME="DW.STG.TBL_STG_01",
                            VIA=None, FILES=3, BYTES=3 * 2_000_000, ROWS_LOADED=3 * 5000, LAST_AT=f"{d} 04:10", HOURS={"4": 3}))
    return out


def day(v):
    """A date from Snowflake (date / datetime) or text."""
    if isinstance(v, datetime):
        return v.date()
    return v if isinstance(v, date) else date.fromisoformat(str(v).strip()[:10])


def dated(v):
    """Whether v is a day day() reads."""
    try:
        day(v)
        return v is not None
    except (TypeError, ValueError):
        return False


def monday(v):
    """Start (Monday) of the week of v: weeks are counted the same whatever WEEK_START the account uses."""
    d = day(v)
    return d - timedelta(days=d.weekday())


def fake_previous():
    """The demo's earlier snapshot (What changed): a day before fake(), GRP_ANALYSTS without F_ANALYST, the READ role
    without its INSERT, F_MARKETING still holding SALES.CORE write, F_ANALYST holding an OWNER role (rule 4, fixed
    since), ANALYST_01 still holding T_SALES_CLEAN_READ directly (rule 1; revoked since: no longer reads the clean orders) and ANALYST_02 not
    dormant yet."""
    d, F, T = fake(), FUNC, TECH
    gone = {("GRP_ANALYSTS", "USAGE", F + "ANALYST"), (T + "SHARED_LOGGING_READ", "INSERT", "SHARED.LOGGING.TBL_LOGGING")}
    g = [x for x in d["GRANT"] if (x["GRANTEE_ROLE"], x["PRIVILEGE"], x["OBJECT_NAME"]) not in gone]
    g += [dict(GRANTEE_ROLE=r, PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=c, IS_FUTURE=False, GRANTED_BY="SECURITYADMIN")
          for c, r in [(T + "SALES_CORE_WRITE", F + "MARKETING"), (T + "SALES_MART_OWNER", F + "ANALYST")]]
    us = [x | dict(LAST_SUCCESS_LOGIN="2026-10-20 10:05") if x["USER_NAME"] == "ANALYST_02" else x for x in d["USER"]]
    ur = d["USER_ROLE"] + [dict(USER_NAME="ANALYST_01", ROLE_NAME=T + "SALES_CLEAN_READ", GRANTED_BY="USERADMIN")]
    t = "2026-11-01 07:00"
    return d | dict(GRANT=g, USER=us, USER_ROLE=ur, run=dict(d["run"], RUN_ID="fake-previous", FINISHED_AT=t),
                    OBJECT_USE=fake_use(t), ACTIVITY=fake_activity(t), FILES=fake_files(t))


def snapshot(query, where, tries=3, old=None):
    """The last OK run of the snapshot tables. query(sql) -> list of dicts; where = DB.SCHEMA of the tables. A run that
    finishes while we read deletes the rows we read from, so the read starts again on the new run. old: the data held
    (cache.last), returned when it holds the same run in the shape this code reads: a finished run's rows never change,
    but a pickle from older code may lack a table or still carry RUN_ID."""
    ask = getattr(query, "fresh", query)  # cache.parted(): never from a part, a newer run must show
    latest = lambda: ask(f"SELECT RUN_ID, FINISHED_AT, SOURCES, NOTES FROM {where}.TBL_ACCESS_RUN WHERE STATUS = 'OK' "  # noqa: E731
                         "ORDER BY FINISHED_AT DESC LIMIT 1")
    t0 = time.monotonic()
    say(f"Reading the last OK run of {where}.TBL_ACCESS_RUN…")
    try:
        runs, why = latest(), f"No OK run in {where}.TBL_ACCESS_RUN: CALL SP_ACCESS_SNAPSHOT() first (sql/2_snapshot.sql)"
    except Exception as e:  # no setup here, or no SELECT on it; a lost session is no empty snapshot
        if lost(e):
            raise
        runs, why = [], f"{where}.TBL_ACCESS_RUN: {line(e)}"
    if not runs or runs[0].get("RUN_ID") is None:  # a fresh setup, every run failed, or no run id: empty pages that say so
        say(why)
        return {t: [] for t in TABLES + OPTIONAL} | {"run": dict(
            RUN_ID=None, FINISHED_AT=None, SOURCES={k: "UNAVAILABLE" for k in SRC.values()}, NOTES={"no_run": why})}
    run = runs[0]
    names = TABLES + [t for t in OPTIONAL if ACTIVITY_ON or t not in HISTORY]
    if (isinstance(old, dict) and (old.get("run") or {}).get("RUN_ID") == run["RUN_ID"]
            and all(isinstance(old.get(t), list) and not (old[t] and "RUN_ID" in old[t][0])
                    or t in OPTIONAL and t in old and old[t] is None for t in names)  # a table this setup lacks
            and not (old.get("ACTIVITY") and isinstance(old["ACTIVITY"][0].get("HOURS"), str))
            and not old["run"].get("UNREAD")):  # a table that failed to read is read again
        say(f"Run {run['RUN_ID']} is the one held: nothing read again, done in {took(t0)}")
        return old
    for k in ("SOURCES", "NOTES"):  # VARIANT comes back as JSON text; a NULL or a JSON null is none
        try:
            v = json.loads(run.get(k)) if isinstance(run.get(k), str) else run.get(k)
        except ValueError:
            v = None
        run[k] = v if isinstance(v, dict) else {}
    # EXCLUDE, not a column list: a table made by an older setup may lack a newer column; RUN_ID is the same on every row
    sqls = [f"SELECT * EXCLUDE (RUN_ID) FROM {where}.TBL_ACCESS_{t} WHERE RUN_ID = '{run['RUN_ID']}'" for t in names]
    # to verify: concurrent cursors on the Streamlit in Snowflake session; WORKERS=1 reads one after another
    say(f"Run {run['RUN_ID']} finished {run['FINISHED_AT']}: reading {len(names)} tables, {WORKERS} at a time")
    got = each(query, sqls, WORKERS, [f"TBL_ACCESS_{t}" for t in names])
    d = {}
    for t, g in zip(names, got):
        if isinstance(g, Exception) and lost(g):  # a lost session is no empty table: the load stops and says so
            raise g
        d[t] = None if isinstance(g, Exception) else g  # an OPTIONAL table a setup from before it lacks: the screen says so
        if isinstance(g, Exception) and t not in OPTIONAL:  # missing or not readable: empty, and the note says why
            d[t] = []
            run["SOURCES"][SRC[t]] = "UNAVAILABLE"
            run["NOTES"][SRC[t]] = f"TBL_ACCESS_{t}: {line(g)}"
            run.setdefault("UNREAD", []).append(t)
    try:  # none when no OK row is left (a run deleting it now), or it can't be read: what was read stays
        new = latest() if tries > 1 else None
    except Exception as e:
        if lost(e):
            raise
        new = None
    if new and new[0]["RUN_ID"] != run["RUN_ID"]:
        say("A newer run finished while reading: reading it")
        return snapshot(query, where, tries - 1, old)
    if not ACTIVITY_ON:  # the tables are not read: the screens and rules 24-28 say so
        d |= {t: [] for t in HISTORY}
        run["SOURCES"] = run["SOURCES"] | {"object_use": "SKIPPED", "activity": "SKIPPED", "lineage": "SKIPPED"}
        run["NOTES"] = run["NOTES"] | {"object_use": SKIP_ACTIVITY, "activity": SKIP_ACTIVITY, "lineage": SKIP_ACTIVITY}
    say(f"done in {took(t0)}")
    return d | {"run": run, "ACTIVITY": hours_of(d["ACTIVITY"]), "FILES": hours_of(d.get("FILES"))}


def hours_of(rows):
    """ACTIVITY rows with HOURS as a dict: a VARIANT comes back as JSON text."""
    return rows if rows is None else [x | {"HOURS": hours(x["HOURS"])} if isinstance(x.get("HOURS"), str) else x
                                      for x in rows]


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def app_ref(o):
    """A Streamlit app's DB.SCHEMA.NAME as a quoted identifier. A personal database (USER$first.last@company.com) has
    dots in its name, so its schema and app are taken from the right."""
    parts = o.rsplit(".", 2) if o.upper().startswith("USER$") else o.split(".", 2)
    return ".".join(ident(p) for p in parts)


def line(e):
    return " ".join(str(e).split())[:300]


def lost(e):
    """Whether e means the session is gone (a dropped connection, an expired login) or has no warehouse (606: every
    SELECT fails, SHOW still works), not a table this role can't read: that stops the load with its real message
    instead of minutes of SHOW fallbacks. to verify: errno 390111 / 390112 / 390114 for an ended session."""
    return (isinstance(e, ConnectionError) or type(e).__name__ in ("OperationalError", "InterfaceError")
            or getattr(e, "errno", None) in (606, 390111, 390112, 390114) or "000606" in str(e))


def slow(e):
    """A statement that timed out: the source may be readable, a retry or a bigger warehouse helps."""
    return isinstance(e, TimeoutError) or timed_out(e)


def timed_out(e):
    """to verify: Snowflake cancels a statement past STATEMENT_TIMEOUT_IN_SECONDS with error 000630 "Statement reached
    its statement or warehouse timeout of N second(s) and was canceled."."""
    return getattr(e, "errno", None) == 630 or "reached its statement or warehouse timeout" in str(e)


def timeout_hint(e=None, mine=True):
    """What a timeout means and how to give the statement longer, in minutes. N comes from the error ("timeout of N
    second(s)"): Snowflake applies the lowest limit, so one that is not the app's STATEMENT_TIMEOUT (mine: the app sent
    it) comes from the warehouse or account, and a longer STATEMENT_TIMEOUT would not help."""
    m = re.search(r"timeout of (\d+) second", str(e or ""))
    n = int(m[1]) if m else STATEMENT_TIMEOUT
    if mine and STATEMENT_TIMEOUT and n == STATEMENT_TIMEOUT:
        return f"stopped after {n / 60:g} min (STATEMENT_TIMEOUT={n}); set STATEMENT_TIMEOUT={2 * n} for {2 * n / 60:g} minutes"
    took = f"stopped after {n / 60:g} min" if m else "stopped"
    return (f"{took} by the warehouse or account STATEMENT_TIMEOUT_IN_SECONDS, not the app's STATEMENT_TIMEOUT: "
            "an admin can raise it")


def step_name(sql):
    """The step a statement belongs to, for an error: the first table it reads, else its first words."""
    m = re.search(r"\bFROM\s+(?:TABLE\()?([\w.$\"]+)", sql, re.I)
    return m[1] if m else " ".join(sql.split()[:3])


def db_ident(name):
    """A database role's qualified name DB.ROLE (unquoted) -> "DB"."ROLE"."""
    return ".".join(ident(p) for p in name.split(".", 1))


def qualify(db, name):
    """A database role of db as DB.ROLE, whether SHOW gave it bare or qualified."""
    return name if name.startswith(db + ".") else f"{db}.{name}"


SHOW_THREADS = int(os.environ.get("SHOW_THREADS", "16"))  # statements sent at once by each(): independent reads are slow one after another


_sink = contextvars.ContextVar("progress", default=None)  # where say() sends a line; each() hands it to its threads
_worker = threading.local()  # n: the worker number of an each() thread
BEAT = 60  # seconds between the "still working" lines of a long load


@contextmanager
def progress(fn):
    """The reads inside report what they do as fn(line) ("SHOW GRANTS TO ROLE: 340 of 2,000"): server.py keeps the
    lines for the page. A context variable, so two loads at once (shared and My access) keep their own lines.
    Every BEAT seconds one more line says what is still running and for how long (or the last line and how long
    since it), then how long the whole read has run, so a statement that takes many minutes still shows signs of life
    and a slow step is not mistaken for the whole read."""
    s = dict(fn=fn, last=None, last_t=time.monotonic(), running={})
    stop, t0 = threading.Event(), time.monotonic()

    def beat():
        while not stop.wait(BEAT):
            now, run = time.monotonic(), dict(s["running"])
            what = (", ".join(f"{k} (for {span(now - v)})" for k, v in run.items())
                    or (f"{s['last']} (for {span(now - s['last_t'])})" if s["last"] else "starting"))
            fn(f"Still working: {what} · whole read {span(now - t0)}")
    t = _sink.set(s)
    threading.Thread(target=beat, daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        _sink.reset(t)


def say(text):
    s = _sink.get()
    if s:
        s["last"], s["last_t"] = text, time.monotonic()
        s["fn"](text)


def span(sec):
    """45 s, 6 min: a step that started a moment ago is not "0 min"."""
    return f"{sec:.0f} s" if sec < 90 else f"{sec / 60:.0f} min"


def took(t0):
    return f"{time.monotonic() - t0:.0f} s"


@contextmanager
def step(name):
    """A build step: a line when it starts, one with its time when it ends, and the heartbeat names it while it runs."""
    s, t0 = _sink.get(), time.monotonic()
    if s:
        s["running"][name] = t0
    say(f"{name}…")
    try:
        yield
    finally:
        if s:
            s["running"].pop(name, None)
    say(f"{name}: done in {took(t0)}")


def one(query, sql):
    """query(sql): the rows, or the exception if it failed."""
    try:
        return query(sql)
    except Exception as e:
        return e


def each(query, sqls, n=None, what=None):
    """query(sql) for every sql, n at a time (SHOW_THREADS; WORKERS for heavy reads), in order: the rows, or the
    exception of a failed one. what: progress lines (say), a label for a wave of like statements ("SHOW GRANTS TO
    ROLE: 340 of 2,000", a timeout on its own line), or one name per statement for a few heavy reads ("[w2] USAGE ...")."""
    keep = getattr(query, "keep", None)  # cache.parted(): reads already kept as parts come from disk
    if keep:
        return keep(list(sqls), what, lambda q, s, w: each(q, s, n, w))
    sqls, n = list(sqls), n or SHOW_THREADS
    names = what if isinstance(what, list) else None
    done, lock, step = [0], threading.Lock(), max(1, len(sqls) // 10)

    def run(i):
        tag = f"[w{_worker.n}] " if names and getattr(_worker, "n", 0) else ""
        s = _sink.get()
        if names:
            say(f"{tag}{names[i]}…")
            if s:
                s["running"][names[i]] = time.monotonic()
        t0 = time.monotonic()
        r = one(query, sqls[i])
        if names:
            if s:
                s["running"].pop(names[i], None)
            say(f"{tag}{names[i]}: " + (f"failed: {line(r)}" if isinstance(r, Exception) else f"{len(r):,} rows in {took(t0)}"))
        elif what:
            with lock:
                done[0] += 1
                k = done[0]
            if isinstance(r, Exception) and (isinstance(r, TimeoutError) or timed_out(r)):
                say(f"{what}: {line(r)}")
            if k % step == 0 or k == len(sqls):
                say(f"{what}: {k:,} of {len(sqls):,}")
        return r
    if what and not names and sqls:
        say(f"{what}: {len(sqls):,} statements, {min(n, len(sqls))} at a time")
    if len(sqls) < 2 or n < 2:
        return [run(i) for i in range(len(sqls))]
    sink, ids = _sink.get(), itertools.count(1)

    def start():  # a new thread has its own context: the caller's progress sink, and its worker number
        _sink.set(sink)
        _worker.n = next(ids)
    with ThreadPoolExecutor(min(n, len(sqls)), initializer=start) as pool:
        return list(pool.map(run, range(len(sqls))))


def held_db_roles(grants):
    """Database roles granted in these GRANT rows (USAGE on DATABASE_ROLE)."""
    return [g["OBJECT_NAME"] for g in grants if g["GRANTED_ON"] == "DATABASE_ROLE" and g["PRIVILEGE"] == "USAGE"]


def week(cols, fn, args=""):
    """SELECT cols over an INFORMATION_SCHEMA query history function's whole reach (167 h: 7 days is refused) in 7
    windows of one statement: each call stops at 10,000 queries, which a busy account fills in hours."""
    hours = [167, 144, 120, 96, 72, 48, 24, 0]
    at = lambda h: f"DATEADD(HOUR, -{h}, CURRENT_TIMESTAMP())" if h else "CURRENT_TIMESTAMP()"  # noqa: E731
    return " UNION ALL ".join(f"SELECT {cols} FROM TABLE({fn}({args}END_TIME_RANGE_START => {at(a)}, "
                                 f"END_TIME_RANGE_END => {at(b)}, RESULT_LIMIT => 10000))" for a, b in zip(hours, hours[1:]))


def info_schema(query, dbs, sql):
    """sql(db) on the first database whose INFORMATION_SCHEMA works; the first error if none does."""
    err = None
    for d in dbs[:5]:
        try:
            return query(sql(ident(d)))
        except Exception as e:
            err = err or e
    raise err


def mine(query, db):
    """The logged-in user's own access, live, with their own rights. Writes nothing (no tables, no temp tables).
    query(sql) -> list of dicts; db: a database whose INFORMATION_SCHEMA the user can read
    (None: the current one, else one the user's roles can use)."""
    t0 = time.monotonic()
    say("Reading your roles…")
    src, notes, grants, skipped = {}, {}, [], []
    try:  # every granted role counts, as with DEFAULT_SECONDARY_ROLES = ('ALL'); a policy may refuse it
        query("USE SECONDARY ROLES ALL")
    except Exception as e:
        notes["secondary_roles"] = f"USE SECONDARY ROLES ALL: {line(e)}"
    c = (query("SELECT CURRENT_USER() AS U, CURRENT_DATABASE() AS D, CURRENT_AVAILABLE_ROLES() AS R") or [{}])[0]
    try:  # roles: granted + inherited, always readable
        v = json.loads(c.get("R") or "[]")
    except (TypeError, ValueError):
        v = None
    roles = [r for r in v if r and isinstance(r, str)] if isinstance(v, list) else []
    if not isinstance(v, list):
        notes["roles"] = f"CURRENT_AVAILABLE_ROLES() gave no role list: {line(c.get('R'))}"
    me, db = c.get("U") or "", db or c.get("D")
    if not me:
        notes["user"] = "CURRENT_USER() gave no user: nothing to read"
    who, agg = me.replace("'", "''"), """
            SELECT 'ROLE' AS KIND, ROLE_NAME AS NAME, COUNT(*) AS QUERIES, MAX(START_TIME) AS LAST_USED FROM Q WHERE ROLE_NAME IS NOT NULL GROUP BY 2
            UNION ALL
            SELECT 'WAREHOUSE', WAREHOUSE_NAME, COUNT(*), MAX(START_TIME) FROM Q WHERE WAREHOUSE_NAME IS NOT NULL GROUP BY 2"""
    # ACCOUNT_USAGE first (one statement each, last login included), SHOW per role only when it can't be read
    names = ", ".join("'" + r.replace("'", "''") + "'" for r in roles) or "''"
    au_g, au_ur, au_u = each(query, [
        f"""SELECT GRANTEE_NAME AS GRANTEE_ROLE, PRIVILEGE, GRANTED_ON,
                   CASE WHEN GRANTED_ON = 'DATABASE' THEN NAME WHEN GRANTED_ON = 'SCHEMA' THEN TABLE_CATALOG || '.' || NAME
                        ELSE ARRAY_TO_STRING(ARRAY_CONSTRUCT_COMPACT(TABLE_CATALOG, TABLE_SCHEMA, NAME), '.') END AS OBJECT_NAME,
                   FALSE AS IS_FUTURE
            FROM {AU}.GRANTS_TO_ROLES WHERE DELETED_ON IS NULL AND GRANTED_TO = 'ROLE' AND GRANTEE_NAME IN ({names})""",
        f"SELECT ROLE FROM {AU}.GRANTS_TO_USERS WHERE DELETED_ON IS NULL AND GRANTEE_NAME = '{who}'",
        f"""SELECT J:TYPE::STRING AS TYPE, TRY_TO_BOOLEAN(J:DISABLED::STRING) AS DISABLED, J:DEFAULT_ROLE::STRING AS DEFAULT_ROLE,
                   COALESCE(J:DEFAULT_SECONDARY_ROLES, J:DEFAULT_SECONDARY_ROLE)::STRING AS DEFAULT_SECONDARY_ROLES,
                   J:DEFAULT_WAREHOUSE::STRING AS DEFAULT_WAREHOUSE, J:DEFAULT_NAMESPACE::STRING AS DEFAULT_NAMESPACE,
                   TRY_TO_TIMESTAMP_LTZ(J:LAST_SUCCESS_LOGIN::STRING) AS LAST_SUCCESS_LOGIN
            FROM (SELECT OBJECT_CONSTRUCT(*) AS J FROM {AU}.USERS WHERE DELETED_ON IS NULL AND NAME = '{who}')"""],
        what="ACCOUNT_USAGE: your grants, roles and user")
    bad = next((r for r in (au_g, au_ur, au_u) if isinstance(r, Exception) and lost(r)), None)
    if bad:  # no warehouse or no session: stop, not hundreds of SHOWs
        raise bad
    show = roles if isinstance(au_g, Exception) else []  # also empty when there are no roles: au_g says which
    # one wave: the role SHOWs (when needed) plus the user's own reads (ACCOUNT_USAGE usage: 30 days)
    wave = each(query, [f"SHOW GRANTS TO ROLE {ident(r)}" for r in show] + [
        f"SHOW GRANTS TO USER {ident(me)}", f"DESC USER {ident(me)}",
        f"""WITH Q AS (SELECT ROLE_NAME, WAREHOUSE_NAME, START_TIME FROM {AU}.QUERY_HISTORY
                WHERE USER_NAME = '{who}' AND START_TIME >= DATEADD(DAY, -30, CURRENT_TIMESTAMP()))""" + agg],
        what=f"SHOW GRANTS TO ROLE ({len(show)} roles), your user and usage")
    shown, desc, au_use = wave[len(show):]

    def take(r):
        if isinstance(r, Exception):
            raise r
        return r

    def grant(r, x):  # a SHOW GRANTS row; one without a name is left out by build() with a note
        return dict(GRANTEE_ROLE=r, PRIVILEGE=x.get("privilege"), GRANTED_ON=x.get("granted_on"),
                    OBJECT_NAME=(x.get("name") or "").replace('"', ""), IS_FUTURE=False)

    if isinstance(au_g, Exception):
        notes["grants_source"] = f"{AU}.GRANTS_TO_ROLES: {line(au_g)}; SHOW GRANTS TO ROLE instead"
    else:
        grants = [dict(x) for x in au_g]
    for r, got in zip(show, wave[:len(show)]):
        if isinstance(got, Exception):
            skipped.append(f"{r} ({line(got)})")
        else:
            grants += [grant(r, x) for x in got]
    todo, seen, bad = held_db_roles(grants), set(), []  # database roles: their own SHOW, recursively, a wave at a time
    while todo:
        wave = sorted(set(todo) - seen)
        seen |= set(wave)
        todo = []
        for r, got in zip(wave, each(query, [f"SHOW GRANTS TO DATABASE ROLE {db_ident(r)}" for r in wave],
                                     what="SHOW GRANTS TO DATABASE ROLE")):
            if isinstance(got, Exception):
                bad.append(f"{r} ({line(got)})")
                continue
            got = [grant(r, x) for x in got]
            grants += got
            todo += held_db_roles(got)
    if bad:
        notes["database_roles"] = (f"{len(bad)} database roles not readable, held but their grants unknown: "
                                   + " | ".join(bad[:10]))
    src["grants"] = "SHOW GRANTS TO ROLE" if isinstance(au_g, Exception) else "ACCOUNT_USAGE"
    # objects the grant reads miss (Streamlit apps, notebooks, ...): the inventory's kinds with no ACCOUNT_USAGE view,
    # by SHOW, those your roles own
    steps = [(name, kind, s) for name, _, sql, _, show in inventory_sql() if sql is None for s, kind in show]
    bad, have, apps = [], set(roles) | {g["GRANTEE_ROLE"] for g in grants}, set()
    seen = inventory_seen((g.get("OBJECT_NAME"), g.get("GRANTED_ON"), g.get("PRIVILEGE")) for g in grants)
    for (name, kind, _), got in zip(steps, each(query, [x[2] for x in steps], what="Object inventory")):
        if isinstance(got, Exception):
            bad.append(f"{name}: {line(got)}")
            continue
        own = inventory_rows(seen, kind, [{c.lower(): v for c, v in x.items()} for x in got])
        grants += [dict(GRANTEE_ROLE=who, PRIVILEGE="OWNERSHIP", GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=False)
                   for who, k, o in own if who in have]
        apps |= {o for _, k, o in own if k == "STREAMLIT"}  # those your roles do not own too: they may open them
    src["objects"] = "SHOW" if len(bad) < len(steps) else "UNAVAILABLE"
    if bad:
        notes["objects"] = f"{len(bad)} of {len(steps)} reads failed: " + " | ".join(bad[:20])
    on_app = [(g["GRANTEE_ROLE"], g["PRIVILEGE"], g["OBJECT_NAME"]) for g in grants if g["GRANTED_ON"] == "STREAMLIT"]
    more, src["app_grants"], why = app_grants(
        apps | {x[2] for x in on_app}, on_app,
        lambda s: [r if isinstance(r, Exception) else [{c.lower(): v for c, v in x.items()} for x in r]
                   for r in each(query, s, what="SHOW GRANTS ON STREAMLIT")], line)
    grants += [dict(GRANTEE_ROLE=who, PRIVILEGE=pv, GRANTED_ON="STREAMLIT", OBJECT_NAME=o, IS_FUTURE=False)
               for who, pv, o, _, _ in more if who in have or who == "PUBLIC"]
    if why:
        notes["app_grants"] = why
    # SNOWFLAKE last: without IMPORTED PRIVILEGES the user can't even see it, any usable database works
    dbs = list(dict.fromkeys(([db] if db else []) + [g["OBJECT_NAME"] for g in grants if g["GRANTED_ON"] == "DATABASE"]
                             + ["SNOWFLAKE"]))
    try:  # role links of the user's roles, and the roles granted to the user: no privileges needed
        applicable = info_schema(query, dbs, lambda d: f"SELECT GRANTEE, ROLE_NAME FROM {d}.INFORMATION_SCHEMA.APPLICABLE_ROLES")
    except Exception as e:
        applicable, notes["applicable_roles"] = [], line(e)
    if skipped:
        bad = {s.split(" (")[0] for s in skipped}
        grants += [dict(GRANTEE_ROLE=x.get("GRANTEE"), PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=x.get("ROLE_NAME"),
                        IS_FUTURE=False) for x in applicable if x.get("GRANTEE") in bad]
        notes["grants"] = f"{len(skipped)} roles not readable, their links from APPLICABLE_ROLES: " + " | ".join(skipped[:10])
    try:
        if not isinstance(au_ur, Exception) and au_ur:
            direct, src["user_roles"] = [x["ROLE"] for x in au_ur if x.get("ROLE")], "ACCOUNT_USAGE"
        else:
            direct = [x["role"] for x in take(shown) if x.get("role")]
            src["user_roles"] = "SHOW GRANTS TO USER"
    except Exception as e:
        direct = [x.get("ROLE_NAME") for x in applicable if x.get("GRANTEE") == me]
        src["user_roles"] = "APPLICABLE_ROLES"
        if not direct:  # last resort: the available roles no other available role holds
            held = {g["OBJECT_NAME"] for g in grants if g["GRANTED_ON"] == "ROLE" and g["PRIVILEGE"] == "USAGE"}
            direct, src["user_roles"] = [r for r in roles if r not in held], "CURRENT_AVAILABLE_ROLES"
        notes["user_roles"] = f"SHOW GRANTS TO USER: {line(e)}"
    if not isinstance(au_u, Exception) and au_u:  # ACCOUNT_USAGE has the last login, DESC USER does not
        user, src["users"] = dict(au_u[0]), "ACCOUNT_USAGE"
    else:
        try:
            p = {x["property"]: x["value"] for x in take(desc)}
            user = {k: None if p.get(k) in ("null", "", None) else p.get(k)
                    for k in ("TYPE", "DEFAULT_ROLE", "DEFAULT_SECONDARY_ROLES", "DEFAULT_WAREHOUSE", "DEFAULT_NAMESPACE")}
            user |= dict(DISABLED=str(p.get("DISABLED")).lower() == "true", LAST_SUCCESS_LOGIN=None,
                         LOGIN_UNKNOWN=True)  # DESC USER has no last login: unknown, not "never"
            src["users"] = "DESC USER"
        except Exception as e:
            user, notes["users"] = {}, f"DESC USER: {line(e)}"
    try:  # ACCOUNT_USAGE first (30 days, needs IMPORTED PRIVILEGES), else INFORMATION_SCHEMA (7 days, own queries)
        usage = take(au_use)
        src["usage"] = "ACCOUNT_USAGE"
    except Exception as au:
        try:
            usage = info_schema(query, dbs, lambda d: "WITH Q AS (" + week(
                "ROLE_NAME, WAREHOUSE_NAME, START_TIME", f"{d}.INFORMATION_SCHEMA.QUERY_HISTORY_BY_USER", f"USER_NAME => '{who}', ")
                + ")" + agg)
            src["usage"] = "INFORMATION_SCHEMA"
        except Exception as e:
            usage, src["usage"] = [], "UNAVAILABLE"
            notes["usage"] = f"{AU}.QUERY_HISTORY: {line(au)}; INFORMATION_SCHEMA.QUERY_HISTORY_BY_USER: {line(e)}"
    src["tags"] = src["policies"] = "UNAVAILABLE"
    notes["tags"] = "sensitivity needs the governance views of the shared snapshot"
    run = dict(RUN_ID="live", FINISHED_AT="now", SOURCES=src, NOTES=notes)
    say(f"done in {took(t0)}")
    return dict(run=run, GRANT=grants, USER_ROLE=[dict(USER_NAME=me, ROLE_NAME=r) for r in direct],
                USER=[dict(USER_NAME=me) | user], USAGE=[dict(USER_NAME=me) | u for u in usage], TAG=[], POLICY=[],
                STREAM=[])


AU = "SNOWFLAKE.ACCOUNT_USAGE"
READS = dict(GRANT="GRANTS_TO_ROLES", USER_ROLE="GRANTS_TO_USERS", USER="USERS", USAGE="QUERY_HISTORY usage",
             TAG="TAG_REFERENCES", POLICY="POLICY_REFERENCES", OBJECT_USE="ACCESS_HISTORY object use",
             ACTIVITY="ACCESS_HISTORY activity",
             HISTORY="ACCESS_HISTORY object use + activity", LINEAGE="ACCESS_HISTORY column lineage",
             OBJECT_USE_HEAD="ACCESS_HISTORY object use, older weeks", ACTIVITY_HEAD="ACCESS_HISTORY activity, older days",
             LINEAGE_HEAD="ACCESS_HISTORY column lineage, older days")  # live()'s heavy reads, as the progress lines name them
USE_COLS = ("USER_NAME", "OBJECT_NAME", "WEEK", "ACTION", "QUERIES", "LAST_USED")  # use_sql's columns
ACT_COLS = ("DAY", "USER_NAME", "ROLE_NAME", "CLIENT", "OBJECT_NAME", "ACTION", "QUERY_TYPE", "QUERIES", "LAST_USED",
            "HOURS", "APP", "SOURCE", "WAREHOUSE_NAME", "ROWS_INSERTED", "ROWS_UPDATED", "ROWS_DELETED", "SECONDS",
            "OPERATION", "RUN_BY", "RUN_KIND", "RUN_TASK", "LAST_SESSION_ID")  # activity_sql's columns
TAG_FALLBACK_MAX = 300  # tables/views read per object (SHOW_THREADS at a time) when the ACCOUNT_USAGE views are not readable


STREAMS_SQL = f"""SELECT STREAM_CATALOG || '.' || STREAM_SCHEMA || '.' || STREAM_NAME AS STREAM, TABLE_NAME, SOURCE_TYPE
    FROM {AU}.STREAMS WHERE DELETED IS NULL"""
# what each view, dynamic table, stream, ... is built from (no SHOW for it; up to 3 hours behind); the same text in
# SP_ACCESS_SNAPSHOT (sql/1_setup.sql)
# every table's and view's columns, one row per object, the names in their order joined by CHR(31) (no name holds it):
# the Column lineage page lists every column, not only those with a hop; the same text in SP_ACCESS_SNAPSHOT. The
# separator is the character itself: Snowflake's LISTAGG takes only a constant, not CHR(31)
COLS_SQL = f"""SELECT TABLE_CATALOG || '.' || TABLE_SCHEMA || '.' || TABLE_NAME AS OBJECT_NAME,
    LISTAGG(COLUMN_NAME, '\x1f') WITHIN GROUP (ORDER BY ORDINAL_POSITION) AS COLUMN_LIST
    FROM {AU}.COLUMNS WHERE DELETED IS NULL GROUP BY 1"""
DEPS_SQL = f"""SELECT DISTINCT REFERENCING_DATABASE || '.' || REFERENCING_SCHEMA || '.' || REFERENCING_OBJECT_NAME AS OBJECT_NAME,
    REFERENCING_OBJECT_DOMAIN AS OBJECT_TYPE,
    REFERENCED_DATABASE || '.' || REFERENCED_SCHEMA || '.' || REFERENCED_OBJECT_NAME AS REFERENCED_NAME,
    REFERENCED_OBJECT_DOMAIN AS REFERENCED_TYPE, DEPENDENCY_TYPE
    FROM {AU}.OBJECT_DEPENDENCIES"""


def inventory_sql():
    """The object inventory: every object the account lists, also those with no grant row (a Streamlit app or notebook
    GRANTS_TO_ROLES does not list). (step, kind, sql, info, show), read level by level by inventory_read(), so a refused
    read loses only its own kind; kind None: the row's KIND. sql: the ACCOUNT_USAGE view (DELETED IS NULL; None: none
    exists), info: the same columns from one database's INFORMATION_SCHEMA ({db} its quoted name; None: no view there;
    the DATABASES one lists every database), show: [(SHOW ... IN ACCOUNT, kind)] (only what the role can see; empty: no
    SHOW names the owner). Each read gives DATABASE_NAME, SCHEMA_NAME, NAME, OWNER, OWNER_ROLE_TYPE, as SHOW does (NULL
    where INFORMATION_SCHEMA has no OWNER_ROLE_TYPE: read as a role). Kinds as GRANTS_TO_ROLES names them (underscores).
    The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql). to verify: GRANTED_ON of hybrid and Iceberg
    tables (an object already granted keeps its kind); owner and owner_role_type in SHOW SEQUENCES / TASKS / TAGS /
    MASKING POLICIES / ROW ACCESS POLICIES / STREAMS / DATABASES."""
    def au(view, pre, name=None, owner=None, more="", where=""):  # a view with <pre>_CATALOG, _SCHEMA, _NAME, _OWNER
        return f"""SELECT {pre}_CATALOG AS DATABASE_NAME, {pre}_SCHEMA AS SCHEMA_NAME, {name or pre + '_NAME'} AS NAME,
                   {owner or pre + '_OWNER'} AS OWNER, OWNER_ROLE_TYPE{more}
            FROM {AU}.{view} WHERE DELETED IS NULL{where}"""

    def info(view, pre, name=None, typed=False, more="", where=""):  # the same from {db}.INFORMATION_SCHEMA.<view>
        return f"""SELECT {pre}_CATALOG AS DATABASE_NAME, {pre}_SCHEMA AS SCHEMA_NAME, {name or pre + '_NAME'} AS NAME,
                   {pre}_OWNER AS OWNER, {'' if typed else 'NULL AS '}OWNER_ROLE_TYPE{more}
            FROM {{db}}.INFORMATION_SCHEMA.{view} WHERE {pre}_SCHEMA <> 'INFORMATION_SCHEMA'{where}"""
    kind = """,
                   CASE WHEN IS_DYNAMIC = 'YES' THEN 'DYNAMIC_TABLE' WHEN IS_ICEBERG = 'YES' THEN 'ICEBERG_TABLE'
                        WHEN IS_HYBRID = 'YES' THEN 'HYBRID_TABLE' WHEN TABLE_TYPE = 'BASE TABLE' THEN 'TABLE'
                        ELSE REPLACE(TABLE_TYPE, ' ', '_') END AS KIND"""
    fn, pr = "FUNCTION_NAME || ARGUMENT_SIGNATURE", "PROCEDURE_NAME || ARGUMENT_SIGNATURE"
    return [  # DATABASES first: database_list reads it, the other kinds per database it names
        ("DATABASES", "DATABASE", f"""SELECT NULL AS DATABASE_NAME, NULL AS SCHEMA_NAME, DATABASE_NAME AS NAME,
                   DATABASE_OWNER AS OWNER, OWNER_ROLE_TYPE, TYPE FROM {AU}.DATABASES WHERE DELETED IS NULL""",
         """SELECT NULL AS DATABASE_NAME, NULL AS SCHEMA_NAME, DATABASE_NAME AS NAME, DATABASE_OWNER AS OWNER,
                   OWNER_ROLE_TYPE, TYPE FROM {db}.INFORMATION_SCHEMA.DATABASES""", [("SHOW DATABASES", "DATABASE")]),
        ("SCHEMATA", "SCHEMA", f"""SELECT CATALOG_NAME AS DATABASE_NAME, NULL AS SCHEMA_NAME, SCHEMA_NAME AS NAME,
                   SCHEMA_OWNER AS OWNER, OWNER_ROLE_TYPE FROM {AU}.SCHEMATA
            WHERE DELETED IS NULL AND SCHEMA_NAME <> 'INFORMATION_SCHEMA'""",
         """SELECT CATALOG_NAME AS DATABASE_NAME, NULL AS SCHEMA_NAME, SCHEMA_NAME AS NAME, SCHEMA_OWNER AS OWNER,
                   NULL AS OWNER_ROLE_TYPE FROM {db}.INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME <> 'INFORMATION_SCHEMA'""",
         [("SHOW SCHEMAS IN ACCOUNT", "SCHEMA")]),
        # views too; a temporary table lives only in its session
        ("TABLES", None, au("TABLES", "TABLE", more=kind, where=" AND TABLE_TYPE <> 'TEMPORARY TABLE'"),
         info("TABLES", "TABLE", more=kind, where=" AND TABLE_TYPE <> 'TEMPORARY TABLE'"),
         [("SHOW TABLES IN ACCOUNT", "TABLE"), ("SHOW VIEWS IN ACCOUNT", "VIEW")]),
        ("FUNCTIONS", "FUNCTION", au("FUNCTIONS", "FUNCTION", fn), info("FUNCTIONS", "FUNCTION", fn), []),
        ("PROCEDURES", "PROCEDURE", au("PROCEDURES", "PROCEDURE", pr), info("PROCEDURES", "PROCEDURE", pr, True), []),
        ("STAGES", "STAGE", au("STAGES", "STAGE"), info("STAGES", "STAGE"), [("SHOW STAGES IN ACCOUNT", "STAGE")]),
        ("PIPES", "PIPE", au("PIPES", "PIPE"), info("PIPES", "PIPE"), [("SHOW PIPES IN ACCOUNT", "PIPE")]),
        ("SEQUENCES", "SEQUENCE", au("SEQUENCES", "SEQUENCE"), info("SEQUENCES", "SEQUENCE"),
         [("SHOW SEQUENCES IN ACCOUNT", "SEQUENCE")]),
        ("FILE_FORMATS", "FILE_FORMAT", au("FILE_FORMATS", "FILE_FORMAT"), info("FILE_FORMATS", "FILE_FORMAT"),
         [("SHOW FILE FORMATS IN ACCOUNT", "FILE_FORMAT")]),
        ("STREAMS", "STREAM", au("STREAMS", "STREAM", owner="OWNER"), None, [("SHOW STREAMS IN ACCOUNT", "STREAM")]),
        ("TASKS", "TASK", f"""SELECT TASK_DATABASE AS DATABASE_NAME, TASK_SCHEMA AS SCHEMA_NAME, TASK_NAME AS NAME,
                   TASK_OWNER AS OWNER, OWNER_ROLE_TYPE FROM {AU}.TASKS WHERE DELETED IS NULL""", None,
         [("SHOW TASKS IN ACCOUNT", "TASK")]),
        ("TAGS", "TAG", f"""SELECT TAG_DATABASE AS DATABASE_NAME, TAG_SCHEMA AS SCHEMA_NAME, TAG_NAME AS NAME,
                   TAG_OWNER AS OWNER, OWNER_ROLE_TYPE FROM {AU}.TAGS WHERE DELETED IS NULL""", None,
         [("SHOW TAGS IN ACCOUNT", "TAG")]),
        ("MASKING_POLICIES", "MASKING_POLICY", au("MASKING_POLICIES", "POLICY"), None,
         [("SHOW MASKING POLICIES IN ACCOUNT", "MASKING_POLICY")]),
        ("ROW_ACCESS_POLICIES", "ROW_ACCESS_POLICY", au("ROW_ACCESS_POLICIES", "POLICY"), None,
         [("SHOW ROW ACCESS POLICIES IN ACCOUNT", "ROW_ACCESS_POLICY")]),
        ("INTEGRATIONS", "INTEGRATION", f"""SELECT NULL AS DATABASE_NAME, NULL AS SCHEMA_NAME, NAME, OWNER, OWNER_ROLE_TYPE
            FROM {AU}.INTEGRATIONS WHERE DELETED IS NULL""", None, []),
        ("COMPUTE_POOLS", "COMPUTE_POOL", f"""SELECT NULL AS DATABASE_NAME, NULL AS SCHEMA_NAME, NAME, OWNER, OWNER_ROLE_TYPE
            FROM {AU}.COMPUTE_POOLS WHERE DELETED IS NULL""", None, [("SHOW COMPUTE POOLS", "COMPUTE_POOL")]),
        ("STREAMLITS", "STREAMLIT", None, None, [("SHOW STREAMLITS IN ACCOUNT", "STREAMLIT")]),
        ("NOTEBOOKS", "NOTEBOOK", None, None, [("SHOW NOTEBOOKS IN ACCOUNT", "NOTEBOOK")]),
        ("ALERTS", "ALERT", None, None, [("SHOW ALERTS IN ACCOUNT", "ALERT")]),
        ("WAREHOUSES", "WAREHOUSE", None, None, [("SHOW WAREHOUSES", "WAREHOUSE")])]


def inventory_seen(grants):
    """{object name before "(": [kind, owned]} of the grant rows read, (OBJECT_NAME, GRANTED_ON, PRIVILEGE) each; a
    function's grant name carries its argument types and return type, the inventory's its argument names."""
    seen = {}
    for o, k, pv in grants:
        if isinstance(o, str) and o and k not in ("ROLE", "DATABASE_ROLE", "ACCOUNT"):
            got = seen.setdefault(o.split("(", 1)[0], [k, False])
            got[1] = got[1] or pv == "OWNERSHIP"
    return seen


def inventory_rows(seen, kind, found):
    """(owner, kind, object) for each object of one inventory read (found: rows with lower-case keys) whose ownership
    the grant read lacks: one OWNERSHIP grant row each, so an object with no grant row is listed too. Named like the
    grant rows (DB, DB.SCHEMA, DB.SCHEMA.NAME, unquoted); an object already granted keeps its kind, so kinds and counts
    merge. Owner: the role, a database role as DB.ROLE, None when no role owns it (an application) or the read does
    not say: listed with no holder. seen (inventory_seen) is updated, so a later read adds no duplicate."""
    out = []
    for x in found:
        db, sc, n = ((x.get(c) or "").replace('"', "") for c in ("database_name", "schema_name", "name"))
        k = kind or x.get("kind")
        if not n or not k or "INFORMATION_SCHEMA" in (sc, n):  # SHOW SCHEMAS / VIEWS IN ACCOUNT list it too
            continue
        name = ".".join(p for p in (db, sc, n) if p)
        got = seen.get(name.split("(", 1)[0])
        if got and got[1]:
            continue
        who, typ = x.get("owner") or None, str(x.get("owner_role_type") or "ROLE").upper()
        if typ == "DATABASE_ROLE" and who and not who.startswith(db + "."):
            who = f"{db}.{who}"
        out.append((who if typ in ("ROLE", "DATABASE_ROLE") else None, got[0] if got else k, name))
        seen[name.split("(", 1)[0]] = [out[-1][1], True]
    return out


def app_grants(apps, have, many, text):
    """Grants on Streamlit apps, which GRANTS_TO_ROLES may not list: SHOW GRANTS ON STREAMLIT per app (DB.SCHEMA.NAME).
    have: the (grantee, privilege, object) already read; an app whose owner is read keeps it. many, text: as
    database_list. A refused app is noted and skipped; a grant to anything but a role (a user, an application) is
    counted per app in the note, no row holds it. -> ([(grantee, privilege, object, grant option, granted by)], source,
    note). The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql). to verify: granted_to's values."""
    apps, have, out, bad, other = sorted({o for o in apps if o and o.count(".") >= 2}), set(have), [], [], {}
    owned = {o for who, pv, o in have if who and pv == "OWNERSHIP"}
    got = many(["SHOW GRANTS ON STREAMLIT " + app_ref(o) for o in apps])
    for o, r in zip(apps, got):
        if isinstance(r, Exception):
            bad.append(f"{o}: {text(r)}")
            continue
        for x in r:
            typ = str(x.get("granted_to") or "ROLE").upper().replace("_", " ")
            who, pv, db = (x.get("grantee_name") or "").replace('"', ""), x.get("privilege"), o.split(".")[0]
            if typ not in ("ROLE", "ACCOUNT ROLE", "DATABASE ROLE"):
                other[(o, typ)] = other.get((o, typ), 0) + 1
                continue
            if typ == "DATABASE ROLE" and who and not who.startswith(db + "."):
                who = f"{db}.{who}"
            if who and pv and (who, pv, o) not in have and not (pv == "OWNERSHIP" and o in owned):
                have.add((who, pv, o))
                out.append((who, pv, o, str(x.get("grant_option")).lower() == "true", x.get("granted_by")))
    note = [f"{len(bad)} of {len(apps)} apps unread: " + " | ".join(bad[:20])] * bool(bad)
    note += ["grants not to a role, not shown: "
             + " | ".join(f"{o} to {k}: {n}" for (o, k), n in sorted(other.items()))] * bool(other)
    return out, "UNAVAILABLE" if apps and len(bad) == len(apps) else "SHOW", "; ".join(note) or None


def app_info(apps, many, text):
    """Where each Streamlit app (DB.SCHEMA.NAME) runs, from DESCRIBE STREAMLIT: its query warehouse, compute pool and
    runtime (container runtime: the app runs on the pool, its queries on the warehouse; warehouse runtime: no pool) and
    its source. many, text: as app_grants. A refused app is noted and skipped. -> ([dict(APP_NAME, QUERY_WAREHOUSE,
    COMPUTE_POOL, RUNTIME_NAME, SOURCE_LOCATION, MAIN_FILE)], source, note). The same text is in access.py and
    SP_ACCESS_SNAPSHOT (sql/1_setup.sql). to verify: the source columns of an app created FROM a stage or repository."""
    apps, out, bad = sorted({o for o in apps if o and o.count(".") >= 2}), [], []
    got = many(["DESCRIBE STREAMLIT " + app_ref(o) for o in apps])
    for o, r in zip(apps, got):
        if isinstance(r, Exception):
            bad.append(f"{o}: {text(r)}")
            continue
        x = r[0] if r else {}

        def v(*keys):  # the first column the app has a value in
            return next((str(x[k]) for k in keys if x.get(k) not in (None, "", "null")), None)
        def name(k):  # a warehouse or pool as the grants name it: SHOW may quote it
            return v(k) and v(k).replace('"', "")
        out.append(dict(APP_NAME=o, QUERY_WAREHOUSE=name("query_warehouse"), COMPUTE_POOL=name("compute_pool"),
                        RUNTIME_NAME=v("runtime_name"), MAIN_FILE=v("main_file"),
                        SOURCE_LOCATION=v("root_location", "default_version_source_location_uri", "live_version_location_uri")))
    note = f"{len(bad)} of {len(apps)} apps not described: " + " | ".join(bad[:20]) if bad else None
    return out, "UNAVAILABLE" if apps and len(bad) == len(apps) else "SHOW", note


def unseen(e):
    """A database or object this role cannot see ("does not exist or not authorized"): ACCOUNT_USAGE lists every
    database, SHOW and INFORMATION_SCHEMA only those the role sees, so such a read is skipped without a note."""
    return "does not exist or not authorized" in str(e)


def standard(x):  # a database of this account, not a share or application; no type said: standard
    return (x.get("type") or x.get("kind") or "STANDARD") == "STANDARD"


def database_list(many, home, au, text):
    """Every database, for the per-database reads: ACCOUNT_USAGE.DATABASES (au True: may be read, else why it is not; lags
    up to 3 h and lists databases this role may not see), else INFORMATION_SCHEMA.DATABASES from the first database of
    home that answers, else SHOW DATABASES. The inventory's DATABASES read (inventory_sql), so inventory_read takes its
    rows. many(sqls): rows (lower-case keys) or the exception of each, in order; text(e): an error as one line. ->
    (source, rows: name, owner, owner_role_type, type (SHOW: kind), why a lower level was used)."""
    top, why = inventory_sql()[0], [] if au is True else [au]
    if au is True:
        r = many([top[2]])[0]
        if isinstance(r, list):
            return "ACCOUNT_USAGE", r, None
        why.append(f"{AU}.DATABASES: {text(r)}")
    tried = many([top[3].format(db=ident(h)) for h in home[:5]])
    found = next((r for r in tried if isinstance(r, list)), None)
    if found is not None:
        return "INFORMATION_SCHEMA", found, "; ".join(why) or None
    why.append("INFORMATION_SCHEMA.DATABASES: " + (text(tried[0]) if tried else "no database to read it from"))
    r = many(["SHOW DATABASES"])[0]
    if isinstance(r, list):
        return "SHOW", r, "; ".join(why)
    return "UNAVAILABLE", [], "; ".join(why + [f"SHOW DATABASES: {text(r)}"])


def show_kind(x, k):  # SHOW TABLES names Iceberg and hybrid tables TABLE, SHOW VIEWS a materialized view VIEW
    flag = lambda c: str(x.get(c)).upper() in ("Y", "TRUE")  # noqa: E731
    return "ICEBERG_TABLE" if flag("is_iceberg") else "HYBRID_TABLE" if flag("is_hybrid") else (
        "MATERIALIZED_VIEW" if flag("is_materialized") else k)


def inventory_read(many, dbl, au, text):
    """The inventory (inventory_sql), level by level per kind: ACCOUNT_USAGE (au as in database_list), else
    INFORMATION_SCHEMA per database (where a view exists; not when the database list came from SHOW), else SHOW; one
    level per kind, the first that answers. Per database at most, every level one wave; about one query per kind and
    database at the INFORMATION_SCHEMA level. DATABASES: the rows of database_list (dbl), which also names the
    databases. many, text: as database_list. -> ([(step, kind, rows)], source, note): source the levels used
    ("ACCOUNT_USAGE + SHOW"), note why a lower level was used and which kinds no level read."""
    steps, (how, dbs, dwhy) = inventory_sql(), dbl
    first = [s for s in steps[1:] if s[2] and au is True]
    got = dict(zip([s[0] for s in first], many([s[2] for s in first])))
    out, used = [], {}
    why = {name: [] if au is True else [au] for name, *_ in steps}
    why["DATABASES"] = [dwhy] if dwhy else []
    if how != "UNAVAILABLE":
        out.append(("DATABASES", "DATABASE", dbs))
        used["DATABASES"] = how
    for name, kind, *_ in steps[1:]:
        r = got.get(name)
        if isinstance(r, list):
            out.append((name, kind, r))
            used[name] = "ACCOUNT_USAGE"
        elif r is not None:
            why[name].append(f"{AU}.{name}: {text(r)}")
    names = [x["name"] for x in dbs if x.get("name") and standard(x)]
    per = [s for s in steps if s[0] not in used and s[3]]
    if per and how in ("SHOW", "UNAVAILABLE"):  # INFORMATION_SCHEMA.DATABASES refused: no per-database tries
        for s in per:
            why[s[0]].append(f"INFORMATION_SCHEMA: skipped, database list from {how}")
        per = []
    res = many([s[3].format(db=ident(x)) for s in per for x in names])
    for i, (name, kind, *_) in enumerate(per):
        part = res[i * len(names):(i + 1) * len(names)]
        bad = [(x, r) for x, r in zip(names, part) if isinstance(r, Exception)]
        if any(isinstance(r, list) for r in part):  # a refused database skips only itself, one it cannot see silently
            out.append((name, kind, [x for r in part if isinstance(r, list) for x in r]))
            used[name] = "INFORMATION_SCHEMA"
            bad = [(x, r) for x, r in bad if not unseen(r)]
        if bad:
            why[name].append(f"INFORMATION_SCHEMA.{name} in {len(bad)} of {len(part)} databases: "
                             + " | ".join(f"{x}: {text(r)}" for x, r in bad[:5]))
    plan = [(name, sql, k) for name, _, _, _, show in steps if name not in used for sql, k in show]
    for (name, sql, k), r in zip(plan, many([p[1] for p in plan])):
        if isinstance(r, list):  # SHOW TABLES also lists this session's temporary tables
            out.append((name, None, [dict(x, kind=show_kind(x, k)) for x in r if x.get("kind") != "TEMPORARY"]))
            used[name] = "SHOW"
        else:
            why[name].append(f"{sql}: {text(r)}")
    lower = [f"{n}: {used[n]} ({'; '.join(why[n])})" for n in used if why[n]]
    unread = [f"{n}: " + ("; ".join(why[n]) or "no view or SHOW names its owner") for n, *_ in steps if n not in used]
    note = ([f"{len(unread)} of {len(steps)} kinds unread: " + " | ".join(unread[:20])] * bool(unread)
            + ["read with a fallback: " + " | ".join(lower[:20])] * bool(lower))
    return out, " + ".join(sorted(set(used.values()))) or "UNAVAILABLE", "; ".join(note) or None


def schema_list(many, dbl, au, text):
    """The standard databases of database_list (dbl; no shares or applications) and their schemas, for SHOW FUTURE GRANTS
    (future grants have no view): ACCOUNT_USAGE.SCHEMATA (au as in database_list; lags up to 2 h), else
    INFORMATION_SCHEMA.SCHEMATA per database (not when the database list came from SHOW), else SHOW SCHEMAS per
    database; a database this role cannot see is left out. many, text: as database_list. -> (source, {database: [schema]
    or the exception of its read}, why a lower level was used or why none worked)."""
    how, dbs, dwhy = dbl
    if how == "UNAVAILABLE":
        return "UNAVAILABLE", {}, dwhy
    names, why = [x["name"] for x in dbs if x.get("name") and standard(x)], [] if au is True else [au]
    if au is True:
        r = many([f"""SELECT CATALOG_NAME AS DB, SCHEMA_NAME AS SC FROM {AU}.SCHEMATA
            WHERE DELETED IS NULL AND SCHEMA_NAME <> 'INFORMATION_SCHEMA' ORDER BY 1, 2"""])[0]
        if isinstance(r, list):
            out = {x: [] for x in names}
            for x in r:
                if x.get("db") in out and x.get("sc"):
                    out[x["db"]].append(x["sc"])
            return "ACCOUNT_USAGE", out, None
        why.append(f"{AU}.SCHEMATA: {text(r)}")
    if how == "SHOW":
        why.append("INFORMATION_SCHEMA: skipped, database list from SHOW")
    levels = ((lambda x: f"SELECT SCHEMA_NAME AS NAME FROM {ident(x)}.INFORMATION_SCHEMA.SCHEMATA "
               "WHERE SCHEMA_NAME <> 'INFORMATION_SCHEMA'", "INFORMATION_SCHEMA.SCHEMATA", "INFORMATION_SCHEMA"),
              (lambda x: f"SHOW SCHEMAS IN DATABASE {ident(x)}", "SHOW SCHEMAS", "SHOW"))
    for sql, what, level in levels[how == "SHOW":]:  # INFORMATION_SCHEMA.DATABASES refused: no per-database tries
        got = many([sql(x) for x in names])
        if not names or any(isinstance(r, list) for r in got):  # a refused database skips only itself
            out = {x: r if isinstance(r, Exception) else [s["name"] for s in r if s.get("name") not in (None, "INFORMATION_SCHEMA")]
                   for x, r in zip(names, got) if not (isinstance(r, Exception) and unseen(r))}
            return level, out, "; ".join(why) or None
        why.append(f"{what}: {text(got[0])}")
    return "UNAVAILABLE", {}, "; ".join(why)

def live(query, old=None, old_use=None, old_lin=None, old_at=None, old_from=None, old_files=None, old_links=None):
    """The whole account, read now with the caller's role, kept in memory: what SP_ACCESS_SNAPSHOT('AUTO') writes to the
    tables ('DEEP' with DEEP), for accounts where procedures can't be created. ACCOUNT_USAGE where readable, else
    INFORMATION_SCHEMA, else SHOW (keep in step with sql/1_setup.sql). Writes nothing. query(sql) -> list of dicts; same
    dict as snapshot(). old / old_use / old_lin: ACTIVITY / OBJECT_USE / LINEAGE rows of an earlier read finished at
    old_at, so only the days / weeks they lack are read; old_from: that read's SOURCES, whose <step>_from says the first
    day each step covered (head_end), recorded again for this read; old_files: its FILES rows, the same per SOURCE
    (files_plan); old_links: its DEPENDENCY rows, whose stage -> external table links a read that is not deep keeps."""
    def rows(sql):  # lower-case keys: SHOW columns are lower case, views upper case
        return [{k.lower(): v for k, v in r.items()} for r in query(sql)]

    def many(sqls, what=None):  # rows of each sql, SHOW_THREADS at a time; a failed one gives its exception
        return [r if isinstance(r, Exception) else [{k.lower(): v for k, v in x.items()} for x in r]
                for r in each(query, sqls, what=what)]

    def clean(name):  # SHOW quotes names with special characters; ACCOUNT_USAGE does not
        return (name or "").replace('"', "")

    def blank(v):
        return None if v in ("", "null", None) else v

    t0 = time.monotonic()
    say("Connected: checking which ACCOUNT_USAGE views this role can read…")
    src, notes, d = {}, {}, {t: [] for t in TABLES + OPTIONAL}
    try:  # privileges of every granted role count (e.g. IMPORTED PRIVILEGES through another role); refused inside
        query("USE SECONDARY ROLES ALL")  # Streamlit in Snowflake (owner's rights): the owner role alone counts there
    except Exception:
        pass
    now = (query("SELECT CURRENT_TIMESTAMP() AS T") or [{}])[0].get("T") or datetime.now()
    try:  # a context function: an owner's-rights app (Streamlit in Snowflake) may need READ SESSION for it
        db = query("SELECT CURRENT_DATABASE() AS D")[0]["D"]
    except Exception:
        db = None

    step = [time.monotonic()]  # when the step now ending began: each note line says how long its step took

    def note(name, source, why):
        src[name] = source
        if why:
            notes[name] = why
        now = time.monotonic()
        say(f"{name}: {source}" + (f" ({why[:200]})" if why else "") + f" · {span(now - step[0])}")
        step[0] = now

    def usage_sql(q, secondary):  # roles, secondary roles and warehouses per user: grouped first, JSON parsed on the groups
        sql = f"""WITH Q AS (SELECT USER_NAME, ROLE_NAME, WAREHOUSE_NAME, SECONDARY_ROLE_STATS, COUNT(*) AS N, MAX(START_TIME) AS T
                FROM ({q}) GROUP BY 1, 2, 3, 4)
            SELECT USER_NAME, 'ROLE' AS KIND, ROLE_NAME AS NAME, SUM(N) AS QUERIES, MAX(T) AS LAST_USED
            FROM Q WHERE ROLE_NAME IS NOT NULL GROUP BY 1, 3
            UNION ALL
            SELECT USER_NAME, 'WAREHOUSE', WAREHOUSE_NAME, SUM(N), MAX(T) FROM Q WHERE WAREHOUSE_NAME IS NOT NULL GROUP BY 1, 3"""
        if secondary:  # SECONDARY_ROLE_STATS: JSON text, roleNames = comma-separated roles
            sql += """
            UNION ALL
            SELECT Q.USER_NAME, 'SECONDARY ROLE', TRIM(S.VALUE::STRING), SUM(Q.N), MAX(Q.T)
            FROM Q, LATERAL FLATTEN(SPLIT(TRY_PARSE_JSON(Q.SECONDARY_ROLE_STATS):roleNames::STRING, ',')) S
            WHERE TRIM(S.VALUE::STRING) <> '' GROUP BY 1, 3"""
        return sql

    # two waves instead of one statement after another: every probe at once, then every ACCOUNT_USAGE read that passed
    views = ("GRANTS_TO_ROLES", "GRANTS_TO_USERS", "USERS", "QUERY_HISTORY", "TAG_REFERENCES", "POLICY_REFERENCES",
             "DATABASES") + (
        "ACCESS_HISTORY", "SESSIONS", "TASK_HISTORY") * ACTIVITY_ON
    probes = each(query, [f"SELECT 1 FROM {AU}.{v} LIMIT 1" for v in views], what="ACCOUNT_USAGE views")
    bad = next((r for r in probes if isinstance(r, Exception) and lost(r)), None)
    if bad:  # no warehouse or no session: every probe fails, and SHOW would run thousands of statements for nothing
        raise bad
    # a probe that timed out is a busy warehouse, not a view this role can't read: the full read is tried
    unread = {v: None if not isinstance(r, Exception) or slow(r) else f"{AU}.{v} not readable: {line(r)}"
              for v, r in zip(views, probes)}
    for v in (v for v in views if unread[v]):  # why a SHOW fallback runs: in the load log, not only in the notes
        say(unread[v])
    if not ACTIVITY_ON:
        unread |= {"ACCESS_HISTORY": SKIP_ACTIVITY, "SESSIONS": SKIP_ACTIVITY, "TASK_HISTORY": SKIP_ACTIVITY}
    au = unread["DATABASES"] or True  # the object views: not read when the probe failed, the note says why
    sqls = {}
    if not (unread["GRANTS_TO_ROLES"] or unread["GRANTS_TO_USERS"]):  # NAME holds only the object's own name; DATABASE
        # rows may repeat it in TABLE_CATALOG; a database role grantee is a bare name: qualified with the database of what
        # it is granted, DB.ROLE
        sqls["GRANT"] = f"""SELECT IFF(GRANTED_TO = 'DATABASE_ROLE',
                       IFF(GRANTED_ON = 'DATABASE', NAME, TABLE_CATALOG) || '.' || GRANTEE_NAME, GRANTEE_NAME) AS GRANTEE_ROLE,
                   PRIVILEGE, IFF(GRANTED_ON LIKE '%ROLE', GRANTED_ON, REPLACE(GRANTED_ON, '_', ' ')) AS GRANTED_ON,
                   CASE WHEN GRANTED_ON = 'DATABASE' THEN NAME
                        WHEN GRANTED_ON = 'SCHEMA' THEN TABLE_CATALOG || '.' || NAME
                        ELSE ARRAY_TO_STRING(ARRAY_CONSTRUCT_COMPACT(TABLE_CATALOG, TABLE_SCHEMA, NAME), '.') END AS OBJECT_NAME,
                   FALSE AS IS_FUTURE, GRANT_OPTION, GRANTED_BY
            FROM {AU}.GRANTS_TO_ROLES WHERE DELETED_ON IS NULL AND GRANTED_TO IN ('ROLE', 'DATABASE_ROLE')"""
        sqls["USER_ROLE"] = f"""SELECT GRANTEE_NAME AS USER_NAME, ROLE AS ROLE_NAME, GRANTED_BY
            FROM {AU}.GRANTS_TO_USERS WHERE DELETED_ON IS NULL"""
    if not unread["USERS"]:  # OBJECT_CONSTRUCT(*): the secondary roles column name differs between Snowflake versions
        sqls["USER"] = f"""SELECT J:NAME::STRING AS USER_NAME, J:TYPE::STRING AS TYPE,
                   TRY_TO_BOOLEAN(J:DISABLED::STRING) AS DISABLED, J:DEFAULT_ROLE::STRING AS DEFAULT_ROLE,
                   COALESCE(J:DEFAULT_SECONDARY_ROLES, J:DEFAULT_SECONDARY_ROLE)::STRING AS DEFAULT_SECONDARY_ROLES,
                   J:DEFAULT_WAREHOUSE::STRING AS DEFAULT_WAREHOUSE, J:DEFAULT_NAMESPACE::STRING AS DEFAULT_NAMESPACE,
                   TRY_TO_TIMESTAMP_LTZ(J:LAST_SUCCESS_LOGIN::STRING) AS LAST_SUCCESS_LOGIN
            FROM (SELECT OBJECT_CONSTRUCT(*) AS J FROM {AU}.USERS WHERE DELETED_ON IS NULL)"""
    if not unread["QUERY_HISTORY"]:
        sqls["USAGE"] = usage_sql(f"""SELECT USER_NAME, ROLE_NAME, WAREHOUSE_NAME, SECONDARY_ROLE_STATS, START_TIME
                FROM {AU}.QUERY_HISTORY WHERE START_TIME >= DATEADD(DAY, -30, CURRENT_TIMESTAMP())""", True)
    is_usage = lambda x: usage_sql(week("USER_NAME, ROLE_NAME, WAREHOUSE_NAME, NULL AS SECONDARY_ROLE_STATS, START_TIME",
                                        f"{x}.INFORMATION_SCHEMA.QUERY_HISTORY"), False)  # noqa: E731  # after the wave
    if not unread["TAG_REFERENCES"]:
        sqls["TAG"] = f"""SELECT CASE DOMAIN WHEN 'DATABASE' THEN OBJECT_NAME
                                          WHEN 'SCHEMA' THEN OBJECT_DATABASE || '.' || OBJECT_NAME
                                          ELSE OBJECT_DATABASE || '.' || OBJECT_SCHEMA || '.' || OBJECT_NAME END AS OBJECT_NAME,
                       DOMAIN, IFF(DOMAIN = 'COLUMN', COLUMN_NAME, NULL) AS COLUMN_NAME,
                       TAG_DATABASE || '.' || TAG_SCHEMA || '.' || TAG_NAME AS TAG_NAME, TAG_VALUE, APPLY_METHOD
                FROM {AU}.TAG_REFERENCES WHERE OBJECT_DELETED IS NULL AND DOMAIN IN ('DATABASE', 'SCHEMA', 'TABLE', 'COLUMN')"""
    if not unread["POLICY_REFERENCES"]:
        sqls["POLICY"] = f"""SELECT R.POLICY_DB || '.' || R.POLICY_SCHEMA || '.' || R.POLICY_NAME AS POLICY_NAME,
                       R.POLICY_KIND, IFF(R.REF_ENTITY_DOMAIN = 'TAG', NULL,
                           R.REF_DATABASE_NAME || '.' || R.REF_SCHEMA_NAME || '.' || R.REF_ENTITY_NAME) AS OBJECT_NAME,
                       R.REF_COLUMN_NAME AS COLUMN_NAME, R.REF_ARG_COLUMN_NAMES::STRING AS ARG_COLUMNS,
                       IFF(R.REF_ENTITY_DOMAIN = 'TAG', R.REF_DATABASE_NAME || '.' || R.REF_SCHEMA_NAME || '.' || R.REF_ENTITY_NAME,
                           IFF(R.TAG_NAME IS NULL, NULL, R.TAG_DATABASE || '.' || R.TAG_SCHEMA || '.' || R.TAG_NAME)) AS TAG_NAME,
                       COALESCE(M.POLICY_BODY, A.POLICY_BODY) AS POLICY_BODY
                FROM {AU}.POLICY_REFERENCES R
                LEFT JOIN {AU}.MASKING_POLICIES M ON M.POLICY_ID = R.POLICY_ID AND M.DELETED IS NULL
                LEFT JOIN {AU}.ROW_ACCESS_POLICIES A ON A.POLICY_ID = R.POLICY_ID AND A.DELETED IS NULL
                WHERE R.POLICY_KIND IN ('MASKING_POLICY', 'ROW_ACCESS_POLICY')"""
    act = use = lin = None  # activity_start's / use_start's / lineage_start's error, if any: that step then fails alone
    lkeep = []  # the earlier read's LINEAGE rows still in the window: kept too when this read fails
    frm = old_from or {}  # the first day each step of the earlier read covered: a wider window reads its head too
    if not unread["ACCESS_HISTORY"]:  # Enterprise edition; only the weeks / days old_use / old lack are read
        try:
            reuse, ustart, ufirst, uhead = use_start(old_use, now, frm.get("object_use_from"))
            sqls["OBJECT_USE"] = use_sql(ustart.isoformat())
            if uhead:
                sqls["OBJECT_USE_HEAD"] = use_sql(ufirst.isoformat(), uhead.isoformat())
            say(f"ACCESS_HISTORY object use: keeping {len({x['WEEK'] for x in reuse})} weeks, reading from {ustart}"
                + (f" and {ufirst} to {uhead}" if uhead else ""))
        except Exception as e:
            use = e
        try:
            lkeep, lstart, lfirst, lhead = lineage_start(old_lin, now, old_at, frm.get("lineage_from"))
            sqls["LINEAGE"] = lineage_cols_sql(lstart.isoformat())
            if lhead:
                sqls["LINEAGE_HEAD"] = lineage_cols_sql(lfirst.isoformat(), lhead.isoformat())
        except Exception as e:
            lin = e
        try:
            keep, start, afirst, ahead = activity_start(old, now, old_at, frm.get("activity_from"))
            sqls["ACTIVITY"] = activity_sql(start.isoformat(), unread["SESSIONS"] is None, None, unread["TASK_HISTORY"] is None)
            if ahead:
                sqls["ACTIVITY_HEAD"] = activity_sql(afirst.isoformat(), unread["SESSIONS"] is None, ahead.isoformat(),
                                                     unread["TASK_HISTORY"] is None)
            say(f"ACCESS_HISTORY activity: copying {len({x['DAY'] for x in keep})} days, "
                f"reading {(day(now) - start).days + 1}" + (f" and {(ahead - afirst).days} before them" if ahead else ""))
        except Exception as e:
            act = e
    alone = {}  # object use and activity read apart, if their shared read fails
    if "OBJECT_USE" in sqls and "ACTIVITY" in sqls:  # one ACCESS_HISTORY scan for both, split again below
        alone = {k: sqls.pop(k) for k in ("OBJECT_USE", "ACTIVITY")}
        sqls["HISTORY"] = history_sql(ustart.isoformat(), start.isoformat(), unread["SESSIONS"] is None,
                                      unread["TASK_HISTORY"] is None)
    say(f"Reading {len(sqls)} ACCOUNT_USAGE views, {WORKERS} at a time")
    res = dict(zip(sqls, each(query, sqls.values(), WORKERS, [READS.get(k, k) for k in sqls])))
    if alone:
        h = res.pop("HISTORY")
        if isinstance(h, Exception) and (isinstance(h, TimeoutError) or timed_out(h)):  # apart: the same scan, the same limit
            res["OBJECT_USE"] = res["ACTIVITY"] = h
        elif isinstance(h, Exception):  # each step reads on its own, so one failing read fails only its own step
            say(f"ACCESS_HISTORY shared read failed ({line(h)}): reading object use and activity apart")
            res |= dict(zip(alone, each(query, alone.values(), WORKERS, [READS[k] for k in alone])))
        else:
            res["OBJECT_USE"], res["ACTIVITY"] = history_rows(h)

    dbl = []  # database_list, read once: the database roles, the schema list and the inventory share it

    def databases():
        if not dbl:  # INFORMATION_SCHEMA.DATABASES lists every database from any one: the current, a granted, SNOWFLAKE
            home = list(dict.fromkeys([x for x in [db] if x] + sorted(
                g["OBJECT_NAME"] for g in d["GRANT"] if g.get("GRANTED_ON") == "DATABASE"
                and isinstance(g.get("OBJECT_NAME"), str) and g["OBJECT_NAME"]) + ["SNOWFLAKE"]))
            dbl.append(database_list(lambda s: many(s, "Database list"), home, au, line))
        return dbl[0]

    def take(k):  # a wave-2 result; a failed read raises its error here, at the step it belongs to
        if isinstance(res[k], Exception):
            raise res[k]
        return res[k]

    why = unread["GRANTS_TO_ROLES"] or unread["GRANTS_TO_USERS"]
    if why is None:
        try:
            d["GRANT"], d["USER_ROLE"] = take("GRANT"), take("USER_ROLE")
            note("grants", "ACCOUNT_USAGE", None)
        except Exception as e:  # refused in full: SHOW, as when the probe fails; timed out: SHOW would be slower still
            if lost(e):
                raise
            if slow(e):
                note("grants", "UNAVAILABLE", f"{AU}.GRANTS_TO_ROLES / GRANTS_TO_USERS: {line(e)}")
            else:
                why = f"{AU}.GRANTS_TO_ROLES / GRANTS_TO_USERS: {line(e)}"
    if why is not None:
        skipped = []
        say("SHOW ROLES…")
        try:  # refused: no grants, the rest still loads and the note says why
            roles = [r["name"] for r in rows("SHOW ROLES") if r.get("name")]
        except Exception as e:
            roles = []
            skipped.append(f"SHOW ROLES: {line(e)}")
        got = many([f"SHOW GRANTS TO ROLE {ident(r)}" for r in roles] + [f"SHOW GRANTS OF ROLE {ident(r)}" for r in roles],
                   "SHOW GRANTS TO / OF ROLE")
        for role, to, of in zip(roles, got[:len(roles)], got[len(roles):]):
            bad = next((x for x in (to, of) if isinstance(x, Exception)), None)
            if bad:  # a role this role may not inspect: keep going, list it in the notes
                skipped.append(f"{role}: {line(bad)}")
                continue
            d["GRANT"] += [dict(GRANTEE_ROLE=role, PRIVILEGE=x.get("privilege"), GRANTED_ON=x.get("granted_on"),
                                OBJECT_NAME=clean(x.get("name")), IS_FUTURE=False,
                                GRANT_OPTION=str(x.get("grant_option")).lower() == "true", GRANTED_BY=x.get("granted_by"))
                           for x in to if x.get("granted_to") in ("ROLE", "ACCOUNT ROLE", None)]
            d["USER_ROLE"] += [dict(USER_NAME=x.get("grantee_name"), ROLE_NAME=role, GRANTED_BY=x.get("granted_by"))
                               for x in of if x.get("granted_to") == "USER"]
        how, found, dwhy = databases()  # none listed: no database roles here; the future grants below note it too
        dbs = [x["name"] for x in found if x.get("name") and standard(x)]
        if how == "UNAVAILABLE":
            skipped.append(f"database roles: {dwhy}")
        qs = []  # database roles: per database, their grants under DB.ROLE
        for name, got in zip(dbs, many([f"SHOW DATABASE ROLES IN DATABASE {ident(x)}" for x in dbs],
                                       "SHOW DATABASE ROLES")):
            if isinstance(got, Exception):
                if not unseen(got):
                    skipped.append(f"database roles in {name}: {line(got)}")
            else:
                qs += [(name, f"{name}.{clean(r.get('name'))}") for r in got if r.get("name")]
        for (name, q), got in zip(qs, many([f"SHOW GRANTS TO DATABASE ROLE {db_ident(q)}" for _, q in qs],
                                           "SHOW GRANTS TO DATABASE ROLE")):
            if isinstance(got, Exception):  # one unreadable database role skips only itself (as SP_ACCESS_SNAPSHOT)
                skipped.append(f"{q}: {line(got)}")
                continue
            d["GRANT"] += [dict(GRANTEE_ROLE=q, PRIVILEGE=g.get("privilege"), GRANTED_ON=g.get("granted_on"),
                                OBJECT_NAME=clean(g.get("name")), IS_FUTURE=False,
                                GRANT_OPTION=str(g.get("grant_option")).lower() == "true",
                                GRANTED_BY=g.get("granted_by")) for g in got]
        note("grants", "SHOW", why + (f"; {len(skipped)} roles skipped: " + " | ".join(skipped[:20]) if skipped else ""))
    note("user_roles", src["grants"], notes.get("grants"))

    skipped = []  # future grants: no view, SHOW FUTURE GRANTS per database and schema; shares and applications: not ours
    how, listed, why = schema_list(lambda s: many(s, "Schema list"), databases(), au, line)
    note("schemas", how, why)
    places, failed = [], set()
    for name, got in listed.items():
        if isinstance(got, Exception):
            skipped.append(f"{name}: {line(got)}")
            continue
        places += [(name, f"DATABASE {ident(name)}")] + [(name, f"SCHEMA {ident(name)}.{ident(s)}") for s in got]
    futures = many([f"SHOW FUTURE GRANTS IN {p}" for _, p in places], "SHOW FUTURE GRANTS")
    for (name, p), got in zip(places, futures):
        if isinstance(got, Exception):
            if name not in failed and not unseen(got):  # one note per database; one this role cannot see: none
                failed.add(name)
                skipped.append(f"{name}: {line(got)}")
            continue
        d["GRANT"] += [dict(GRANTEE_ROLE=f.get("grantee_name") if f["grant_to"] == "ROLE" else  # to a database role: DB.ROLE
                            qualify(name, clean(f.get("grantee_name"))), PRIVILEGE=f.get("privilege"),
                            GRANTED_ON=f.get("grant_on"), OBJECT_NAME=clean(f.get("name")), IS_FUTURE=True,
                            GRANT_OPTION=str(f.get("grant_option")).lower() == "true", GRANTED_BY=None)
                       for f in got if f.get("grant_to") in ("ROLE", "DATABASE_ROLE")]
    if how == "UNAVAILABLE" or (places and all(isinstance(x, Exception) for x in futures)):  # nothing read
        note("future_grants", "UNAVAILABLE", why if how == "UNAVAILABLE" else
             "SHOW FUTURE GRANTS: " + (" | ".join(skipped[:20]) or line(futures[0])))
    else:
        note("future_grants", "SHOW", f"{len(skipped)} databases skipped: " + " | ".join(skipped[:20]) if skipped else None)

    why = unread["USERS"]
    if why is None:
        try:
            d["USER"] = take("USER")
            note("users", "ACCOUNT_USAGE", None)
        except Exception as e:  # refused in full: SHOW USERS; timed out: the note says so
            if lost(e):
                raise
            if slow(e):
                note("users", "UNAVAILABLE", f"{AU}.USERS: {line(e)}")
            else:
                why = f"{AU}.USERS: {line(e)}"
    if why is not None:
        try:
            d["USER"] = [dict(USER_NAME=x.get("name"), TYPE=blank(x.get("type")),
                              DISABLED=str(x.get("disabled")).lower() == "true", DEFAULT_ROLE=blank(x.get("default_role")),
                              DEFAULT_SECONDARY_ROLES=blank(x.get("default_secondary_roles")),
                              DEFAULT_WAREHOUSE=blank(x.get("default_warehouse")),
                              DEFAULT_NAMESPACE=blank(x.get("default_namespace")),
                              LAST_SUCCESS_LOGIN=blank(x.get("last_success_login")))
                         for x in say("SHOW USERS…") or rows("SHOW USERS")]
            note("users", "SHOW", why)
        except Exception as e:
            note("users", "UNAVAILABLE", why + f"; SHOW USERS: {line(e)}")

    why = unread["QUERY_HISTORY"]
    if why is None:
        try:  # usage is extra: without it the rest still loads
            d["USAGE"] = take("USAGE")
            note("usage", "ACCOUNT_USAGE", None)
        except Exception as e:
            note("usage", "UNAVAILABLE", line(e))
    else:
        try:  # the current database, else any this role sees: SNOWFLAKE's own is hidden from it here
            d["USAGE"] = info_schema(query, [x for x in [db] + dbs if x] or ["SNOWFLAKE"], is_usage)
            note("usage", "INFORMATION_SCHEMA", why + "; INFORMATION_SCHEMA.QUERY_HISTORY: 7 days, max 10000 queries a day, "
                                                      "only the queries this role may see")
        except Exception as e:
            note("usage", "UNAVAILABLE", why + f"; INFORMATION_SCHEMA.QUERY_HISTORY: {line(e)}")

    objs = sorted({g["OBJECT_NAME"] for g in d["GRANT"] if not g.get("IS_FUTURE") and isinstance(g.get("OBJECT_NAME"), str)
                   and g["OBJECT_NAME"] and any(k in str(g.get("GRANTED_ON") or "") for k in ("TABLE", "VIEW"))})  # for the per-object fallbacks

    def capped(why, skipped):
        out = [why]
        if len(objs) > TAG_FALLBACK_MAX:
            out.append(f"{len(objs) - TAG_FALLBACK_MAX} objects past TAG_FALLBACK_MAX={TAG_FALLBACK_MAX} not read: "
                       + ", ".join(objs[TAG_FALLBACK_MAX:TAG_FALLBACK_MAX + 20]))
        if skipped:
            out.append(f"{len(skipped)} objects skipped: " + " | ".join(skipped[:20]))
        return "; ".join(out)

    def quoted(name):  # DB.SCHEMA.OBJECT -> "DB"."SCHEMA"."OBJECT"
        return ".".join(ident(p) for p in name.split(".", 2))

    def sq(text):  # inside a '...' string, where backslash also escapes
        return text.replace("\\", "\\\\").replace("'", "''")

    cap = objs[:TAG_FALLBACK_MAX]  # per-object fallbacks: each statement list sent as one many() wave, zipped back
    fns = [f"{ident(o.split('.')[0])}.INFORMATION_SCHEMA" for o in cap]
    why = unread["TAG_REFERENCES"]
    try:
        if why is None:
            d["TAG"] = take("TAG")
            note("tags", "ACCOUNT_USAGE", None)
        else:
            skipped = []
            tab = many([f"SELECT * FROM TABLE({fn}.TAG_REFERENCES('{sq(quoted(o))}', 'table'))" for o, fn in zip(cap, fns)],
                       "TAG_REFERENCES per table")
            ok = [i for i, r in enumerate(tab) if not isinstance(r, Exception)]  # columns only where the table call worked
            col = dict(zip(ok, many([f"SELECT * FROM TABLE({fns[i]}.TAG_REFERENCES_ALL_COLUMNS('{sq(quoted(cap[i]))}', 'table'))"
                                     for i in ok], "TAG_REFERENCES_ALL_COLUMNS")))
            for i, (o, tr) in enumerate(zip(cap, tab)):
                cr = col.get(i)
                try:  # the table rows stay when only the column call failed, as when they ran one after the other
                    if isinstance(tr, Exception):
                        raise tr
                    for x in tr:
                        d["TAG"].append(dict(OBJECT_NAME=o, DOMAIN="TABLE", COLUMN_NAME=None,
                                             TAG_NAME=f"{x['tag_database']}.{x['tag_schema']}.{x['tag_name']}",
                                             TAG_VALUE=x.get("tag_value"),
                                             APPLY_METHOD="INHERITED" if x.get("level") not in (None, "TABLE") else "MANUAL"))
                    if isinstance(cr, Exception):
                        raise cr
                    for x in cr:
                        if x.get("level") in (None, "COLUMN"):
                            d["TAG"].append(dict(OBJECT_NAME=o, DOMAIN="COLUMN", COLUMN_NAME=x.get("column_name"),
                                                 TAG_NAME=f"{x['tag_database']}.{x['tag_schema']}.{x['tag_name']}",
                                                 TAG_VALUE=x.get("tag_value"), APPLY_METHOD=x.get("apply_method") or "MANUAL"))
                except Exception as e:
                    skipped.append(f"{o}: {line(e)}")
            note("tags", "INFORMATION_SCHEMA", capped(why, skipped))
    except Exception as e:
        d["TAG"] = []
        note("tags", "UNAVAILABLE", "; ".join(filter(None, [why, line(e)])))

    kept = ("MASKING_POLICY", "ROW_ACCESS_POLICY")
    why = unread["POLICY_REFERENCES"]
    try:
        if why is None:
            d["POLICY"] = take("POLICY")
            note("policies", "ACCOUNT_USAGE", None)
        else:
            skipped, kind = [], {}
            got = many([f"""SELECT * FROM TABLE({fn}.POLICY_REFERENCES(
                            REF_ENTITY_NAME => '{sq(quoted(o))}', REF_ENTITY_DOMAIN => 'table'))""" for o, fn in zip(cap, fns)],
                       "POLICY_REFERENCES per table")
            for r in got:  # every policy found, described once, all in one wave
                for x in [] if isinstance(r, Exception) else r:
                    try:
                        if x.get("policy_kind") in kept:
                            kind.setdefault(f"{x['policy_db']}.{x['policy_schema']}.{x['policy_name']}", x["policy_kind"])
                    except KeyError:  # its object is skipped below with this error
                        pass
            body = {}
            for name, b in zip(kind, many([f"DESCRIBE {'MASKING POLICY' if k == 'MASKING_POLICY' else 'ROW ACCESS POLICY'} "
                                           f"{quoted(name)}" for name, k in kind.items()], "DESCRIBE POLICY")):
                body[name] = None if isinstance(b, Exception) or not b else b[0].get("body")  # no rights: "cannot derive"
            for o, r in zip(cap, got):
                try:
                    if isinstance(r, Exception):
                        raise r
                    for x in r:
                        if x.get("policy_kind") not in kept:
                            continue
                        name = f"{x['policy_db']}.{x['policy_schema']}.{x['policy_name']}"
                        tag = f"{x['tag_database']}.{x['tag_schema']}.{x['tag_name']}" if x.get("tag_name") else None
                        d["POLICY"].append(dict(POLICY_NAME=name, POLICY_KIND=x["policy_kind"], OBJECT_NAME=o,
                                                COLUMN_NAME=x.get("ref_column_name"),
                                                ARG_COLUMNS=blank(x.get("ref_arg_column_names")), TAG_NAME=tag,
                                                POLICY_BODY=body[name]))
                except Exception as e:
                    skipped.append(f"{o}: {line(e)}")
            note("policies", "INFORMATION_SCHEMA", capped(why, skipped))
    except Exception as e:
        d["POLICY"] = []
        note("policies", "UNAVAILABLE", "; ".join(filter(None, [why, line(e)])))

    why = unread["ACCESS_HISTORY"]  # Enterprise edition; no fallback: Granted vs used then explains it
    try:
        if why:
            raise RuntimeError(why)
        if use:
            raise use
        d["OBJECT_USE"] = reuse + take("OBJECT_USE") + (take("OBJECT_USE_HEAD") if uhead else [])
        note("object_use", "ACCOUNT_USAGE", None)
        src["object_use_from"] = ufirst.isoformat()
    except Exception as e:
        d["OBJECT_USE"] = []
        note("object_use", "SKIPPED" if why == SKIP_ACTIVITY else "UNAVAILABLE", line(e))

    try:  # Enterprise edition; reads only the days old lacks (activity_start)
        if why:
            raise RuntimeError(why)
        if act:
            raise act
        cw, tw = unread["SESSIONS"], unread["TASK_HISTORY"]
        d["ACTIVITY"] = keep + hours_of(take("ACTIVITY") + (take("ACTIVITY_HEAD") if ahead else []))
        note("activity", "ACCOUNT_USAGE", "; ".join(filter(None, [cw and f"{cw}: no client", tw and f"{tw}: no task"])) or None)
        src["activity_from"] = afirst.isoformat()
    except Exception as e:
        d["ACTIVITY"] = []
        note("activity", "SKIPPED" if why == SKIP_ACTIVITY else "UNAVAILABLE", line(e))

    try:  # column lineage: reads only the days old_lin lacks (lineage_start), merged with it
        if why:
            raise RuntimeError(why)
        if lin:
            raise lin
        d["LINEAGE"] = lineage_merge(lkeep, take("LINEAGE"), take("LINEAGE_HEAD") if lhead else [])
        note("lineage", "ACCOUNT_USAGE", None)
        src["lineage_from"] = lfirst.isoformat()
    except Exception as e:  # the 365-day read failed: the earlier rows stay, so the next read reads only the gap
        d["LINEAGE"] = lkeep
        if lkeep and frm.get("lineage_from"):  # the kept rows still cover from there: no head read next time
            src["lineage_from"] = frm["lineage_from"]
        note("lineage", "SKIPPED" if why == SKIP_ACTIVITY else "UNAVAILABLE", line(e))

    try:  # streams: ACCOUNT_USAGE.STREAMS when ACCOUNT_USAGE is read (one query, no SHOW fallback: a refused or slow
        # view is a note), else SHOW (what this role can see)
        if src.get("grants") == "ACCOUNT_USAGE":
            d["STREAM"] = [dict(STREAM_NAME=x["stream"], SOURCE_NAME=clean(x.get("table_name")), SOURCE_TYPE=blank(x.get("source_type")))
                           for x in say("ACCOUNT_USAGE.STREAMS…") or rows(STREAMS_SQL)]
            how = "ACCOUNT_USAGE"
        else:
            d["STREAM"] = [dict(STREAM_NAME=f"{x['database_name']}.{x['schema_name']}.{clean(x['name'])}",
                                SOURCE_NAME=clean(x.get("table_name")), SOURCE_TYPE=blank(x.get("source_type")))
                           for x in say("SHOW STREAMS IN ACCOUNT…") or rows("SHOW STREAMS IN ACCOUNT")]
            how = "SHOW"
        note("streams", how, None)
    except Exception as e:
        note("streams", "UNAVAILABLE", line(e))
    try:  # what each object is built from: ACCOUNT_USAGE.OBJECT_DEPENDENCIES only, no SHOW gives it
        if src.get("grants") != "ACCOUNT_USAGE":
            raise RuntimeError("ACCOUNT_USAGE not read; OBJECT_DEPENDENCIES has no SHOW")
        d["DEPENDENCY"] = [{k.upper(): v for k, v in x.items()} for x in say("ACCOUNT_USAGE.OBJECT_DEPENDENCIES…") or rows(DEPS_SQL)]
        note("dependencies", "ACCOUNT_USAGE", None)
    except Exception as e:
        note("dependencies", "UNAVAILABLE", line(e))
    try:  # every table's and view's columns: ACCOUNT_USAGE.COLUMNS only (the Column lineage page's lists)
        if src.get("grants") != "ACCOUNT_USAGE":
            raise RuntimeError("ACCOUNT_USAGE not read; the column list has no SHOW")
        d["COLUMN"] = [{k.upper(): v for k, v in x.items()} for x in say("ACCOUNT_USAGE.COLUMNS…") or rows(COLS_SQL)]
        note("columns", "ACCOUNT_USAGE", None)
    except Exception as e:
        d["COLUMN"] = []
        note("columns", "UNAVAILABLE", line(e))
    # stage -> pipe -> table links and stage URLs (ACCOUNT_USAGE), stage -> external table and directory tables (a deep
    # read only), and the files per object and day: each read may fail alone, with a note (as SP_ACCESS_SNAPSHOT's files())
    fau = src.get("grants") == "ACCOUNT_USAGE"
    got = many(FILE_READS, "ACCOUNT_USAGE.PIPES / STAGES") if fau else [None, None]
    t = time.monotonic()
    got += many(DEEP_SHOWS, "SHOW EXTERNAL TABLES / STAGES (deep read)") if DEEP else []
    links, ext, stages, how, why = file_links(got, line)
    links, why, deep_at = deep_links(links, old_links or [], DEEP and not isinstance(got[2], Exception),
                                     day(now).isoformat(), (old_from or {}).get("deep_at"), time.monotonic() - t,
                                     ([] if fau else ["ACCOUNT_USAGE not read"]) + ([why] if why else []))
    d["DEPENDENCY"] += links
    note("stage_links", how, why)
    if deep_at:
        src["deep_at"] = deep_at
    had = {}  # the earlier read's first and last day per SOURCE
    for x in old_files or []:
        if dated(x.get("DAY")):
            lo, hi = had.get(x.get("SOURCE"), (day(x["DAY"]),) * 2)
            had[x.get("SOURCE")] = (min(lo, day(x["DAY"])), max(hi, day(x["DAY"])))
    ffirst, fsince, plan, why = files_plan(ext, stages, had, day(now), frm.get("files_from"),
                                          True if fau else "ACCOUNT_USAGE not read")
    t = time.monotonic()
    plan, got = files_read(plan, fsince, lambda qs: many(qs, "Files"))
    how, why, failed = files_note(plan, got, line, why)
    why = deep_note(why, DEEP, time.monotonic() - t)
    d["FILES"] = [x for x in old_files or [] if dated(x.get("DAY")) and x.get("SOURCE") in fsince and day(x["DAY"]) >= ffirst
                  and (day(x["DAY"]) < fsince[x["SOURCE"]] or {None, x.get("OBJECT_NAME")} & failed.get(x["SOURCE"], set()))]
    d["FILES"] += hours_of([{k.upper(): v for k, v in x.items()} for r in got if not isinstance(r, Exception) for x in r])
    note("files", how, why)
    if how != "UNAVAILABLE":
        src["files_from"] = ffirst.isoformat()

    # every object the account lists, an OWNERSHIP row for each the grants lack (as SP_ACCESS_SNAPSHOT's objects())
    seen, added = inventory_seen((g.get("OBJECT_NAME"), g.get("GRANTED_ON"), g.get("PRIVILEGE"))
                                 for g in d["GRANT"] if not g.get("IS_FUTURE")), []
    found, how, why = inventory_read(lambda s: many(s, "Object inventory"), databases(), au, line)
    for _, kind, got in found:
        added += inventory_rows(seen, kind, got)
    d["GRANT"] += [dict(GRANTEE_ROLE=who, PRIVILEGE="OWNERSHIP", GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=False,
                        GRANT_OPTION=False, GRANTED_BY=None) for who, k, o in added]
    note("objects", how, why)
    # grants on the Streamlit apps the grant read and the inventory list (as SP_ACCESS_SNAPSHOT's app_grants_step())
    on_app = [(g.get("GRANTEE_ROLE"), g.get("PRIVILEGE"), g.get("OBJECT_NAME")) for g in d["GRANT"]
              if g.get("GRANTED_ON") == "STREAMLIT" and not g.get("IS_FUTURE")]
    more, how, why = app_grants({x[2] for x in on_app}, on_app, lambda s: many(s, "SHOW GRANTS ON STREAMLIT"), line)
    d["GRANT"] += [dict(GRANTEE_ROLE=who, PRIVILEGE=pv, GRANTED_ON="STREAMLIT", OBJECT_NAME=o, IS_FUTURE=False,
                        GRANT_OPTION=go, GRANTED_BY=by) for who, pv, o, go, by in more]
    note("app_grants", how, why)
    d["APP"], how, why = app_info({g.get("OBJECT_NAME") for g in d["GRANT"]
                                   if g.get("GRANTED_ON") == "STREAMLIT" and not g.get("IS_FUTURE")},
                                  lambda s: many(s, "DESCRIBE STREAMLIT"), line)
    note("apps", how, why)
    if lone := sum(1 for who, _, _ in added if not who):  # an app owns them, or the read named no owner: listed, no holder
        say(f"Object inventory: {lone:,} objects without an owner role, listed with no holder")
    say(f"done in {took(t0)}")
    return d | {"run": dict(RUN_ID="direct", FINISHED_AT=now, SOURCES=src, NOTES=notes)}


def use_sql(since, until=None):
    """Object usage from ACCESS_HISTORY (query metadata, never table data), aggregated in Snowflake per user, object,
    ISO week (its Monday, whatever WEEK_START says) and READ (objects read) / WRITE (objects modified) /
    BASE (tables read only through a view, or by an owner's-rights procedure or task). since: first
    Monday read ('YYYY-MM-DD'), cut at the session's midnight like the weeks, so a week read again replaces a whole
    week; until: the Monday after the last week read (a head read, the weeks an earlier read lacks), else up to now.
    ACCESS_HISTORY is scanned once. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    end = f" AND QUERY_START_TIME < '{until}'::TIMESTAMP_LTZ" if until else ""
    return f"""WITH A AS (
            SELECT QUERY_ID, USER_NAME, QUERY_START_TIME AS T, DIRECT_OBJECTS_ACCESSED, BASE_OBJECTS_ACCESSED, OBJECTS_MODIFIED
            FROM {AU}.ACCESS_HISTORY WHERE QUERY_START_TIME >= '{since}'::TIMESTAMP_LTZ{end}),
        H AS (
            SELECT A.USER_NAME, A.QUERY_ID, A.T, O.VALUE:"objectName"::STRING AS OBJECT_NAME, 'READ' AS ACTION
            FROM A, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) O
            UNION ALL
            SELECT A.USER_NAME, A.QUERY_ID, A.T, O.VALUE:"objectName"::STRING, 'BASE'
            FROM A, LATERAL FLATTEN(A.BASE_OBJECTS_ACCESSED) O
            UNION ALL
            SELECT A.USER_NAME, A.QUERY_ID, A.T, O.VALUE:"objectName"::STRING, 'WRITE'
            FROM A, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O),
        B AS (  -- a base object the query also read directly is a READ, not a BASE
            SELECT * FROM H
            QUALIFY ACTION <> 'BASE' OR COUNT_IF(ACTION = 'READ') OVER (PARTITION BY QUERY_ID, OBJECT_NAME) = 0)
        SELECT USER_NAME, OBJECT_NAME, DATEADD(DAY, 1 - DAYOFWEEKISO(T), T::DATE) AS WEEK, ACTION,
               COUNT(DISTINCT QUERY_ID) AS QUERIES, MAX(T) AS LAST_USED
        FROM B WHERE OBJECT_NAME IS NOT NULL GROUP BY 1, 2, 3, 4"""


def activity_sql(since, client=True, until=None, tasks=True):
    """Table activity from ACCESS_HISTORY (query metadata, never query text or table data), aggregated in Snowflake per
    day, user, role, client, object, ACTION (READ: objects read, WRITE: objects modified, DDL: created, altered or
    dropped) and QUERY_TYPE (SELECT, INSERT, MERGE, ...). Role and statement type come from QUERY_HISTORY, the client
    from SESSIONS (client=False: not readable, CLIENT stays empty); a query without a QUERY_HISTORY row is kept, with
    ROLE_NAME '(unknown role)' and no statement type, client, warehouse, rows or seconds. since: first day read ('YYYY-MM-DD'); both history
    views are cut at its UTC midnight (not the session's), so Snowflake prunes them, and ACCESS_HISTORY is scanned once;
    until: the first day not read (a head read, the days an earlier read lacks), else up to now. The app's own queries are left out: QUERY_TAG locally, its Streamlit app (APP_ST) inside Snowflake, and its
    TBL_ACCESS_ tables, which SP_ACCESS_SNAPSHOT writes. DAY and HOURS are in UTC: HOURS = {hour of day: queries}, so the app can count off-hours for any
    working hours without reading again. APP: the Streamlit app the query ran for (Snowflake tags them with
    {"StreamlitName": ...}, older ones "streamlitName: ..."), else NULL. MOVE rows: a write (COPY INTO, CTAS, INSERT,
    MERGE, ...) copied from SOURCE (an object it read, a stage too) into OBJECT_NAME. BASE rows: a table (or view) the
    query read only through an object it named (BASE_OBJECTS_ACCESSED; one it also named stays a READ); SOURCE: that
    object, the first by name when the query named several (ACCESS_HISTORY does not say which led to which), so each
    query counts once; NULL when it named none (an owner's-rights procedure). NULL on the other rows. FILE rows: a
    successful LIST, REMOVE, PUT, GET or unload on the stage OBJECT_NAME, from QUERY_HISTORY alone (ACCESS_HISTORY
    does not list them all), the stage's name cut from the statement inside Snowflake (only the name comes back).
    From QUERY_HISTORY too: WAREHOUSE_NAME, the rows a write inserted, updated and deleted (WRITE rows only) and the
    seconds the queries ran; OPERATION: the DDL's operationType (CREATE, REPLACE, ALTER, REFRESH, DROP, ...). Who
    ran it, from the root of its call chain (ACCESS_HISTORY.ROOT_QUERY_ID): RUN_TASK the task (TASK_HISTORY;
    tasks=False: not readable, none), RUN_BY the procedure of a root CALL (its name cut from the CALL inside
    Snowflake), else the task; RUN_KIND procedure, task or direct; a TRUNCATE with neither takes its session's.
    LAST_SESSION_ID: the row's newest session, for the read-only session SQL the page offers. The same text is in
    access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    col = "S.CLIENT" if client else "NULL"

    def end(c):  # until's UTC midnight on c
        return f" AND {c} < '{until} 00:00:00 +00:00'::TIMESTAMP_TZ" if until else ""

    def named(x):  # a name as typed -> DB.SCHEMA.NAME: unquoted upper case, completed with the query's database and schema
        n = f"IFF(CONTAINS({x}, '\"'), REPLACE({x}, '\"', ''), UPPER({x}))"
        return (f"CASE ARRAY_SIZE(SPLIT({x}, '.')) WHEN 1 THEN DATABASE_NAME || '.' || SCHEMA_NAME || '.' || {n} "
                f"WHEN 2 THEN DATABASE_NAME || '.' || {n} ELSE {n} END")
    tag, app = (v.replace("\\", "\\\\").replace("'", "''") for v in (QUERY_TAG, APP_ST))  # quotes cannot end the strings
    # SESSIONS from a week before since: unbounded it scans a year of sessions; a session open longer has no CLIENT
    join = (f"""LEFT JOIN (SELECT SESSION_ID, REGEXP_REPLACE(CLIENT_APPLICATION_ID, ' [0-9][0-9.]*$', '') AS CLIENT
                       FROM {AU}.SESSIONS WHERE CREATED_ON >= DATEADD(DAY, -7, '{since} 00:00:00 +00:00'::TIMESTAMP_TZ)) S
                ON S.SESSION_ID = Q.SESSION_ID""" if client else "")
    task = (f"""SELECT QUERY_ID, DATABASE_NAME || '.' || SCHEMA_NAME || '.' || NAME AS TASK FROM {AU}.TASK_HISTORY
            WHERE QUERY_START_TIME >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ{end("QUERY_START_TIME")} AND QUERY_ID IS NOT NULL"""
            if tasks else "SELECT NULL AS QUERY_ID, NULL AS TASK")
    # check: the QUERY_TYPE names of the file commands (the docs list none): both spellings are taken
    files = "'LIST_FILES', 'REMOVE_FILES', 'PUT_FILES', 'GET_FILES', 'UNLOAD'"
    return f"""WITH A AS (
            SELECT QUERY_ID, USER_NAME, QUERY_START_TIME AS T, DIRECT_OBJECTS_ACCESSED, BASE_OBJECTS_ACCESSED, OBJECTS_MODIFIED,
                   OBJECT_MODIFIED_BY_DDL, ROOT_QUERY_ID, CONVERT_TIMEZONE('UTC', QUERY_START_TIME) AS L
            FROM {AU}.ACCESS_HISTORY WHERE QUERY_START_TIME >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ{end("QUERY_START_TIME")}),
        Q0 AS (
            SELECT QUERY_ID, USER_NAME, START_TIME, ROLE_NAME, QUERY_TYPE, SESSION_ID, WAREHOUSE_NAME, ROWS_INSERTED,
                   ROWS_UPDATED, ROWS_DELETED, TOTAL_ELAPSED_TIME, DATABASE_NAME, SCHEMA_NAME,
                   COALESCE(TRY_PARSE_JSON(QUERY_TAG):StreamlitName::STRING,
                            REGEXP_SUBSTR(QUERY_TAG, 'streamlitName: ?([^,]+)', 1, 1, 'e')) AS APP,
                   IFF(QUERY_TYPE = 'CALL', REGEXP_SUBSTR(QUERY_TEXT, 'call[[:space:]]+([^([:space:]]+)', 1, 1, 'ie', 1), NULL) AS P,
                   IFF(QUERY_TYPE IN ({files}) AND UPPER(EXECUTION_STATUS) = 'SUCCESS',
                       REGEXP_SUBSTR(QUERY_TEXT, '@([^[:space:]/;,)'']+)', 1, 1, 'e', 1), NULL) AS F,
                   COALESCE(QUERY_TAG, '') = '{tag}' OR COALESCE(QUERY_TAG, '') LIKE '%.{app}%' AS OWN
            FROM {AU}.QUERY_HISTORY
            WHERE START_TIME >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ{end("START_TIME")}),
        Q AS (  -- the names cut from the statements, completed; a user (~) or table (%) stage stays as it is
            SELECT * EXCLUDE (P, F, DATABASE_NAME, SCHEMA_NAME), {named("P")} AS PROC,
                   IFF(STARTSWITH(F, '~') OR STARTSWITH(F, '%'), F, {named("F")}) AS STAGE
            FROM Q0),
        D AS (  -- each object a query named (READ) and each base object under them (BASE)
            SELECT A.QUERY_ID, A.USER_NAME, A.T, A.L, O.VALUE:"objectName"::STRING AS OBJECT_NAME, 'READ' AS ACTION
            FROM A, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) O
            UNION ALL
            SELECT A.QUERY_ID, A.USER_NAME, A.T, A.L, O.VALUE:"objectName"::STRING, 'BASE'
            FROM A, LATERAL FLATTEN(A.BASE_OBJECTS_ACCESSED) O),
        V AS (  -- per query the object it read its base objects through: of those it named that are no base object, the
            -- first by name, one per query
            SELECT QUERY_ID, MIN(OBJECT_NAME) AS SOURCE
            FROM (SELECT QUERY_ID, OBJECT_NAME FROM D GROUP BY QUERY_ID, OBJECT_NAME HAVING COUNT_IF(ACTION = 'BASE') = 0)
            GROUP BY QUERY_ID),
        R AS (  -- a base object the query also named stays a READ
            SELECT D.QUERY_ID, D.USER_NAME, D.T, D.L, D.OBJECT_NAME, D.ACTION, IFF(D.ACTION = 'BASE', V.SOURCE, NULL) AS SOURCE
            FROM D LEFT JOIN V ON V.QUERY_ID = D.QUERY_ID
            QUALIFY D.ACTION = 'READ' OR COUNT_IF(D.ACTION = 'READ') OVER (PARTITION BY D.QUERY_ID, D.OBJECT_NAME) = 0),
        H AS (
            SELECT QUERY_ID, USER_NAME, T, L, OBJECT_NAME, ACTION, SOURCE, NULL AS OP FROM R
            UNION ALL
            SELECT A.QUERY_ID, A.USER_NAME, A.T, A.L, O.VALUE:"objectName"::STRING, 'WRITE', NULL, NULL
            FROM A, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O
            UNION ALL
            SELECT QUERY_ID, USER_NAME, T, L, OBJECT_MODIFIED_BY_DDL:"objectName"::STRING, 'DDL', NULL,
                   OBJECT_MODIFIED_BY_DDL:"operationType"::STRING
            FROM A WHERE OBJECT_MODIFIED_BY_DDL IS NOT NULL
            UNION ALL  -- the hops of the lineage: each object written and each object read by the same write; MOVE when a
            -- written column came from it (directSources) or the write names no column source, JOIN when it was only
            -- joined or filtered on
            SELECT A.QUERY_ID, A.USER_NAME, A.T, A.L, O.VALUE:"objectName"::STRING,
                   IFF(NOT CONTAINS(COALESCE(TO_VARCHAR(O.VALUE:"columns"), ''), 'directSources')
                     OR CONTAINS(TO_VARCHAR(O.VALUE:"columns"), '"objectName":"' || S.VALUE:"objectName"::STRING || '"'), 'MOVE', 'JOIN'), S.VALUE:"objectName"::STRING, NULL
            FROM A, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) S
            WHERE S.VALUE:"objectName"::STRING <> O.VALUE:"objectName"::STRING
            UNION ALL  -- file commands on a stage
            SELECT QUERY_ID, USER_NAME, START_TIME, CONVERT_TIMEZONE('UTC', START_TIME), STAGE, 'FILE', NULL, NULL
            FROM Q WHERE STAGE IS NOT NULL AND NOT OWN),
        K AS ({task}),
        W AS (  -- who ran each query: the procedure (a CALL) and the task at the root of its call chain
            SELECT X.QUERY_ID, Q.QUERY_TYPE, Q.SESSION_ID, P.PROC, K.TASK
            FROM (SELECT DISTINCT QUERY_ID, COALESCE(ROOT_QUERY_ID, QUERY_ID) AS ROOT FROM A) X
            LEFT JOIN Q ON Q.QUERY_ID = X.QUERY_ID AND NOT Q.OWN LEFT JOIN Q P ON P.QUERY_ID = X.ROOT AND NOT P.OWN
            LEFT JOIN K ON K.QUERY_ID = X.ROOT),
        U AS (  -- a TRUNCATE with neither takes those of its session's other statements
            SELECT QUERY_ID,
                   COALESCE(PROC, IFF(QUERY_TYPE LIKE 'TRUNCATE%' AND TASK IS NULL, MAX(PROC) OVER (PARTITION BY SESSION_ID), NULL)) AS PROC,
                   COALESCE(TASK, IFF(QUERY_TYPE LIKE 'TRUNCATE%' AND PROC IS NULL, MAX(TASK) OVER (PARTITION BY SESSION_ID), NULL)) AS TASK
            FROM W),
        G AS (
            SELECT H.L::DATE AS DAY, H.USER_NAME, COALESCE(Q.ROLE_NAME, '(unknown role)') AS ROLE_NAME, {col} AS CLIENT, H.OBJECT_NAME, H.ACTION, Q.QUERY_TYPE, Q.APP,
                   H.SOURCE, Q.WAREHOUSE_NAME, H.OP, U.PROC, U.TASK, HOUR(H.L) AS HR, COUNT(DISTINCT H.QUERY_ID) AS N,
                   MAX(H.T) AS LAST_USED, SUM(IFF(H.ACTION = 'WRITE', Q.ROWS_INSERTED, NULL)) AS RI,
                   SUM(IFF(H.ACTION = 'WRITE', Q.ROWS_UPDATED, NULL)) AS RU, SUM(IFF(H.ACTION = 'WRITE', Q.ROWS_DELETED, NULL)) AS RD,
                   SUM(Q.TOTAL_ELAPSED_TIME) / 1000 AS SEC, MAX_BY(Q.SESSION_ID, H.T) AS SID
            FROM (SELECT DISTINCT * FROM H) H LEFT JOIN Q ON Q.QUERY_ID = H.QUERY_ID LEFT JOIN U ON U.QUERY_ID = H.QUERY_ID {join}
            WHERE H.OBJECT_NAME IS NOT NULL AND NOT STARTSWITH(SPLIT_PART(H.OBJECT_NAME, '.', 3), 'TBL_ACCESS_')
              AND NOT COALESCE(Q.OWN, FALSE)  -- the app's own queries out; one without a QUERY_HISTORY row stays
            GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14)
        SELECT DAY, USER_NAME, ROLE_NAME, CLIENT, OBJECT_NAME, ACTION, QUERY_TYPE, SUM(N) AS QUERIES, MAX(LAST_USED) AS LAST_USED,
               OBJECT_AGG(HR::STRING, N::VARIANT) AS HOURS, APP, SOURCE, WAREHOUSE_NAME, SUM(RI) AS ROWS_INSERTED,
               SUM(RU) AS ROWS_UPDATED, SUM(RD) AS ROWS_DELETED, SUM(SEC) AS SECONDS, OP AS OPERATION,
               COALESCE(PROC, TASK) AS RUN_BY, IFF(PROC IS NOT NULL, 'procedure', IFF(TASK IS NOT NULL, 'task', 'direct')) AS RUN_KIND,
               TASK AS RUN_TASK, MAX_BY(SID, LAST_USED) AS LAST_SESSION_ID
        FROM G GROUP BY DAY, USER_NAME, ROLE_NAME, CLIENT, OBJECT_NAME, ACTION, QUERY_TYPE, APP, SOURCE, WAREHOUSE_NAME, OP, PROC, TASK"""


def lineage_cols_sql(since, until=None):
    """Column lineage from ACCESS_HISTORY (query metadata, never data), per (object, column, source object, source
    column, HOW) with the last time seen. HOW = COPY: a write filled the column from that source column (the
    directSources of OBJECTS_MODIFIED's columns: COPY INTO, CREATE TABLE AS, INSERT, MERGE, UPDATE); READ: a query that
    read only this one object read that base column through it (a view's base columns; COLUMN_NAME NULL); MOVE: a
    write read SOURCE_NAME and wrote OBJECT_NAME (an object copy hop, both columns NULL; a stage too); JOIN: the
    same, but no written column came from SOURCE_NAME (joined or filtered on). since:
    first day read ('YYYY-MM-DD', UTC midnight); until: the first day not read (a head read), else up to now. The app's
    TBL_ACCESS_ tables are left out. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    end = f" AND QUERY_START_TIME < '{until} 00:00:00 +00:00'::TIMESTAMP_TZ" if until else ""
    return f"""WITH A AS (
            SELECT QUERY_START_TIME AS T, DIRECT_OBJECTS_ACCESSED, BASE_OBJECTS_ACCESSED, OBJECTS_MODIFIED
            FROM {AU}.ACCESS_HISTORY WHERE QUERY_START_TIME >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ{end}),
        C AS (
            SELECT O.VALUE:"objectName"::STRING AS OBJECT_NAME, K.VALUE:"columnName"::STRING AS COLUMN_NAME,
                   S.VALUE:"objectName"::STRING AS SOURCE_NAME, S.VALUE:"columnName"::STRING AS SOURCE_COLUMN,
                   'COPY' AS HOW, A.T
            FROM A, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O, LATERAL FLATTEN(O.VALUE:"columns") K,
                 LATERAL FLATTEN(K.VALUE:"directSources") S
            UNION ALL
            SELECT D.VALUE:"objectName"::STRING,  -- a query that read one column of it: the base columns are that column's
                   IFF(ARRAY_SIZE(D.VALUE:"columns") = 1, D.VALUE:"columns"[0]:"columnName"::STRING, NULL),
                   B.VALUE:"objectName"::STRING, K.VALUE:"columnName"::STRING, 'READ', A.T
            FROM A, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) D, LATERAL FLATTEN(A.BASE_OBJECTS_ACCESSED) B,
                 LATERAL FLATTEN(B.VALUE:"columns") K
            WHERE ARRAY_SIZE(A.DIRECT_OBJECTS_ACCESSED) = 1 AND ARRAY_SIZE(A.OBJECTS_MODIFIED) = 0
              AND B.VALUE:"objectName"::STRING <> D.VALUE:"objectName"::STRING
            UNION ALL
            SELECT O.VALUE:"objectName"::STRING, NULL, S.VALUE:"objectName"::STRING, NULL,
                   IFF(NOT CONTAINS(COALESCE(TO_VARCHAR(O.VALUE:"columns"), ''), 'directSources')
                     OR CONTAINS(TO_VARCHAR(O.VALUE:"columns"), '"objectName":"' || S.VALUE:"objectName"::STRING || '"'), 'MOVE', 'JOIN'), A.T
            FROM A, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) S
            WHERE S.VALUE:"objectName"::STRING <> O.VALUE:"objectName"::STRING)
        SELECT OBJECT_NAME, COLUMN_NAME, SOURCE_NAME, SOURCE_COLUMN, HOW, MAX(T) AS LAST_USED
        FROM C WHERE OBJECT_NAME IS NOT NULL AND SOURCE_NAME IS NOT NULL AND (SOURCE_COLUMN IS NOT NULL OR HOW IN ('MOVE', 'JOIN'))
          AND NOT STARTSWITH(SPLIT_PART(OBJECT_NAME, '.', 3), 'TBL_ACCESS_')
        GROUP BY OBJECT_NAME, COLUMN_NAME, SOURCE_NAME, SOURCE_COLUMN, HOW"""


def history_sql(use_since, act_since, client=True, tasks=True):
    """use_sql(use_since) and activity_sql(act_since, client, tasks=tasks) as one statement that scans ACCESS_HISTORY once (A0,
    from the earlier of the two cuts) for both. Each part keeps its own cut on A0, so it gives the rows of its own
    read; PART = 'USE' rows carry use_sql's columns, 'ACT' rows activity_sql's, the rest NULL (split by
    history_rows, or SP_ACCESS_SNAPSHOT's INSERT ALL). The same text is in access.py and SP_ACCESS_SNAPSHOT
    (sql/1_setup.sql).
    to verify: Snowflake computes A0 once for both references (one WithClause in the query profile), prunes
    ACCESS_HISTORY on the LEAST() cut, and allows the parts' own WITH inside a subquery reading the outer A0."""
    def own(sql):
        return sql.replace(f"FROM {AU}.ACCESS_HISTORY WHERE", "FROM A0 WHERE")
    return f"""WITH A0 AS (
            SELECT QUERY_ID, USER_NAME, QUERY_START_TIME, DIRECT_OBJECTS_ACCESSED, BASE_OBJECTS_ACCESSED, OBJECTS_MODIFIED,
                   OBJECT_MODIFIED_BY_DDL, ROOT_QUERY_ID
            FROM {AU}.ACCESS_HISTORY WHERE QUERY_START_TIME >= LEAST('{use_since}'::TIMESTAMP_LTZ,
                '{act_since} 00:00:00 +00:00'::TIMESTAMP_TZ::TIMESTAMP_LTZ))
        SELECT 'USE' AS PART, USER_NAME, OBJECT_NAME, WEEK, ACTION, QUERIES, LAST_USED, NULL AS DAY, NULL AS ROLE_NAME,
               NULL AS CLIENT, NULL AS QUERY_TYPE, NULL AS HOURS, NULL AS APP, NULL AS SOURCE, NULL AS WAREHOUSE_NAME,
               NULL AS ROWS_INSERTED, NULL AS ROWS_UPDATED, NULL AS ROWS_DELETED, NULL AS SECONDS, NULL AS OPERATION,
               NULL AS RUN_BY, NULL AS RUN_KIND, NULL AS RUN_TASK, NULL AS LAST_SESSION_ID
        FROM ({own(use_sql(use_since))}) U
        UNION ALL
        SELECT 'ACT', USER_NAME, OBJECT_NAME, NULL, ACTION, QUERIES, LAST_USED, DAY, ROLE_NAME, CLIENT, QUERY_TYPE, HOURS, APP,
               SOURCE, WAREHOUSE_NAME, ROWS_INSERTED, ROWS_UPDATED, ROWS_DELETED, SECONDS, OPERATION, RUN_BY, RUN_KIND,
               RUN_TASK, LAST_SESSION_ID
        FROM ({own(activity_sql(act_since, client, tasks=tasks))}) V"""


def history_rows(rows):
    """(OBJECT_USE rows, ACTIVITY rows) of a history_sql read, each with its own read's columns."""
    return ([{c: x.get(c) for c in USE_COLS} for x in rows if x.get("PART") == "USE"],
            [{c: x.get(c) for c in ACT_COLS} for x in rows if x.get("PART") == "ACT"])


# every read: stage -> pipe -> table from ACCOUNT_USAGE.PIPES, the names cut from the pipe's COPY inside Snowflake (its
# text never comes back), and the stages' URLs (a load's stage). No SHOW: SHOW ... IN ACCOUNT takes minutes on a big
# account. The same text in SP_ACCESS_SNAPSHOT (sql/1_setup.sql)
FILE_READS = [f"""SELECT PIPE_CATALOG AS DB, PIPE_SCHEMA AS SC, PIPE_NAME AS NAME,
    REGEXP_SUBSTR(DEFINITION, 'copy[[:space:]]+into[[:space:]]+([^[:space:](]+)', 1, 1, 'ie', 1) AS TARGET,
    REGEXP_SUBSTR(DEFINITION, '@([^[:space:]/;,)'']+)', 1, 1, 'e', 1) AS STAGE FROM {AU}.PIPES WHERE DELETED IS NULL""",
              f"""SELECT STAGE_CATALOG AS DB, STAGE_SCHEMA AS SC, STAGE_NAME AS NAME, STAGE_URL AS URL
    FROM {AU}.STAGES WHERE DELETED IS NULL"""]
# a deep read only: the one place an external table's stage and a stage's directory table are listed
DEEP_SHOWS = ["SHOW EXTERNAL TABLES IN ACCOUNT", "SHOW STAGES IN ACCOUNT"]
FILE_SOURCES = ("REGISTRATION", "COPY", "DIRECTORY", "PIPE")  # TBL_ACCESS_FILES.SOURCE
LINK_TYPES = ("STAGE_LOCATION", "PIPE_SOURCE", "PIPE_TARGET")  # DEPENDENCY_TYPE of the links file_links() adds


def sq(text):  # inside a '...' SQL string, where backslash also escapes
    return text.replace("\\", "\\\\").replace("'", "''")


def obj_ref(v, db, sc):
    """DB.SCHEMA.NAME of a stage or table as SHOW or a pipe's COPY names it (@stage/path, quoted or short): unquoted
    parts upper case, a short name completed with db and sc; None for none or a user (~) or table (%) stage."""
    v = (v or "").strip().lstrip("@").split("/")[0]
    if not v or v[0] in "~%":
        return None
    parts = [p.replace('"', "") if '"' in p else p.upper() for p in v.split(".")]
    return ".".join([db, sc][:max(0, 3 - len(parts))] + parts)


def file_links(got, text):
    """The answers of FILE_READS, then of DEEP_SHOWS in a deep read (rows, the exception of a refused read, or None for
    one not made) as (DEPENDENCY rows: stage -> pipe (PIPE_SOURCE) -> table (PIPE_TARGET), and stage -> external table
    (STAGE_LOCATION) in a deep read; the external tables (a deep read); the stages as (name, url or None, directory
    table on (a deep read)); source; note). Each read lists only what the role may see.
    The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    what = ("ACCOUNT_USAGE.PIPES", "ACCOUNT_USAGE.STAGES", "SHOW EXTERNAL TABLES", "SHOW STAGES")
    got = (list(got) + [None] * 4)[:4]
    bad = [f"{w}: {text(r)}" for w, r in zip(what, got) if isinstance(r, Exception)]
    pipes, stg, ext, shown = ([{k.lower(): v for k, v in x.items()} for x in r] if isinstance(r, list) else [] for r in got)

    def link(o, ot, r, rt, how):
        return dict(OBJECT_NAME=o, OBJECT_TYPE=ot, REFERENCED_NAME=r, REFERENCED_TYPE=rt, DEPENDENCY_TYPE=how)

    def full(x, db="database_name", sc="schema_name"):
        return f"{x.get(db)}.{x.get(sc)}.{(x.get('name') or '').replace(chr(34), '')}"
    links, names = [], []
    for x in ext:
        names.append(full(x))
        s = obj_ref(x.get("stage"), x.get("database_name"), x.get("schema_name"))
        links += [link(full(x), "EXTERNAL TABLE", s, "STAGE", "STAGE_LOCATION")] if s else []
    for x in pipes:
        s, t = (obj_ref(x.get(k), x.get("db"), x.get("sc")) for k in ("stage", "target"))
        links += [link(full(x, "db", "sc"), "PIPE", s, "STAGE", "PIPE_SOURCE")] if s else []
        links += [link(t, "TABLE", full(x, "db", "sc"), "PIPE", "PIPE_TARGET")] if t else []
    on = {full(x) for x in shown if str(x.get("directory_enabled")).upper() in ("Y", "TRUE")}
    stages = [(full(x, "db", "sc"), x.get("url") or None, full(x, "db", "sc") in on) for x in stg]
    stages += [(n, None, True) for n in sorted(on - {n for n, _, _ in stages})]
    how = " + ".join(sorted({w.split(".")[0].split(" ")[0] for w, r in zip(what, got) if isinstance(r, list)}))
    return links, sorted(names), stages, how or "UNAVAILABLE", "; ".join(bad) or None


def deep_links(links, old, deep, today, deep_at, secs, why):
    """(links, note, the day of the last deep read or None) of the stage links: a deep read's (deep: its SHOW EXTERNAL
    TABLES answered; secs: how long the SHOWs took), else the links read now plus the last deep read's stage ->
    external table links (old: its DEPENDENCY rows; deep_at: its day), so a read that is not deep keeps them.
    why: the notes so far. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    if deep:
        return links, "; ".join(why + [f"deep read: SHOW EXTERNAL TABLES / STAGES took {secs:.0f} s"]), today
    kept = [x for x in old if x.get("DEPENDENCY_TYPE") == "STAGE_LOCATION"] if deep_at else []
    say = (f"stage -> external table links from the deep read of {deep_at}" if deep_at else
           "no deep read yet: external tables are linked to their stage by a deep read (run.py --deep, or P_SOURCE 'DEEP')")
    return links + kept, "; ".join(why + [say]), deep_at


def deep_note(why, deep, secs):
    """The Files note: why, plus how long a deep read's Files reads took.
    The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    return "; ".join(([why] if why else []) + ([f"deep read: Files reads took {secs:.0f} s"] if deep else [])) or None


def registration_sql(table, since):
    """One external table's file registrations per UTC day and ACTION (REGISTERED, UNREGISTERED, FAILED, SKIPPED), from
    INFORMATION_SCHEMA.EXTERNAL_TABLE_FILE_REGISTRATION_HISTORY (Snowflake keeps 30 days; one table per call), counted
    in Snowflake: no file names. since: first day read. TBL_ACCESS_FILES's columns. The same text is in access.py and
    SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    q = ".".join(ident(p) for p in table.split(".", 2))
    return f"""WITH R AS (
            SELECT CONVERT_TIMEZONE('UTC', JOB_CREATED_TIME) AS L, JOB_CREATED_TIME AS T, FILE_SIZE,
                   CASE WHEN OPERATION_STATUS LIKE 'REGISTERED%' THEN 'REGISTERED' WHEN OPERATION_STATUS = 'UNREGISTERED'
                        THEN 'UNREGISTERED' WHEN OPERATION_STATUS LIKE '%FAILED' THEN 'FAILED' ELSE 'SKIPPED' END AS ACTION
            FROM TABLE({ident(table.split(".")[0])}.INFORMATION_SCHEMA.EXTERNAL_TABLE_FILE_REGISTRATION_HISTORY(
                TABLE_NAME => '{sq(q)}', START_TIME => '{since} 00:00:00 +00:00'::TIMESTAMP_TZ::TIMESTAMP_LTZ))),
        G AS (SELECT L::DATE AS DAY, ACTION, HOUR(L) AS HR, COUNT(*) AS N, SUM(FILE_SIZE) AS B, MAX(T) AS LAST_AT
              FROM R GROUP BY 1, 2, 3)
        SELECT DAY, '{sq(table)}' AS OBJECT_NAME, 'external table' AS KIND, 'REGISTRATION' AS SOURCE, ACTION,
               NULL AS TARGET_NAME, NULL AS VIA, SUM(N) AS FILES, SUM(B) AS BYTES, NULL AS ROWS_LOADED,
               MAX(LAST_AT) AS LAST_AT, OBJECT_AGG(HR::STRING, N::VARIANT) AS HOURS
        FROM G GROUP BY DAY, ACTION"""


def directory_sql(stage, since):
    """The files on a stage with a directory table per UTC day they were written (DIRECTORY(@stage).LAST_MODIFIED, the
    files there now: a removed file is gone), counted in Snowflake: no file names. since: first day read.
    TBL_ACCESS_FILES's columns. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    q = ".".join(ident(p) for p in stage.split(".", 2))
    return f"""WITH G AS (
            SELECT CONVERT_TIMEZONE('UTC', LAST_MODIFIED)::DATE AS DAY, HOUR(CONVERT_TIMEZONE('UTC', LAST_MODIFIED)) AS HR,
                   COUNT(*) AS N, SUM(SIZE) AS B, MAX(LAST_MODIFIED) AS LAST_AT
            FROM DIRECTORY(@{q}) WHERE LAST_MODIFIED >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ GROUP BY 1, 2)
        SELECT DAY, '{sq(stage)}' AS OBJECT_NAME, 'stage' AS KIND, 'DIRECTORY' AS SOURCE, 'WRITTEN' AS ACTION,
               NULL AS TARGET_NAME, NULL AS VIA, SUM(N) AS FILES, SUM(B) AS BYTES, NULL AS ROWS_LOADED,
               MAX(LAST_AT) AS LAST_AT, OBJECT_AGG(HR::STRING, N::VARIANT) AS HOURS
        FROM G GROUP BY DAY"""


def copy_sql(since, until=None, urls=()):
    """COPY INTO and Snowpipe loads from ACCOUNT_USAGE.COPY_HISTORY (365 days, completed loads, failed ones too) per UTC
    day, stage, table loaded (TARGET_NAME), pipe (VIA, NULL for a COPY) and ACTION (the STATUS: LOADED, LOAD_FAILED,
    PARTIALLY_LOADED, LOAD_SKIPPED), counted in Snowflake: no file names. The stage of a load: the stage whose URL
    (urls: (stage, url) of the external stages) starts its STAGE_LOCATION, the longest, else the name after @, else the
    location as it is. An internal stage's location is an id (stageszz..., userszz...): its loads are filed under the
    table loaded (KIND internal stage / user stage), the id never comes back. since: first day read; until: the first
    day not read (a head read), else up to now. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    end = f" AND LAST_LOAD_TIME < '{until} 00:00:00 +00:00'::TIMESTAMP_TZ" if until else ""
    u = (" UNION ALL ".join(f"SELECT '{sq(n)}' AS STAGE, '{sq(x)}' AS URL" for n, x in urls)
         or "SELECT NULL AS STAGE, NULL AS URL")
    return f"""WITH U AS ({u}),
        C AS (
            SELECT CONVERT_TIMEZONE('UTC', LAST_LOAD_TIME) AS L, LAST_LOAD_TIME AS T, STAGE_LOCATION AS LOC,
                   TABLE_CATALOG_NAME || '.' || TABLE_SCHEMA_NAME || '.' || TABLE_NAME AS TARGET_NAME,
                   IFF(PIPE_NAME IS NULL, NULL, PIPE_CATALOG_NAME || '.' || PIPE_SCHEMA_NAME || '.' || PIPE_NAME) AS VIA,
                   UPPER(REPLACE(STATUS, ' ', '_')) AS ACTION, FILE_SIZE, ROW_COUNT
            FROM {AU}.COPY_HISTORY WHERE LAST_LOAD_TIME >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ{end}),
        G AS (
            SELECT L::DATE AS DAY, LOC, TARGET_NAME, VIA, ACTION, HOUR(L) AS HR, COUNT(*) AS N, SUM(FILE_SIZE) AS B,
                   SUM(ROW_COUNT) AS R, MAX(T) AS LAST_AT
            FROM C GROUP BY 1, 2, 3, 4, 5, 6),
        M AS (
            SELECT G.*, CASE WHEN U.STAGE IS NOT NULL THEN U.STAGE WHEN STARTSWITH(G.LOC, '@~') OR STARTSWITH(G.LOC, '@%')
                                  OR NOT (STARTSWITH(G.LOC, '@') OR CONTAINS(G.LOC, '://')) THEN G.TARGET_NAME
                             WHEN STARTSWITH(G.LOC, '@') THEN REPLACE(SPLIT_PART(SUBSTR(G.LOC, 2), '/', 1), '"', '')
                             ELSE G.LOC END AS STAGE,
                   CASE WHEN U.STAGE IS NOT NULL THEN 'stage' WHEN STARTSWITH(G.LOC, '@~') OR STARTSWITH(G.LOC, 'users')
                        THEN 'user stage' WHEN STARTSWITH(G.LOC, '@%') OR NOT (STARTSWITH(G.LOC, '@') OR CONTAINS(G.LOC, '://'))
                        THEN 'internal stage' ELSE 'stage' END AS KIND
            FROM G LEFT JOIN U ON STARTSWITH(G.LOC, U.URL)
            QUALIFY ROW_NUMBER() OVER (PARTITION BY G.DAY, G.LOC, G.TARGET_NAME, G.VIA, G.ACTION, G.HR
                                       ORDER BY LENGTH(U.URL) DESC NULLS LAST) = 1),
        S AS (
            SELECT DAY, STAGE, KIND, TARGET_NAME, VIA, ACTION, HR, SUM(N) AS N, SUM(B) AS B, SUM(R) AS R,
                   MAX(LAST_AT) AS LAST_AT
            FROM M GROUP BY 1, 2, 3, 4, 5, 6, 7)
        SELECT DAY, STAGE AS OBJECT_NAME, KIND, 'COPY' AS SOURCE, ACTION, TARGET_NAME, VIA, SUM(N) AS FILES,
               SUM(B) AS BYTES, SUM(R) AS ROWS_LOADED, MAX(LAST_AT) AS LAST_AT, OBJECT_AGG(HR::STRING, N::VARIANT) AS HOURS
        FROM S GROUP BY DAY, STAGE, KIND, TARGET_NAME, VIA, ACTION"""


def pipe_use_sql(since, until=None):
    """Snowpipe per pipe and UTC day from ACCOUNT_USAGE.PIPE_USAGE_HISTORY (365 days; external table auto-refresh too):
    files and bytes inserted, ACTION LOADED; the pipe's DB.SCHEMA.NAME from ACCOUNT_USAGE.PIPES (else its bare name);
    a pipe without a name (Iceberg metadata) is left out. since: first day read; until: the first day not read (a head
    read), else up to now. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    end = f" AND H.START_TIME < '{until} 00:00:00 +00:00'::TIMESTAMP_TZ" if until else ""
    return f"""WITH X AS (
            SELECT CONVERT_TIMEZONE('UTC', H.START_TIME) AS L, H.END_TIME AS T, H.FILES_INSERTED::NUMBER AS N,
                   H.BYTES_INSERTED AS B, COALESCE(P.PIPE_CATALOG || '.' || P.PIPE_SCHEMA || '.' || P.PIPE_NAME, H.PIPE_NAME) AS PIPE
            FROM {AU}.PIPE_USAGE_HISTORY H LEFT JOIN {AU}.PIPES P ON P.PIPE_ID = H.PIPE_ID
            WHERE H.START_TIME >= '{since} 00:00:00 +00:00'::TIMESTAMP_TZ{end} AND H.PIPE_NAME IS NOT NULL),
        G AS (SELECT L::DATE AS DAY, PIPE, HOUR(L) AS HR, SUM(N) AS N, SUM(B) AS B, MAX(T) AS LAST_AT FROM X GROUP BY 1, 2, 3)
        SELECT DAY, PIPE AS OBJECT_NAME, 'pipe' AS KIND, 'PIPE' AS SOURCE, 'LOADED' AS ACTION, NULL AS TARGET_NAME,
               NULL AS VIA, SUM(N) AS FILES, SUM(B) AS BYTES, NULL AS ROWS_LOADED, MAX(LAST_AT) AS LAST_AT,
               OBJECT_AGG(HR::STRING, N::VARIANT) AS HOURS
        FROM G GROUP BY DAY, PIPE"""


def files_plan(ext, stages, had, today, frm=None, au=True):
    """The Files reads (TBL_ACCESS_FILES): (the FILES_DAYS window's first day, {SOURCE: first day read}, [(SOURCE,
    object or None, sql)], note). As the activity read, per SOURCE, so a source that failed reads its own gap: an
    earlier read's rows (had: {SOURCE: (first day, last day)}) are kept up to the day before its last day, which is
    read again, and the head of a widened window (frm, head_end) is read once: by COPY and PIPE (ACCOUNT_USAGE; au:
    True, else why not) as a read of its own, by the per-object reads of a deep read (REGISTRATION per external table
    (ext: their names, a deep read's SHOW EXTERNAL TABLES; Snowflake keeps 30 days of registrations), DIRECTORY per
    stage with a directory table, FILES_MAX of each; none otherwise: their earlier rows stay) as one read from the window's start, one
    statement per database and FILES_BATCH objects (UNION ALL). today: the current date. The object of a plan row: the
    one read, a tuple for a batch (files_read reads a failed one again object by object), None for a read of the
    whole source, "" for a head read.
    The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    first, since, heads, sqls, why = today - timedelta(days=FILES_DAYS), {}, {}, [], [] if au is True else [au]
    for s in FILE_SOURCES:
        lo, hi = had.get(s) or (None, None)
        since[s] = max(first, hi - timedelta(days=1)) if hi else first
        heads[s] = head_end(first, since[s], frm, [lo] if lo else [])
        if heads[s] and s in ("REGISTRATION", "DIRECTORY"):
            since[s], heads[s] = first, None
    for s, fn, objs in (("REGISTRATION", registration_sql, ext), ("DIRECTORY", directory_sql, [n for n, _, on in stages if on])):
        by = {}  # one INFORMATION_SCHEMA per database: a batch never spans two
        for o in objs[:FILES_MAX]:
            by.setdefault(o.split(".")[0], []).append(o)
        for c in (v[i:i + FILES_BATCH] for v in by.values() for i in range(0, len(v), FILES_BATCH)):
            sqls.append((s, c[0], fn(c[0], since[s].isoformat())) if len(c) == 1 else
                        (s, tuple(c), " UNION ALL ".join(f"SELECT * FROM ({fn(o, since[s].isoformat())})" for o in c)))
        why += [f"{len(objs) - FILES_MAX} {s.lower()} reads past FILES_MAX={FILES_MAX} not made"] if len(objs) > FILES_MAX else []
    if au is True:
        urls = [(n, u) for n, u, _ in stages if u]
        sqls += [("COPY", None, copy_sql(since["COPY"].isoformat(), None, urls)),
                 ("PIPE", None, pipe_use_sql(since["PIPE"].isoformat()))]
        sqls += [("COPY", "", copy_sql(first.isoformat(), heads["COPY"].isoformat(), urls))] if heads["COPY"] else []
        sqls += [("PIPE", "", pipe_use_sql(first.isoformat(), heads["PIPE"].isoformat()))] if heads["PIPE"] else []
    return first, since, sqls, "; ".join(why) or None


def files_read(plan, since, run):
    """(plan, answers) of the Files reads: run ([sql] -> rows or the exception of each) of files_plan's plan, a batch
    (a tuple of objects) that failed read again one object at a time, so one unreadable object loses only itself.
    The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    fn, got = dict(REGISTRATION=registration_sql, DIRECTORY=directory_sql), run([q for _, _, q in plan])
    bad = [isinstance(r, Exception) and isinstance(p[1], tuple) for p, r in zip(plan, got)]
    redo = [(s, o, fn[s](o, since[s].isoformat())) for (s, c, _), b in zip(plan, bad) if b for o in c]
    return ([p for p, b in zip(plan, bad) if not b] + redo,
            [r for r, b in zip(got, bad) if not b] + (run([q for _, _, q in redo]) if redo else []))


def files_note(plan, got, text, why=None):
    """(source, note, {SOURCE: objects whose read failed, None = a read of the whole source, or a source not read}) of
    the Files reads: plan (files_plan) and each read's answer (rows, or the exception). A failed head read lacks only
    the older days, so the earlier rows are kept as after a good one (keeping them all would repeat the newer days).
    The same text is in access.py and SP_ACCESS_SNAPSHOT."""
    level = dict(COPY="ACCOUNT_USAGE", PIPE="ACCOUNT_USAGE", REGISTRATION="INFORMATION_SCHEMA", DIRECTORY="DIRECTORY")
    ok, bad, failed = set(), [], {}
    for (s, o, _), r in zip(plan, got):
        if isinstance(r, Exception):
            if o != "":
                failed.setdefault(s, set()).update(o if isinstance(o, tuple) else [o])
            bad.append(f"{s}: {text(r)}" if o is None else
                       f"{s} {', '.join(o) if isinstance(o, tuple) else o or 'older days'}: {text(r)}")
        else:
            ok.add(level[s])
    failed |= {s: {None} for s in FILE_SOURCES if s not in {p[0] for p in plan}}  # not read: its earlier rows stay
    more = [f"{len(bad) - 20} more reads failed"] if len(bad) > 20 else []
    return " + ".join(sorted(ok)) or "UNAVAILABLE", "; ".join(([why] if why else []) + bad[:20] + more) or None, failed


def head_end(first, since, frm, kept):
    """The first day not read of the head [first, it) an earlier read lacks, None when it lacks none: the window starts
    before the first day that read covered (frm, its SOURCES <step>_from; a wider window since), or, for a read without
    that record, before its earliest row (kept: the days of its rows), read once. Quiet days at the start are no head:
    frm is recorded, not guessed from the rows. The same text is in access.py and SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    end = min(date.fromisoformat(str(frm)[:10]) if frm else min(kept, default=since), since)
    return end if end > first else None


def use_start(old, now, frm=None):
    """(OBJECT_USE rows of an earlier read to keep, first Monday to read, the window's first Monday, the end of the head
    to read or None): the window is USE_DAYS back from now in whole ISO weeks; an earlier read is kept but for its last
    two weeks, which are read again (ACCESS_HISTORY lags up to 3 hours), so a refresh reads one or two weeks and gives
    the same rows as a read of every week; the weeks before the first one it covered (frm, head_end) are read too.
    SP_ACCESS_SNAPSHOT does the same in SQL."""
    first = monday(day(now) - timedelta(days=USE_DAYS))
    old = [x for x in old or [] if dated(x.get("WEEK"))]  # a row without a week is read again, not an error
    last = max((day(x["WEEK"]) for x in old or []), default=None)
    since = max(first, last - timedelta(days=7)) if last else first
    return ([x for x in old or [] if first <= day(x["WEEK"]) < since], since, first,
            head_end(first, since, frm, [day(x["WEEK"]) for x in old]))


LIN_KEY = ("OBJECT_NAME", "COLUMN_NAME", "SOURCE_NAME", "SOURCE_COLUMN", "HOW")
HOPS_SINCE = "2026-12-03"  # reads finished before this day counted joined sources as copies: read again whole
BASE_SINCE = "2026-12-16"  # activity reads finished before this day have no BASE rows (read through a view), no run-by,
# warehouse, rows or FILE rows (the day after the change, so a read the older code made on that day is not kept): read again whole


def hops_ok(at, since=HOPS_SINCE):
    """Whether a read that finished at `at` told joined sources apart from copies (by its time: an account without a
    join-only hop has no JOIN row, so the rows can't say); since=BASE_SINCE: whether it has BASE rows (one without a
    view read has none either). SP_ACCESS_SNAPSHOT checks the same."""
    try:
        return day(at).isoformat() >= since
    except ValueError:  # no time, or "now"
        return False


def lineage_start(old, now, at, frm=None):
    """(LINEAGE rows of an earlier read to keep, first day to read, the window's first day, the end of the head to read
    or None): the window is LINEAGE_DAYS back from now; a row holds only its last time seen, so the earlier rows still
    in the window are kept whole and the days from the one before their newest are read again (ACCESS_HISTORY lags up
    to 3 hours), and the days before the first one it covered (frm, head_end); lineage_merge folds them together. A
    read finished at `at` before joined sources were told apart from copies (hops_ok) is read again whole.
    SP_ACCESS_SNAPSHOT does the same in SQL."""
    first = day(now) - timedelta(days=LINEAGE_DAYS)
    old = [x for x in old or [] if hops_ok(at) and dated(x.get("LAST_USED"))]
    days = [day(x["LAST_USED"]) for x in old]
    old = [x for x in old if day(x["LAST_USED"]) >= first]
    last = max((day(x["LAST_USED"]) for x in old), default=None)
    since = max(first, last - timedelta(days=1)) if last else first
    return old, since, first, head_end(first, since, frm, days)


def lineage_merge(*parts):
    """LINEAGE rows of several reads as one: a row per LIN_KEY with its latest LAST_USED."""
    out = {}
    for x in (x for p in parts for x in p):
        k = tuple(x.get(c) for c in LIN_KEY)
        if k not in out or str(x.get("LAST_USED") or "") > str(out[k].get("LAST_USED") or ""):
            out[k] = x
    return list(out.values())


def activity_start(old, now, at, frm=None):
    """(rows of an earlier read to keep, first day to read, the window's first day, the end of the head to read or
    None): the window is ACTIVITY_DAYS back from now; an earlier read is kept up to the day before its last day, which
    is read again (ACCESS_HISTORY lags up to 3 hours), so a refresh reads only the days it lacks: those and the days
    before the first one it covered (frm, head_end: a window widened from 30 to 60 days); a read finished at `at`
    before BASE rows were read (BASE_SINCE, after HOPS_SINCE) is read again whole, so the hops and reads through views
    cover the window. SP_ACCESS_SNAPSHOT does the same in SQL."""
    first = day(now) - timedelta(days=ACTIVITY_DAYS)
    old = [x for x in old or [] if hops_ok(at, BASE_SINCE) and dated(x.get("DAY"))]
    last = max((day(x["DAY"]) for x in old or []), default=None)
    since = max(first, last - timedelta(days=1)) if last else first
    return ([x for x in old or [] if first <= day(x["DAY"]) < since], since, first,
            head_end(first, since, frm, [day(x["DAY"]) for x in old]))


def only(d, user):
    """Demo of mine() without Snowflake: one user's slice of a full data set."""
    build(d, builtin=True)
    seen = {r for s in starts(user, True) for p in down(s, user=True) for r in p[1:]}
    run = dict(RUN_ID="live", FINISHED_AT="now", SOURCES={"all": f"demo: {user}'s slice of the fake data",
                                                          "usage": "INFORMATION_SCHEMA"},
               NOTES={"usage": "demo: SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY not readable",
                      "applicable_roles": "demo: INFORMATION_SCHEMA.APPLICABLE_ROLES not readable"})
    return dict(run=run, GRANT=[g for g in d["GRANT"] if g["GRANTEE_ROLE"] in seen], TAG=[], POLICY=[], STREAM=[],
                **{t: [x for x in d.get(t) or [] if x["USER_NAME"] == user] for t in ("USER_ROLE", "USER", "USAGE", "OBJECT_USE")})


# ---------- lookups (filled by build) ----------

role_grants, user_grants, privs = [], [], []  # (granted role, grantee role), (role, user), (role, privilege, type, object)
holds, held_by, users_of, roles_of, profile, used = {}, {}, {}, {}, {}, {}
granted, on = {}, {}  # role -> [(privilege, type, object)], object -> [(role, privilege, type)]
roles, users, objects, kinds, run = [], [], [], {}, {}
tags, policies, sens = [], [], {}  # TAG rows, POLICY rows, sensitive(): object -> [(column, tag, value, origin)]
streams = {}  # stream -> source table (STREAM rows)
app_runs = {}  # Streamlit app -> its APP row (app_info: warehouse, compute pool, source)
deps, dep_of = {}, {}  # object -> {object it is built from: type}, object -> {object built on it: type} (DEPENDENCY rows)
cols_of = {}  # object -> its column names in order (COLUMN rows)
lin_in, lin_out = {}, {}  # object -> LINEAGE rows naming it as the object, as the source (column lineage)
HOPS = ("MOVE", "JOIN")  # a write's hops: MOVE copied from the source, JOIN only joined or filtered on it
moved_from, moved_to = {}, {}  # target -> {source: copy}, source -> {target: copy}: ACTIVITY MOVE rows, the same copy
# dict(queries, last, types {QUERY_TYPE}, roles) both ways
obj_use = {}  # user -> OBJECT_USE rows (ACCESS_HISTORY per object, week and READ / WRITE)
acts = []  # ACTIVITY rows (activity_sql: per day, user, role, client, object, action, statement): direct use only
file_cmds = []  # ACTIVITY FILE rows: LIST / REMOVE / PUT / GET / unload on a stage (QUERY_HISTORY), kept out of acts and rules
file_rows = []  # FILES rows (TBL_ACCESS_FILES): files registered, loaded, written and piped per object and day
file_link = {}  # (from, to) in data-flow order -> DEPENDENCY_TYPE of a LINK_TYPES row: stage -> external table, stage -> pipe -> table
copy_via = {}  # (source, target) of a copy hop -> {(RUN_KIND, RUN_BY, RUN_TASK): dict(queries, days, last)}: who ran the copies
thru = []  # ACTIVITY BASE rows: objects read through another one the query named (SOURCE), kept out of acts and rules
capped = set()  # start of every walk cut at MAX_HOPS; the UI clears it before a page and warns when it is not empty
db_roles = set()  # database roles, by their qualified name DB.ROLE
admin_links = {}  # admin role -> the roles granted to it: kept out of the walks (every custom role sits under SYSADMIN)
ROLE_ON = ("ROLE", "DATABASE_ROLE")  # GRANTED_ON of a role link (with USAGE): an account or a database role is held
memo = {}  # results that only depend on the data set (rule findings, ...), cleared by build()
hidden = []  # GRANT rows of Snowflake's built-in grants (builtin_grant) left out by build(builtin=False)
source = {}  # data: the dict build() got, builtin: its flag (what_if rebuilds from them)
KEEP_BUILT = int(os.environ.get("KEEP_BUILT", "3"))  # data sets kept built besides the loaded one (shared, My access, builtin=1)
built = {}  # (key, builtin) -> state() of a data set built before, with its cached results (memo)


def in_info_schema(name):
    """An INFORMATION_SCHEMA view or the schema itself (DB.INFORMATION_SCHEMA[.VIEW])."""
    return ".INFORMATION_SCHEMA" in (name or "").upper()


def is_builtin(name):
    return bool(BUILTIN_RE.match(name or ""))


def builtin_grant(g):
    """A GRANT row Snowflake makes itself: held by a built-in role, or PUBLIC's on a built-in role or object."""
    return is_builtin(g["GRANTEE_ROLE"]) or (g["GRANTEE_ROLE"] == "PUBLIC" and is_builtin(g["OBJECT_NAME"]))


def build(d, key=None, builtin=False):
    """Fill the module lookups from fake() or snapshot(). key: the same key as the last build skips the work (the app
    passes the run of the shared snapshot, so a rerun does not rebuild or recheck the rules). builtin: keep Snowflake's
    built-in grants (BUILTIN); left out by default, kept in hidden."""
    global roles, users, objects, run
    if key is not None and memo.get("key") == (key, builtin):
        return
    if (memo.get("key") or (None,))[0] is not None:  # keep the loaded one: switching back costs no rebuild
        built[memo["key"]] = state()
        while len(built) > KEEP_BUILT:
            built.pop(next(iter(built)))
    if key is not None and (key, builtin) in built:
        restore(built.pop((key, builtin)))
        return
    memo.clear()
    tidy(d)
    source.update(data=d, builtin=builtin)
    for x in (role_grants, user_grants, privs, holds, held_by, users_of, roles_of, profile, used, kinds, granted, on,
              capped, tags, policies, sens, streams, app_runs, deps, dep_of, cols_of, moved_from, moved_to, lin_in, lin_out, db_roles, hidden, obj_use,
              acts, thru, file_cmds, file_rows, file_link, copy_via, admin_links):
        x.clear()
    for g in d["GRANT"]:
        if not builtin and builtin_grant(g):
            hidden.append(g)
            continue
        if g["GRANTED_ON"] in ROLE_ON and g["PRIVILEGE"] == "USAGE":  # role inheritance; OWNERSHIP on a role is not
            # every custom role is also granted to SYSADMIN: kept apart (admin_links, admin_below) so admin roles
            # don't swallow every graph and walk; holding an admin role is kept and flagged in red
            if g["GRANTEE_ROLE"] not in ADMIN:
                role_grants.append((g["OBJECT_NAME"], g["GRANTEE_ROLE"]))
            else:
                admin_links.setdefault(g["GRANTEE_ROLE"], []).append(g["OBJECT_NAME"])
        else:
            k = ("FUTURE " if g["IS_FUTURE"] else "") + g["GRANTED_ON"]
            privs.append((g["GRANTEE_ROLE"], g["PRIVILEGE"], k, g["OBJECT_NAME"]))
            if g["GRANTED_ON"] not in ROLE_ON:  # OWNERSHIP on a role: it stays a role, not an object
                kinds[g["OBJECT_NAME"]] = k
        if g["GRANTED_ON"] == "DATABASE_ROLE":
            db_roles.add(g["OBJECT_NAME"])
        if "." in (g["GRANTEE_ROLE"] or ""):  # a grantee DB.ROLE: account role names have no dot (unless quoted)
            db_roles.add(g["GRANTEE_ROLE"])
    for g in d["UNOWNED"]:  # an object no role owns: listed, no holder
        if builtin or not is_builtin(g["OBJECT_NAME"]):
            kinds.setdefault(g["OBJECT_NAME"], g["GRANTED_ON"])
    user_grants.extend((g["ROLE_NAME"], g["USER_NAME"]) for g in d["USER_ROLE"])
    for child, parent in role_grants:
        holds.setdefault(parent, []).append(child)
        held_by.setdefault(child, []).append(parent)
    for role, user in user_grants:
        users_of.setdefault(role, []).append(user)
        roles_of.setdefault(user, []).append(role)
    for r, pv, k, o in privs:
        granted.setdefault(r, []).append((pv, k, o))
        on.setdefault(o, []).append((r, pv, k))
    profile.update({u["USER_NAME"]: u for u in d["USER"]})
    for u in d["USAGE"]:
        used.setdefault(u["USER_NAME"], []).append(u)
    roles = sorted({r for g in role_grants for r in g} | {p[0] for p in privs} | {g[0] for g in user_grants})
    users = sorted(set(roles_of) | set(profile))
    objects = sorted(kinds)
    run = d["run"]
    tags.extend(d["TAG"])
    policies.extend(d["POLICY"])
    streams.update({x["STREAM_NAME"]: x["SOURCE_NAME"] for x in d["STREAM"]})
    app_runs.update({x["APP_NAME"]: x for x in d["APP"] or []})
    for x in d["COLUMN"] or []:
        cols_of[x["OBJECT_NAME"]] = [c for c in str(x.get("COLUMN_LIST") or "").split(chr(31)) if c]
    for x in d["DEPENDENCY"] or []:  # OBJECT_DEPENDENCIES keeps rows of dropped objects: one not in the grants is left out
        o, r = x["OBJECT_NAME"], x["REFERENCED_NAME"]
        if o in kinds and o != r:
            deps.setdefault(o, {})[r] = spell(x["REFERENCED_TYPE"]) or "OBJECT"
            dep_of.setdefault(r, {})[o] = kinds[o]
            if x.get("DEPENDENCY_TYPE") in LINK_TYPES:
                file_link[(r, o)] = x["DEPENDENCY_TYPE"]
    for x in d["OBJECT_USE"] or []:
        if INFO_SCHEMA or not in_info_schema(x["OBJECT_NAME"]):
            obj_use.setdefault(x["USER_NAME"], []).append(x)
    olds = []  # LINEAGE MOVE rows: copy hops over LINEAGE_DAYS, added after the activity's detailed ones
    for x in d["LINEAGE"] or []:
        if not INFO_SCHEMA and (in_info_schema(x["OBJECT_NAME"]) or in_info_schema(x["SOURCE_NAME"])):
            continue
        if x["HOW"] in HOPS:
            olds.append(x)
            continue
        lin_in.setdefault(x["OBJECT_NAME"], []).append(x)
        lin_out.setdefault(x["SOURCE_NAME"], []).append(x)
    for x in d["ACTIVITY"] or []:
        o = x["OBJECT_NAME"]
        if not INFO_SCHEMA and in_info_schema(o):
            continue
        if x["ACTION"] == "BASE":
            thru.append(x)
            continue
        if x["ACTION"] == "FILE":
            file_cmds.append(x)
            continue
        if x["ACTION"] not in HOPS:
            acts.append(x)
            continue
        e = moved_from.setdefault(o, {}).get(x["SOURCE"]) or dict(queries=0, last="", types=set(), roles=set(), days=set(), joined=True)
        e["joined"] &= x["ACTION"] == "JOIN"  # joined: no written column ever came from it
        moved_from[o][x["SOURCE"]] = moved_to.setdefault(x["SOURCE"], {})[o] = e
        e["queries"] += int(x["QUERIES"] or 0)
        e["days"].add(str(x["DAY"])[:10])
        e["last"] = max(e["last"], str(x["LAST_USED"] or x["DAY"])[:16])
        e["types"].add(x["QUERY_TYPE"] or "?")
        e["roles"].add(x["ROLE_NAME"] or "?")
        v = copy_via.setdefault((x["SOURCE"], o), {}).setdefault(
            (x.get("RUN_KIND") or "direct", x.get("RUN_BY"), x.get("RUN_TASK")), dict(queries=0, days=set(), last=""))
        v["queries"] += int(x["QUERIES"] or 0)
        v["days"].add(str(x["DAY"])[:10])
        v["last"] = max(v["last"], str(x["LAST_USED"] or x["DAY"])[:16])
    file_rows.extend(d.get("FILES") or [])
    for x in olds:  # a copy older than the activity window: no statement type, role or count (older: True)
        o, s = x["OBJECT_NAME"], x["SOURCE_NAME"]
        e = moved_from.setdefault(o, {}).get(s) or dict(queries=0, last="", types=set(), roles=set(), days=set(), older=True, joined=True)
        e["joined"] &= x["HOW"] == "JOIN"
        moved_from[o][s] = moved_to.setdefault(s, {})[o] = e
        e["last"] = max(e["last"], str(x["LAST_USED"] or "")[:16])
    rules = tag_rules()
    for o in objects:
        hit = [t for t in tags_of(o) if tag_hit(rules, t[1], t[2])]
        if hit:
            sens[o] = hit
    memo["key"] = (key, builtin)  # only now: a build that stopped half way never counts as done


COLS = {t: [c.split()[0] for c in v.split(", ")][1:] for t, v in COLUMNS.items() if t != "RUN"}  # RUN_ID left out
QUIET = {"GRANT_OPTION", "GRANTED_BY"}  # columns some reads never give (fake data, My access): filled without a note
NEED = dict(GRANT=("GRANTEE_ROLE", "PRIVILEGE", "GRANTED_ON", "OBJECT_NAME"), USER_ROLE=("USER_NAME", "ROLE_NAME"),
            USER=("USER_NAME",), USAGE=("USER_NAME", "KIND", "NAME"), TAG=("OBJECT_NAME", "TAG_NAME"),
            POLICY=("POLICY_NAME",), STREAM=("STREAM_NAME",), OBJECT_USE=("USER_NAME", "OBJECT_NAME", "WEEK"),
            ACTIVITY=("DAY", "USER_NAME", "OBJECT_NAME", "ACTION"), APP=("APP_NAME",),
            DEPENDENCY=("OBJECT_NAME", "REFERENCED_NAME"), LINEAGE=("OBJECT_NAME", "SOURCE_NAME", "HOW"), COLUMN=("OBJECT_NAME",),
            FILES=("DAY", "OBJECT_NAME", "SOURCE", "ACTION"))  # a row without one of them is left out
SRC = dict(GRANT="grants", USER_ROLE="user_roles", USER="users", USAGE="usage", TAG="tags", POLICY="policies",
           STREAM="streams", OBJECT_USE="object_use", ACTIVITY="activity", APP="apps", DEPENDENCY="dependencies",
           LINEAGE="lineage", COLUMN="columns", FILES="files")  # each table's SOURCES / NOTES key
LONG = {"POLICY_BODY", "HOURS"}  # left out of the missing_names examples: a note stays short
ROW = dict(GRANT="grant", USER_ROLE="grant", USER="user", USAGE="usage", TAG="tag", POLICY="policy", STREAM="stream",
           OBJECT_USE="object use", ACTIVITY="activity", APP="app", DEPENDENCY="dependency",
           LINEAGE="column lineage", COLUMN="column list", FILES="files")  # each table's rows in the missing_names note


def hours(v):
    """An ACTIVITY row's HOURS as {hour text: queries}: a VARIANT comes back as JSON text; bad text or a null is none."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = None
    out = {}
    for h, n in (v.items() if isinstance(v, dict) else ()):
        try:
            if n is not None and 0 <= int(h) < 24:
                out[str(int(h))] = int(n)
        except (TypeError, ValueError):
            pass
    return out


def usable(t, r):
    """Whether row r of table t has what the walks need: its names, a day that parses, a known action."""
    if not all(r[c] for c in NEED[t]):
        return False
    if t == "LINEAGE":  # a column hop names its source column; a MOVE row (an object copy) has none
        return r["HOW"] in HOPS or bool(r["SOURCE_COLUMN"])
    if t == "FILES":
        return dated(r["DAY"])
    if t not in ("OBJECT_USE", "ACTIVITY"):
        return True
    return dated(r["DAY" if t == "ACTIVITY" else "WEEK"]) and (t == "OBJECT_USE" or r["ACTION"] in ("READ", "WRITE", "DDL", "BASE", "FILE")
                                                              or r["ACTION"] in HOPS and bool(r["SOURCE"]))


def spell(kind):
    """One spelling of an object type: GRANTS_TO_ROLES says EXTERNAL_TABLE, SHOW says EXTERNAL TABLE. Role links
    (ROLE, DATABASE_ROLE, APPLICATION_ROLE) keep theirs. The same in SP_ACCESS_SNAPSHOT (sql/1_setup.sql)."""
    return kind if not isinstance(kind, str) or kind.endswith("ROLE") else kind.replace("_", " ")


def tidy(d):
    """Data set d (fake, snapshot, live, mine), in place, in the shape build() reads: run a dict with SOURCES and NOTES,
    every table a list of rows with every column of sql/1_setup.sql (None where the read gave none), no row without
    the names and days the walks need. Missing, NULL or unreadable data gives empty results plus a note, never an
    error. An OPTIONAL table that is None stays None: use_state / act_state say the setup predates it. Once per data
    set and code version (_tidy): a restart or What if does not scan millions of rows again."""
    if d.get("_tidy") == tidy_stamp():
        return d
    run = d.get("run") if isinstance(d.get("run"), dict) else {}
    run = d["run"] = dict(run, SOURCES=run.get("SOURCES") if isinstance(run.get("SOURCES"), dict) else {},
                          NOTES=run.get("NOTES") if isinstance(run.get("NOTES"), dict) else {})
    gone, lacks, lone = {}, {}, list(d.get("UNOWNED") or [])  # lone: objects no role owns (inventory_rows), kept apart
    for t, cols in COLS.items():
        rows = d.get(t)
        if not isinstance(rows, list):
            d[t] = None if t in OPTIONAL else []
            if t not in OPTIONAL:
                run["SOURCES"][SRC[t]] = "UNAVAILABLE"
                run["NOTES"].setdefault(SRC[t], f"TBL_ACCESS_{t} not in the data read: shown empty")
            continue
        keep = []
        for r in rows:
            if isinstance(r, dict):
                for c in cols:
                    if c not in r:
                        r[c] = None
                        if c not in QUIET:
                            lacks.setdefault(t, set()).add(c)
                for c in NEED[t]:  # a name the walks sort and match on is text (VARCHAR is; a hand-made data set may not be)
                    if r[c] is not None and not isinstance(r[c], str) and c not in ("DAY", "WEEK"):
                        r[c] = str(r[c])
                if t == "GRANT":
                    r["GRANTED_ON"] = spell(r["GRANTED_ON"])  # older snapshots and Direct mode: one spelling, as the procedure writes
                if t in ("ACTIVITY", "FILES"):
                    r["HOURS"] = hours(r["HOURS"])
                if t == "ACTIVITY":
                    if r["ACTION"] == "DDL" and str(r["QUERY_TYPE"] or "").upper().startswith(LOOKS):
                        r["ACTION"] = "READ"  # ACCESS_HISTORY names the object of a DESCRIBE as "modified by DDL": it changes nothing
            if isinstance(r, dict) and usable(t, r):
                keep.append(r)
            elif t == "GRANT" and isinstance(r, dict) and r["PRIVILEGE"] == "OWNERSHIP" and r["OBJECT_NAME"] and r["GRANTED_ON"]:
                lone.append(r)  # listed as an object with no holder: no other code sees a grant row without a grantee
            else:
                gone.setdefault(t, []).append(r)
        if len(keep) < len(rows):
            d[t] = keep
    if gone:  # one None breaks every sort, a bad day every date: left out
        n = Counter()
        for t, rs in gone.items():
            n[ROW[t]] += len(rs)
        eg = [r for rs in gone.values() for r in rs][:3]
        run["NOTES"]["missing_names"] = (", ".join(f"{v} {k} row{'s' * (v != 1)}" for k, v in n.items())
                                         + " without a name, day or action left out, e.g. "
                                         + " | ".join(str({k: v for k, v in r.items() if v not in (None, False)
                                                           and k not in LONG} if isinstance(r, dict) else r)[:120]
                                                      for r in eg))
    if lacks and run.get("RUN_ID") not in ("live", "direct"):  # only the snapshot tables have a setup to run again
        run["NOTES"]["missing_columns"] = ("; ".join(f"TBL_ACCESS_{t} lacks {', '.join(sorted(c))}" for t, c in lacks.items())
                                           + ": those values are empty (run sql/1_setup.sql again)")
    d["UNOWNED"] = lone
    d["_tidy"] = tidy_stamp()
    return d


def builtin_info():
    """Snowflake's built-in grants left out by build(): dict(label, grants, roles [built-in roles], objects (count)),
    None when nothing is left out."""
    if not hidden:
        return None
    role_on = ROLE_ON + ("APPLICATION_ROLE",)
    rs = {g["OBJECT_NAME"] for g in hidden if g["GRANTED_ON"] in role_on} | {g["GRANTEE_ROLE"] for g in hidden} - {"PUBLIC"}
    return dict(label=BUILTIN_NODE, grants=len(hidden), roles=sorted(rs),
                objects=len({g["OBJECT_NAME"] for g in hidden if g["GRANTED_ON"] not in role_on}))


def builtin_on(o):
    """Built-in grants left out by build() on o or on its database and schema: dict(grants, roles [holding them]), None
    when there are none."""
    at = set(containers(o))
    gs = [g for g in hidden if g["OBJECT_NAME"] == o and g["GRANTED_ON"] not in ROLE_ON
          or (g["GRANTED_ON"], g["OBJECT_NAME"]) in at]
    return dict(grants=len(gs), roles=sorted({g["GRANTEE_ROLE"] for g in gs if g["GRANTEE_ROLE"]})) if gs else None


def cached(name, fn):
    """fn() once per data set (see build)."""
    if name not in memo:
        memo[name] = fn()
    return memo[name]


def kind_of(name):
    """user | admin | database | functional | technical | group | object. Group = any other role, PUBLIC included;
    database = a database role (DB.ROLE)."""
    if name in profile or name in roles_of:
        return "user"
    return role_kind(name)


def role_db(name):
    """The database of a database role (held as DB.ROLE in db_roles, qualified from its grant data), else None."""
    return name.split(".", 1)[0] if name in db_roles else None


def role_kind(name):
    """kind_of for a name known to be a role or object: a role named like a user is still a role."""
    if name in ADMIN:
        return "admin"
    if name in db_roles:
        return "database"
    if name.startswith(FUNC):
        return "functional"
    if name.startswith(TECH):
        return "technical"
    if name in kinds and name not in cached("rset", lambda: set(roles)):  # a set: called per drawn box and row
        return "object"
    return "group"


UTAG = " (user)"  # graph node id of a user named like a role: users and roles are separate namespaces


def uid(name, user):
    """Graph node id: name, or name + UTAG for a user whose name is also a role's, so both get their own box."""
    return name + UTAG if user and name in cached("rset", lambda: set(roles)) else name


def node_kind(n):
    """Kind of a graph node id (see uid): a bare name that is a role is the role, even when a user has that name."""
    if n.endswith(UTAG) and n[:-len(UTAG)] in cached("rset", lambda: set(roles)):
        return "user"
    return role_kind(n) if n in cached("rset", lambda: set(roles)) else kind_of(n)


def node_name(n):
    """The user or role name of a graph node id."""
    return n[:-len(UTAG)] if node_kind(n) == "user" and n.endswith(UTAG) else n


@functools.cache  # pure, and called for every grant a walk reaches
def priv_class(pv, kind=""):
    """read | write | own | use | manage | admin, for arrows and badges. manage: CREATE ..., MODIFY, OPERATE, APPLY ...
    (changes or runs objects without touching data); admin: account-level (MANAGE GRANTS, EXECUTE TASK, ...)."""
    k = (kind or "").replace("FUTURE ", "")
    if k == "ACCOUNT":
        return "admin"
    if pv == "OWNERSHIP":
        return "own"
    if pv.startswith(("CREATE ", "APPLY")) or pv in ("MODIFY", "OPERATE"):
        return "manage"
    if pv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "WRITE") or pv.startswith("ADD "):
        return "write"
    if pv in ("SELECT", "REFERENCES", "READ") or (pv == "USAGE" and k in ("DATABASE", "SCHEMA")):
        return "read"
    return "use"


CATS = {"usage": "Usage", "read": "Read", "write": "Write", "execute": "Execute", "own": "Own", "manage": "Manage",
        "hold": "Hold"}  # Privileges tabs, in this order


@functools.cache  # pure, and called for every grant a walk reaches
def priv_cat(pv, kind=""):
    """Privileges tab of a privilege: usage (USAGE / MONITOR on a database, schema, warehouse, ...), read, write,
    execute (USAGE on a function or procedure, EXECUTE ..., OPERATE on a task), own, manage (CREATE ..., MODIFY, account
    privileges, the rest), hold (USAGE on a database role: holding it; the roles reached are reach())."""
    k = (kind or "").replace("FUTURE ", "")
    c = priv_class(pv, k)
    if c == "own":
        return c
    if k in ROLE_ON:
        return "hold"
    if pv.startswith("EXECUTE ") or (pv == "USAGE" and k in ("FUNCTION", "PROCEDURE")) or (pv == "OPERATE" and k == "TASK"):
        return "execute"
    if c == "admin":
        return "manage"
    if pv in ("USAGE", "MONITOR") or c == "use":
        return "usage"
    return c if c in ("read", "write") else "manage"


KINDS = ("read", "dml", "ddl", "execute")  # the access-kind filter on Access, An object and Activity


def access_kind(pv, kind=""):
    """read | dml (changes rows) | ddl (owns, creates or alters) | execute (runs a function, procedure or task), else
    None (USAGE on a container or warehouse, a role held): the access-kind filter."""
    return {"read": "read", "write": "dml", "own": "ddl", "manage": "ddl", "execute": "execute"}.get(priv_cat(pv, kind))


def act_kind(action, query_type):
    """The access kind of an ACTIVITY row: a CALL is execute, else its action (READ, WRITE, DDL)."""
    return "execute" if (query_type or "").upper() == "CALL" else {"READ": "read", "WRITE": "dml", "DDL": "ddl"}.get(action)


def kinds_of(v):
    """The access kinds a page asks for (kinds=read,dml): a set, empty = all."""
    return {k for k in (v or "").split(",") if k in KINDS}


LEVELS = ("names", "read", "change", "own", "admin")  # access ladder, low to high power
RUN_TYPES = {"WAREHOUSE", "FUNCTION", "PROCEDURE", "TASK", "PIPE", "ALERT", "COMPUTE POOL", "INTEGRATION", "NOTEBOOK",
             "STREAMLIT", "SEQUENCE"}


@functools.cache  # pure, and called for every grant a walk reaches
def category(pv, kind=""):
    """Where a grant shows on the access screen: data (on the ladder), runnable (warehouses, functions, procedures,
    tasks), account (account privileges and CREATE / MODIFY on a database or schema), names (USAGE on a database or
    schema: can see names) or hold (a role held)."""
    k = (kind or "").replace("FUTURE ", "")
    if k == "ACCOUNT":
        return "account"
    if k in ROLE_ON:
        return "hold"
    if k in RUN_TYPES or priv_cat(pv, k) == "execute":
        return "runnable"
    if k in ("DATABASE", "SCHEMA"):
        return "names" if pv in ("USAGE", "MONITOR") else "data" if pv == "OWNERSHIP" else "account"
    return "data"


@functools.cache  # pure, and called for every grant a walk reaches
def level_of(pv, kind=""):
    """Ladder step of one privilege on a data object (None: not on the ladder, e.g. APPLY on a table)."""
    k = (kind or "").replace("FUTURE ", "")
    if k in ("DATABASE", "SCHEMA") and pv in ("USAGE", "MONITOR"):
        return "names"
    return {"own": "own", "write": "change", "read": "read"}.get(priv_class(pv, k))


CAT_RANK = ("data", "runnable", "account", "names")


def access_objects(rows, user=False):
    """One entry per object from grants() rows, at the highest ladder step any of its privileges gives ("admin" when a
    path runs through an admin role: build() drops the role links of admin roles, so one can only be the grant holder).
    path summary: first role after the subject (None: granted straight), grant holder of the shortest path, ways =
    distinct routes (every path, counted)."""
    by = {}
    for r in rows:
        c = category(r["privilege"], r["type"])
        if c == "hold":
            continue
        key = (r["object"], r["privilege"]) if c == "account" else (r["object"], "")  # each account power on its own
        x = by.setdefault(key, dict(object=r["object"], type=r["type"], database=r["database"], schema=r["schema"],
                                    category=c, rows=[]))
        x["rows"].append(r)
        if CAT_RANK.index(c) < CAT_RANK.index(x["category"]):  # an owned schema is data, its USAGE folds in
            x["category"] = c
    out = []
    for x in by.values():
        rs = sorted(x.pop("rows"), key=lambda r: (len(r["path"]), r["privilege"]))
        hs = {h for r in rs for h in r["holders"]}
        admin = any(h in ADMIN for h in hs) and (user or rs[0]["path"][0] not in ADMIN)  # a role's own grant is not "via"
        top, order = ladder([(r["privilege"], r["type"]) for r in rs], x["category"], x["type"], admin)
        best = rs[0]["path"]
        lists = {id(r["paths"]): r["paths"] for r in rs}  # rows of one holder and object share their path list
        most = max(r["count"] for r in rs)
        ways = most if most >= sum(map(len, lists.values())) else \
            max(most, len({tuple(p[:-1]) for ps in lists.values() for p in ps}))
        out.append(x | dict(level=top, privileges=order, path=best, first=best[1] if len(best) > 2 else None,
                            holder=best[-2], ways=ways, depth=depth(best[:-1], user), holders=sorted(hs)))
    return out


def ladder(pk, cat, typ, admin):
    """(level, privileges highest first) of one object's grants pk [(privilege, type)] in category cat."""
    top, order = ladder_of(frozenset(pk), cat, typ, admin)
    return top, list(order)


@functools.cache  # pure: a whole account has few distinct privilege sets
def ladder_of(pk, cat, typ, admin):
    steps = [level_of(pv, k) for pv, k in pk] if cat in ("data", "names") else []
    top = max((s for s in steps if s), key=LEVELS.index, default=None)
    if top and admin:
        top = "admin"
    return top, tuple(sorted({pv for pv, _ in pk}, key=lambda pv: (-LEVELS.index(level_of(pv, typ) or "names"), pv)))


def object_levels(keys, start, user=False):
    """access_objects() without paths, from the grants reached {(privilege, type, object): holders}: [dict(object,
    type, database, schema, category, level, privileges, holders)], in object order."""
    by = {}
    for (pv, k, o), hs in keys.items():
        c = category(pv, k)
        if c != "hold":
            x = by.setdefault((o, pv) if c == "account" else (o, ""), [[], set(), c])
            x[0].append((pv, k))
            x[1] |= hs
            if CAT_RANK.index(c) < CAT_RANK.index(x[2]):
                x[2] = c
    out = []
    for (o, _), (pk, hs, c) in sorted(by.items()):
        k = min(pk)[1]  # the first row's type, as grants() sorts them
        db, sc, _ = split_name(o, k)
        lv, order = ladder_of(frozenset(pk), c, k, any(h in ADMIN for h in hs) and (user or start not in ADMIN))
        out.append(dict(object=o, type=k, database=db, schema=sc, category=c, level=lv, privileges=list(order),
                        holders=hs))
    return out


def ladder_counts(objs):
    """Counts of data objects at each step or higher (read counts change and own too): one number per idea. usage:
    USAGE grants on databases and schemas (hidden by default, "can see names"). future: future-grant placeholders,
    not in the steps."""
    data = [x for x in objs if x["category"] == "data" and x["level"]]
    future = sum(x["type"].startswith("FUTURE") for x in data)  # placeholders, not objects: counted on their own
    data = [x for x in data if not x["type"].startswith("FUTURE")]
    at = lambda s: sum(LEVELS.index(x["level"]) >= LEVELS.index(s) for x in data)
    return dict(read=at("read"), change=at("change"), own=at("own"), admin=at("admin"), future=future,
                usage=sum(pv == "USAGE" and x["type"] in ("DATABASE", "SCHEMA") for x in objs for pv in x["privileges"]),
                runnable=sum(x["category"] == "runnable" for x in objs),
                account=sum(x["category"] == "account" for x in objs))


def reach_counts(name, user=False):
    """Search answers: ladder_counts() read / change / own from reach only (bfs, no path listing), so a search
    can answer for many hits at once. An object reached through an admin role (not the start) counts as admin."""
    hs, tainted = {}, set()
    for st in starts(name, user):
        for r, p in bfs(st).items():
            hs.setdefault(r, p)
    for r in hs:
        if r in ADMIN and r != name:
            tainted.update(bfs([r]))
    top = {}
    for h in hs:
        for pv, k, o in granted.get(h, []):
            if category(pv, k) == "data" and level_of(pv, k) and not k.startswith("FUTURE"):
                lv = "admin" if h in tainted else level_of(pv, k)
                if o not in top or LEVELS.index(lv) > LEVELS.index(top[o]):
                    top[o] = lv
    at = lambda s: sum(LEVELS.index(v) >= LEVELS.index(s) for v in top.values())
    return dict(read=at("read"), change=at("change"), own=at("own"))


OBJ_LEVELS = ("names", "use", "read", "change", "own", "admin")  # one object's steps: "use" = run it (a warehouse)


@functools.cache  # pure, and called for every grant a walk reaches
def obj_level(pv, kind=""):
    """Step of one privilege on the Who has access screen: the ladder (level_of), else own, change (MODIFY,
    OPERATE, CREATE ...: changes or runs the object) or use (USAGE on a warehouse, function ...)."""
    return level_of(pv, kind) or {"own": "own", "manage": "change"}.get(priv_class(pv, kind), "use")


def who_entry(name, rows, kind):
    """One user or role from its grantees() rows on one object: level (highest step), privileges (highest first),
    path (shortest of the highest step, name->...->holder->object), first (role after name; None when name holds the
    grant), holder, ways (distinct routes, counted), depth."""
    lv = lambda pv: OBJ_LEVELS.index(obj_level(pv, kind))
    rs = sorted(rows, key=lambda r: (-lv(r["privilege"]), len(r["path"]), r["privilege"]))
    best = rs[0]["path"]
    return dict(name=name, level=obj_level(rs[0]["privilege"], kind),
                privileges=sorted({r["privilege"] for r in rs}, key=lambda pv: (-lv(pv), pv)), path=best,
                first=best[1] if len(best) > 2 else None, holder=best[-2],
                ways=max(len({tuple(p[:-1]) for r in rs for p in r["paths"]}), max(r["count"] for r in rs)),
                depth=rs[0]["depth"])


def person(u, e, adm, ps=None):
    """A user's entry with status and login; a user holding an admin role that reaches the object (ps: its
    admin_ways_to() paths) is "admin", shown by the shortest path of the highest step user->...->admin role->...->holder->object."""
    if ps:
        step = lambda q: max((OBJ_LEVELS.index(obj_level(pv, k)) for h, pv, k in on.get(q[-1], []) if h == q[-2]), default=-1)
        ps = sorted(ps, key=lambda q: (-step(q), len(q), q))  # the route that gives the most
        pvs = [pv for h, pv, _ in on.get(ps[0][-1], []) if h == ps[0][-2]]
        e = e | dict(level="admin", path=ps[0], first=ps[0][1], holder=ps[0][-2], ways=len(ps),
                     depth=depth(ps[0][:-1], True), privileges=e.get("privileges") or sorted(set(pvs)))
    return e | dict(admin=adm.get(u, []), status=status(u), service=is_service(u), days=login_days(u))


def who_has(obj, kind=None):
    """Who has access to one object (screen 2): dict(people, roles), one who_entry each, highest step first. A user
    holding an admin role that reaches obj through its real links is "admin" (see person()). People also: admin (admin roles
    held), status, service, days (since the last login); roles: users (how many users reach the role). Both:
    blocked ("no schema USAGE", gap_word) when the privileges are there but USAGE on the database or schema is not:
    Snowflake refuses them, so they are not readers; else None."""
    k0 = kind or kinds.get(obj)
    by = {}
    for r in grantees(obj, kind):
        by.setdefault((r["grantee"], r["kind"] == "user"), []).append(r)
    adm, ways = admin_users(), admin_ways_to(obj, kind=kind)
    people = [person(n, who_entry(n, rs, k0), adm, ways.get(n)) for (n, u), rs in by.items() if u]
    people += [person(u, dict(name=u, privileges=[]), adm, ps) for u, ps in ways.items() if (u, True) not in by]
    roles = [who_entry(n, rs, k0) | dict(users=len(ups(n)[1])) for (n, u), rs in by.items() if not u]
    for e in people:
        e["blocked"] = gap_word(usage_gaps(e["name"], obj, True, k0))
    for e in roles:
        e["blocked"] = gap_word(usage_gaps(e["name"], obj, False, k0))
    rank = lambda e: (-OBJ_LEVELS.index(e["level"]), e["name"])
    return dict(people=sorted(people, key=rank), roles=sorted(roles, key=rank))


def admin_user_paths():
    """{user: its admin_holders() paths}: admin_paths(u, True) of every admin user without a walk each (who_has walked
    2,400 admin users on a big account), once per data set."""
    def make():
        out = {}
        for x, p in admin_holders():
            if from_user(p):
                out.setdefault(x, []).append(p)
        return out
    return cached("admin_user_paths", make)


def admin_access():
    """The Admin holders preset of screen 2: users and roles holding an admin role, as who_has() entries (privileges =
    the admin roles held, path = the shortest one to an admin role)."""
    ps = group(((x, from_user(p)), p) for x, p in admin_holders())
    out, adm, ways = dict(people=[], roles=[]), admin_users(), admin_ways()
    for (x, u), qs in sorted(ps.items()):
        e = dict(name=x, level="admin", privileges=sorted({q[-1] for q in qs}), path=qs[0], first=(qs[0][1:-1] or [None])[0],
                 holder=qs[0][-1], ways=ways[(x, u)], depth=depth(qs[0], u))
        if u:
            out["people"].append(person(x, e, adm))
        elif x not in ADMIN:
            out["roles"].append(e | dict(users=len(ups(x)[1])))
    return out


def same_paths(entries):
    """Entries with the same level, privileges, route after their own name and blocked in one group ("12 people via
    PUBLIC"), biggest first. Group: level, privileges, route (path without the first name), blocked, names."""
    gs = {}
    for e in entries:
        gs.setdefault((e["level"], tuple(e["privileges"]), tuple(e["path"][1:]), e.get("blocked")), []).append(e["name"])
    return sorted((dict(level=k[0], privileges=list(k[1]), route=list(k[2]), blocked=k[3], names=v) for k, v in gs.items()),
                  key=lambda g: (-len(g["names"]), -OBJ_LEVELS.index(g["level"]), g["route"]))


def column_view(obj, names):
    """Who sees each sensitive or masked column of obj in clear, over the users in names (data_view with any role
    they hold). Returns (columns, seen): column dict(column, tags, sensitive, policies, clear, masked, unknown [users]),
    seen {user: [dict(column, state, reason)]}."""
    ps, sc = policies_of(obj), set(sensitive_cols(obj))
    cols = {c: dict(column=c, tags=[], sensitive=c in sc, policies=[x["name"] for x in ps["columns"].get(c, [])],
                    clear=[], masked=[], unknown=[]) for c in sorted(sc | set(ps["columns"]))}
    seen = {}
    for u in names:
        for c in data_view(u, obj, True)["columns"]:
            if c["column"] in cols:
                x = cols[c["column"]]
                x["tags"] = c["tags"]
                x[c["state"] if c["state"] in ("clear", "masked") else "unknown"].append(u)
                seen.setdefault(u, []).append(dict(column=c["column"], state=c["state"], reason=c["reason"]))
    return list(cols.values()), seen


def tag_label(t, v):
    """"PRIVACY_CATEGORY=IDENTIFIER": tag (last name part) = value."""
    return f"{t.split('.')[-1]}={v}"


def future_label(o, kind):
    """"All future tables in SALES.CORE" for a future grant, else None."""
    if not (kind or "").startswith("FUTURE"):
        return None
    return f"All future {kind.split(' ', 1)[1].lower()}s in {o.rsplit('.', 1)[0]}"


NO_SPLIT = {"ACCOUNT", "WAREHOUSE", "ROLE", "USER", "INTEGRATION", "RESOURCE MONITOR", "COMPUTE POOL",
            "EXTERNAL VOLUME"}


def split_name(obj, kind=None):
    """(database, schema, own name) from OBJECT_NAME; account-level objects: ("", "", name). Role names never split."""
    k = (kind or kinds.get(obj) or "").replace("FUTURE ", "")
    if k == "DATABASE":
        return obj, "", obj
    if k == "SCHEMA" and "." in obj:
        db, sc = obj.split(".", 1)
        return db, sc, sc
    if k in NO_SPLIT or "." not in obj:
        return "", "", obj
    parts = obj.split(".", 2)
    return (parts[0], parts[1], parts[2]) if len(parts) == 3 else (parts[0], "", parts[1])  # future grant in a database


BLANK = "(blank name)"


def own_name(obj, kind=None):
    """split_name's own name for display: an empty one ("SALES.CORE.") shows as BLANK."""
    return split_name(obj, kind)[2] or BLANK


@functools.cache
def is_data(kind):
    """Tables and views (any flavour), not future grants: what sensitivity and rule 17 count."""
    return not kind.startswith("FUTURE") and ("TABLE" in kind or "VIEW" in kind)


def stop(path, limit):
    """True when path may not grow: depth limit reached, or MAX_HOPS (then recorded in capped)."""
    if limit is not None and len(path) - 1 >= limit:
        return True
    if len(path) - 1 >= MAX_HOPS:
        capped.add(path[0])
        return True
    return False


def down(path, limit=None, user=False):
    """Every simple path from path[-1] to the roles it holds, recursively (path itself included).
    limit: max hops from path[0] (None = every level). user: path[0] is a user, not a role, so a role of the same
    name is not on the path (users and roles are separate namespaces)."""
    if limit is not None and len(path) - 1 > limit:
        return
    yield path
    nxt = [r for r in holds.get(path[-1], []) if r not in path[user:]]
    if nxt and not stop(path, limit):
        for r in nxt:
            yield from down(path + [r], limit, user)


def up(path, limit=None):
    """Every simple path from path[-1] up to the roles and users that hold it. limit: max hops from path[0].
    A user ends a path as its graph node id (uid), so user X and role X holding the same role stay apart."""
    yield path
    nxt = [r for r in held_by.get(path[-1], []) if r not in path]
    us = users if path[-1] == "PUBLIC" else users_of.get(path[-1], [])  # every user holds PUBLIC; it is never listed
    if (nxt or us) and not stop(path, limit):
        for r in nxt:
            yield from up(path + [r], limit)
        for u in us:
            yield path + [uid(u, True)]


def bfs(path):
    """Shortest path from path[0] through path[-1] to every role path[-1] holds: {role: path}. Cheap, no path explosion."""
    best, todo = {path[-1]: path}, [path]
    while todo:
        nxt = []
        for p in todo:
            for r in holds.get(p[-1], []):
                if r not in best:
                    best[r] = p + [r]
                    nxt.append(p + [r])
        todo = nxt
    return best


def below(role):
    """bfs([role]), once per data set: rules 3 and 14 ask it for the same roles again and again."""
    return cached(("below", role), lambda: bfs([role]))


def users_through(name, user=False):
    """Users who reach a role (every user for PUBLIC); user=True: the user name itself."""
    return {name} if user else ups(name)[1]


def ups(role):
    """(roles that reach role, itself included; users who reach it), once per data set. Reach only, no paths, so
    big accounts stay fast."""
    def make():
        seen, todo, out = {role}, [role], set()
        while todo:
            r = todo.pop()
            out.update(users if r == "PUBLIC" else users_of.get(r, []))
            for p in held_by.get(r, []):
                if p not in seen:
                    seen.add(p)
                    todo.append(p)
        return seen, out
    return cached(("ups", role), make)


def best_paths(name, user=False):
    """{role: shortest path name->...->role} for every role name reaches, once per data set."""
    return cached(("best", name, user), lambda: paths_from(starts(name, user)))


def starts(name, user=False, default_only=False):
    """Start paths: [role], or [user, role] per granted role. default_only: one start, the shortest path to the user's
    default role (it may be inherited, not granted directly): only that role is in session, so no route through
    another granted role counts."""
    if not user:
        return [[name]]
    paths = [[name, r] for r in roles_of.get(name, [])]
    if default_only:
        dr = (profile.get(name) or {}).get("DEFAULT_ROLE")
        best = paths_from(paths).get(dr) if dr else None
        paths = [best] if best else []
    got = {r for p in paths for r in p[1:]}
    return paths + ([] if "PUBLIC" in got else [[name, "PUBLIC"]])  # every user holds PUBLIC; it is never listed


def walk(name, user=False, default_only=False, limit=None):
    """Every role path from a user or role: [name, ..., role]. limit: max depth (see depth())."""
    hops = None if limit is None else limit - (0 if user else 1)
    return [p for s in starts(name, user, default_only) for p in down(s, hops, user)]


def depth(chain, user):
    """Depth = number of roles in the chain from the start to the role holding the grant, holder included.
    A user is not a role, so ANALYST_01 > GRP_ANALYSTS > F_ANALYST > T_SALES_CORE_READ is 3, a grant holder alone is 1.
    The same on every page: grants, reach, held, grantees, matrix, object_stats, can."""
    return len(chain) - (1 if user else 0)


def depth_counts():
    """Home's chain depth: {"users" | "objects" | "schemas" | "databases": {depth: how many}}, each at its deepest:
    the longest shortest chain from a role granted to a user to a role holding a grant (on it, or inside it). One
    below() per role granted to users, as rule 14 (built-ins are not in granted; HIERARCHY=0: empty)."""
    def make():
        deep, top = {}, {}  # grant holder -> deepest depth reaching it; role granted to a user -> its deepest grant
        for r in users_of if HIERARCHY_ON else ():
            for x, p in below(r).items():
                if granted.get(x):
                    deep[x] = max(deep.get(x, 0), len(p))
                    top[r] = max(top.get(r, 0), len(p))
        obj, sc, db = {}, {}, {}
        for x, d in deep.items():
            for _, k, o in granted[x]:
                if not k.startswith("FUTURE") and k != "ACCOUNT":
                    obj[o] = max(obj.get(o, 0), d)
        for o, d in obj.items():
            b, s, _ = split_name(o)
            for m, n in ((db, b), (sc, s and f"{b}.{s}")):
                if n:
                    m[n] = max(m.get(n, 0), d)
        us = (max((top[r] for r in roles_of.get(u, []) if r in top), default=0) for u in users)
        return {k: dict(sorted(Counter(d for d in v if d).items()))
                for k, v in dict(users=us, objects=obj.values(), schemas=sc.values(), databases=db.values()).items()}
    return cached("depth_counts", make)


def chains(paths, up_paths=False):
    """Every depth of every node with its first chain: {node: {depth: chain}}. Down paths start at the selected
    user/role; up paths are grantee -> ... -> holder (no object), depth counted from the holder (= 1)."""
    out = {}
    for p in paths:
        u = node_kind(p[0]) == "user"
        for i, n in enumerate(p):
            d = (len(p) - i - (u and i == 0)) if up_paths else i + (not u)
            out.setdefault(n, {}).setdefault(d, p[i:] if up_paths else p[:i + 1])
    return out


# ---------- fast walks: path counts without enumerating, shortest by BFS, chains listed lazily (MAX_PATHS) ----------

def dag(sts, links=None):
    """Role links reachable from the start paths, minus the links that close a loop (depth-first back edges):
    {role: [child roles]}, in holds order (links=held_by: the walk up). Duplicate grant rows stay, so they count twice
    as in down()."""
    links = holds if links is None else links
    kids, state = {}, {}
    for s in sts:
        if s[-1] in state:
            continue
        state[s[-1]], kids[s[-1]] = 1, []
        stack = [(s[-1], iter(links.get(s[-1], [])))]
        while stack:
            v, it = stack[-1]
            r = next(it, None)
            if r is None:
                state[v] = 2
                stack.pop()
            elif state.get(r) != 1:  # 1 = on the current branch: the link closes a loop
                kids[v].append(r)
                if r not in state:
                    state[r], kids[r] = 1, []
                    stack.append((r, iter(links.get(r, []))))
    return kids


def loops():
    """Role loops (roles that hold each other, directly or through others): [sorted roles], once per data set.
    Snowflake refuses such grants, but a snapshot read during an IaC apply or a What if can hold one. Inside a loop
    the counted walks (dag drops the link that closes it) and the listed ones (down) can differ: the app warns."""
    def make():
        index, low, on_stack, stack, out, n = {}, {}, set(), [], [], 0
        for root in sorted(holds):
            if root in index:
                continue
            work = [(root, iter(holds.get(root, [])))]
            index[root] = low[root] = n
            n += 1
            stack.append(root)
            on_stack.add(root)
            while work:
                v, it = work[-1]
                w = next(it, None)
                if w is None:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[v])
                    if low[v] == index[v]:
                        comp = set()
                        while True:
                            x = stack.pop()
                            on_stack.discard(x)
                            comp.add(x)
                            if x == v:
                                break
                        if len(comp) > 1 or v in holds.get(v, []):
                            out.append(sorted(comp))
                elif w not in index:
                    index[w] = low[w] = n
                    n += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(holds.get(w, []))))
                elif w in on_stack:
                    low[v] = min(low[v], index[w])
        return sorted(out)
    return cached("loops", make)


def top_hop(hops):
    return MAX_HOPS if hops is None else min(hops, MAX_HOPS)


def counts(sts, kids, hops):
    """Number of paths from the start paths to every role, layer by layer (hop = len(path) - 1): {role: n}.
    Marks the start in capped when MAX_HOPS cuts paths, as down() does."""
    start = {}
    for s in sts:
        start.setdefault(len(s) - 1, {}).setdefault(s[-1], 0)
        start[len(s) - 1][s[-1]] += 1
    out, cur, top = {}, {}, top_hop(hops)
    for h in range(min(start, default=0), top + 1):
        for r, n in start.get(h, {}).items():
            cur[r] = cur.get(r, 0) + n
        if not cur and h >= max(start, default=0):
            break
        nxt = {}
        for v, n in cur.items():
            out[v] = out.get(v, 0) + n
            for r in kids[v]:
                nxt[r] = nxt.get(r, 0) + n
        if h == top and nxt and h == MAX_HOPS and (hops is None or hops > MAX_HOPS):
            capped.add(sts[0][0])
        cur = nxt
    return out


def shortest(sts, kids, hops):
    """Shortest path to every role (BFS over the same links as counts()): {role: path}."""
    best, top = {}, top_hop(hops)
    wait, todo = sorted(sts, key=len), []
    while todo or wait:
        n = len(todo[0]) if todo else len(wait[0])
        i = next((i for i, s in enumerate(wait) if len(s) > n), len(wait))
        todo, wait = wait[:i] + todo, wait[i:]  # a longer start (a default role's route) joins at its own hop
        nxt = []
        for p in todo:
            if p[-1] not in best:
                best[p[-1]] = p
                if len(p) - 1 < top:
                    nxt += [p + [r] for r in kids[p[-1]] if r not in best]
        todo = nxt
    return best


LAST_UPS = [None]  # (kids, its links reversed): reach() and grants() call listed() once per role on one walk


def ups_of(kids):
    """{role: [parent roles]} of a walk's links, kept for the last walk (holding kids keeps the identity check safe;
    one tuple read and written whole, as rule checks walk in threads)."""
    last = LAST_UPS[0]
    if last is not None and last[0] is kids:
        return last[1]
    ups = {}
    for v, rs in kids.items():
        for r in rs:
            ups.setdefault(r, []).append(v)
    LAST_UPS[0] = (kids, ups)
    return ups


def listed(sts, kids, hops, targets, cap=None):
    """Paths from the start paths to any role in targets, in down() order, at most cap (MAX_PATHS)."""
    cap, top = cap or MAX_PATHS, top_hop(hops)
    ups = ups_of(kids)
    keep, todo = set(targets), list(targets)  # roles that lead to a target
    while todo:
        for v in ups.get(todo.pop(), []):
            if v not in keep:
                keep.add(v)
                todo.append(v)
    out = []

    def go(p, i):
        if len(out) >= cap:
            return
        if p[-1] in targets:
            out.append(p)
        if len(p) - 1 < top:
            for r in kids[p[-1]]:
                if r in keep and r not in p[i:]:
                    go(p + [r], i)

    for s in sts:
        if s[-1] in keep:
            go(s, int(len(s) > 1))  # a user's start [user, role, ...]: a role named like the user is not on the path
    return out


def fast(name, user=False, default_only=False, limit=None):
    """The walk of name as (starts, links, counts, hops); limit: max depth (see depth())."""
    hops = None if limit is None else limit - (0 if user else 1)
    sts = [s for s in starts(name, user, default_only) if hops is None or len(s) - 1 <= hops]
    kids = dag(sts)
    return sts, kids, counts(sts, kids, hops), hops


def path_roles(name, user=False):
    """of(holders) -> every name on a path from name to one of the holders (name included), from the walk's links
    without listing paths (what grants() rows' paths hold, uncut by MAX_PATHS); one set per holder set, kept per walk."""
    def make():
        sts, kids, _, _ = fast(name, user)
        ups = ups_of(kids)
        head = {n for s in sts for n in s[:-1]}
        sets = {}

        def of(holders):
            k = frozenset(holders)
            if k not in sets:
                keep, todo = set(k), list(k)
                while todo:
                    for v in ups.get(todo.pop(), []):
                        if v not in keep:
                            keep.add(v)
                            todo.append(v)
                sets[k] = frozenset(keep | head)
            return sets[k]
        return of
    return cached(("path_roles", name, user), make)


def capped_paths(ps, count, best):
    """Shortest first; when the list is cut, the shortest path (best) is always in it."""
    if count > len(ps) and best not in ps:
        ps = ps[:-1] + [best]
    return sorted(ps, key=len)


def paths_note(row):
    """"first 200 of 1,234" when a row lists fewer chains than it has, else ""."""
    return f"first {len(row['paths'])} of {row['count']:,}" if row["count"] > len(row["paths"]) else ""


# ---------- counted walks to the holders of one grant: Can they?, Where to cut, Remove (paths counted, not listed) ----------

def holding(obj, ok):
    """Roles holding a privilege ok(privilege) on obj: {role: grant rows} (a duplicate row counts twice, as in grants())."""
    w = {}
    for r, pv, k in on.get(obj, []):
        if ok(pv):
            w[r] = w.get(r, 0) + 1
    return w


def tally(f, w):
    """The walk f = fast(...) to the holders w ({role: grant rows}): dict(sts, kids, cnt, hops, w (the holders it
    reaches), down {role: paths from it to a holder}, total (every path)). Counted over the role graph, never listed."""
    sts, kids, cnt, hops = f
    w = {h: n for h, n in w.items() if h in cnt}
    down = {}

    def dn(r):
        if r not in down:
            down[r] = w.get(r, 0) + sum(dn(c) for c in kids.get(r, []))
        return down[r]
    for r in kids:
        dn(r)
    return dict(sts=sts, kids=kids, cnt=cnt, hops=hops, w=w, down=down, total=sum(cnt[h] * n for h, n in w.items()))


def via_role(t, r, user):
    """Paths of tally t that pass through role r (r on a start path too: the default role's own route)."""
    return t["cnt"].get(r, 0) * t["down"].get(r, 0) + sum(t["down"].get(s[-1], 0) for s in t["sts"] if r in s[user:-1])


def via_link(t, x, y, user, first=False):
    """Paths of tally t that use the link x -> y: first: the grant of role y to the user x; y None: x's own grant."""
    if y is None:
        return t["cnt"].get(x, 0) * t["w"].get(x, 0)
    if first:
        return sum(t["down"].get(s[-1], 0) for s in t["sts"] if s[:2] == [x, y])
    on_start = sum(t["down"].get(s[-1], 0) for s in t["sts"] if (x, y) in zip(s[user:], s[user + 1:]))
    return on_start + t["cnt"].get(x, 0) * t["kids"].get(x, []).count(y) * t["down"].get(y, 0)


def first_short(t):
    """The first of the shortest paths of tally t in down() order (what sorting every path by length puts first)."""
    kids, ups, dist = t["kids"], {}, {h: 0 for h in t["w"]}
    for v, rs in kids.items():
        for r in rs:
            ups.setdefault(r, []).append(v)
    todo = list(dist)
    while todo:
        nxt = []
        for r in todo:
            for v in ups.get(r, []):
                if v not in dist:
                    dist[v] = dist[r] + 1
                    nxt.append(v)
        todo = nxt
    ok = [s for s in t["sts"] if s[-1] in dist]
    if not ok:
        return None
    p = list(min(ok, key=lambda s: len(s) + dist[s[-1]]))
    while dist[p[-1]]:
        p.append(next(r for r in kids[p[-1]] if dist.get(r) == dist[p[-1]] - 1))
    return p


def paths_to(t, obj):
    """Paths of tally t to obj (name->...->holder->obj), shortest first, at most MAX_PATHS with the shortest always in;
    t["total"] counts them all."""
    if not t["w"]:
        return []
    w, kids = t["w"], t["kids"]
    if loops():  # dag dropped the link that closes a loop: list over every link, as the walks did before
        kids = {v: [r for r in holds.get(v, []) if r in kids] for v in kids}
    ps = [q + [obj] for q in listed(t["sts"], kids, t["hops"], set(w)) for _ in range(w[q[-1]])][:MAX_PATHS]
    return capped_paths(ps, t["total"], first_short(t) + [obj]) if t["total"] > len(ps) else sorted(ps, key=len)


def first_path(t, obj):
    """The first path of tally t in down() order (removal and cut_points walk its links), with obj."""
    return listed(t["sts"], t["kids"], t["hops"], set(t["w"]), 1)[0] + [obj]


def reach_without(name, user, gone):
    """Roles name still reaches once the links in gone {(grantee, role)} are cut (the user's own grant of role r is
    (name, r)): reach only, so big accounts stay fast."""
    seen, todo = set(), []
    for s in starts(name, user):
        if s[-1] not in seen and not any(q in gone for q in zip(s, s[1:])):
            seen.add(s[-1])
            todo.append(s[-1])
    while todo:
        v = todo.pop()
        for r in holds.get(v, []):
            if r not in seen and (v, r) not in gone:
                seen.add(r)
                todo.append(r)
    return seen


def grant_keys(rs, skip=None):
    """{(privilege, object)} the roles rs hold, objects other than skip."""
    return {(pv, o) for r in rs for pv, k, o in granted.get(r, []) if o != skip}


# ---------- the walk up: who holds a role or a grant, counted, shortest by BFS, chains listed lazily (MAX_PATHS) ----------

def users_on(v):
    """Users holding role v straight (every user holds PUBLIC; it is never listed)."""
    return users if v == "PUBLIC" else users_of.get(v, [])


def up_walk(srcs, hops=None, user_hops=None):
    """The walk up from the roles srcs (a repeat counts twice) to every role and user holding them, as up() lists it,
    without listing: dict(rows {(name, is_user): (count, shortest up path src->...->grantee)}, paths(key): up paths
    of key, shortest first, at most MAX_PATHS with the shortest in). hops: max role hops; user_hops: max hops to a user
    (default hops)."""
    sts = [[r] for r in srcs]
    kids = dag(sts, held_by)
    uh = hops if user_hops is None else user_hops
    uhr = None if uh is None else uh - 1  # a user hangs off a role at most uh - 1 hops up
    rc, sp = counts(sts, kids, hops), shortest(sts, kids, hops)
    ru, su = (rc, sp) if uhr == hops else (counts(sts, kids, uhr), shortest(sts, kids, uhr))
    rows = {(v, False): (n, sp[v]) for v, n in rc.items()}
    uc, ub, on_u = {}, {}, {}  # on_u: user -> {role holding it straight: grant rows}
    for v, n in ru.items():
        for u in users_on(v):
            uc[u] = uc.get(u, 0) + n
            on_u.setdefault(u, {}).setdefault(v, 0)
            on_u[u][v] += 1
    for v, p in su.items():  # BFS order: the first user path found is the first shortest one up() lists
        for u in users_on(v):
            ub.setdefault(u, p + [uid(u, True)])
    rows.update({(u, True): (n, ub[u]) for u, n in uc.items()})

    def paths(key):
        x, u = key
        n, best = rows[key]
        if u:
            ts = on_u[x]
            ps = [p + [uid(x, True)] for p in listed(sts, kids, uhr, set(ts)) for _ in range(ts[p[-1]])][:MAX_PATHS]
        else:
            ps = listed(sts, kids, hops, {x})
        return capped_paths(ps, n, best) if n > len(ps) else sorted(ps, key=len)
    return dict(rows=rows, paths=paths)


def up_only_via(srcs, key, avoid):
    """True when every up path from srcs to key = (name, is_user) passes through role avoid (reach without it)."""
    x, u = key
    seen = set(srcs) - {avoid}
    todo = list(seen)
    while todo:
        v = todo.pop()
        if (u and x in users_on(v)) or (not u and v == x):
            return False
        for g in held_by.get(v, []):
            if g not in seen and g != avoid:
                seen.add(g)
                todo.append(g)
    return True


# ---------- graph inputs (the React graph, web/src/components/Graph.tsx): lanes, edges, notes; one box per node at its shortest depth ----------

def notes(ch, nodes, word="D{}"):
    """{node: (badge, tooltip)}: badge "D2 · also D3" when a node is reached at more than one depth; the tooltip
    lists every depth with its chain."""
    out = {}
    for n in nodes:
        ds = sorted(ch.get(n, {}))
        if ds:
            more = ", ".join(word.format(d) for d in ds[1:]) if len(ds) < 5 else \
                f"{word.format(ds[1])}…{word.format(ds[-1])}"  # a short badge; the tooltip has every depth
            badge = word.format(ds[0]) + " · also " + more if len(ds) > 1 else ""
            out[n] = (badge, "\n".join(f"{word.format(d)}: {' > '.join(ch[n][d])}" for d in ds))
    return out


def role_links(paths):
    """Role -> role links of paths that end at a role ("inherits")."""
    return list(dict.fromkeys((p[i], p[i + 1]) for p in paths for i in range(len(p) - 1)))


def priv_links(rows):
    """Holder -> object links, one per privilege (the graph merges one class into one line): rows with privilege,
    type, paths (...->holder->object)."""
    return list(dict.fromkeys((p[-2], p[-1], priv_class(r["privilege"], r["type"]), r["privilege"])
                              for r in rows for p in r["paths"]))


def by_depth(nodes, depth_of, word, order):
    """[(label, names)] one lane per depth; order: depths left to right."""
    return [(word.format(d), sorted(n for n in nodes if depth_of.get(n) == d)) for d in order]


def down_graph(start, rows, walked=(), user=None):
    """User page / Can they? graph: grants() rows (as shown) + walk() paths of roles without grants. user: start is a
    user (None: kind_of). Returns (lanes, edges, notes) or None when nothing is reached."""
    user = kind_of(start) == "user" if user is None else user
    sid = uid(start, user)
    part = [[sid] + x[1:] for x in [x[:-1] for r in rows for x in r["paths"]] + list(walked)]
    if not part:
        return None
    ch = chains(part)
    d = {n: min(v) for n, v in ch.items()}
    nodes = set(d) - {sid}
    objs = list(dict.fromkeys(r["object"] for r in rows))
    first = 1 if user else 2  # a role start is depth 1 itself
    lanes = ([("User" if user else "Role", [sid])]
             + by_depth(nodes, d, "Depth {}", range(first, max([d[n] for n in nodes] + [0]) + 1))
             + [("Object" if len(objs) == 1 else "Objects", objs)])
    return lanes, role_links(part) + priv_links(rows), notes(ch, nodes)


def object_graph(obj, kind, shown, users):
    """Object page graph: grantees() rows as shown and the users drawn. Lanes follow the chain (a role sits right of
    every user or role holding it: longest chain from a start), so every line runs left to right; badges give the
    depth from the start as on every page, plus "also grant holder" on a holder that also holds roles drawn here.
    Returns (lanes, edges, notes) or None."""
    paths = [tagged(x[:-1], row["kind"]) for row in shown for x in row["paths"]]
    if not paths:
        return None
    links = role_links(paths)
    users = [uid(u, True) for u in users]
    lane = {}
    for p in paths:
        for i, n in enumerate(p):
            lane.setdefault(n, 0 if i == 0 and node_kind(n) == "user" else 1)
    for _ in lane:  # longest chain; at most one pass per node, so a loop can't hang it
        moved = False
        for x, y in links:
            if lane[y] <= lane[x]:
                lane[y], moved = lane[x] + 1, True
        if not moved:
            break
    nodes = set(lane) - set(users)
    lanes = ([("Users", [u for u in users if u in lane])]
             + by_depth(nodes, lane, "Depth {}", range(1, max([lane[n] for n in nodes] + [0]) + 1)) + [("Object", [obj])])
    edges = links + priv_links([dict(privilege=x["privilege"], type=kind, paths=x["paths"]) for x in shown])
    out = notes(chains(paths), nodes)
    for n in {p[-1] for p in paths} & {x for x, _ in links}:
        badge, tip = out.get(n, ("", ""))
        out[n] = (" · ".join(filter(None, [badge, "also grant holder"])),
                  "\n".join(filter(None, [tip, f"Also a grant holder: its own grant on {obj}, besides the roles it holds."])))
    return lanes, edges, out


def tagged(p, kind):
    """A path whose start has this kind, with the start as its graph node id (uid)."""
    return [uid(p[0], kind == "user")] + p[1:]


def role_graph(role, up_rows, writes=()):
    """Role page graph: held() rows as shown (up), the role, what it holds (down) and the stray writes of a read-only
    role (writes: readonly_writes(role) rows). Lanes by depth, as in held(): the role is D1, a role holding it D2, ...;
    users in their own lane on the left. Returns (lanes, edges, notes, selected lane)."""
    paths = [tagged(x, row["kind"]) for row in up_rows for x in row["paths"]]
    ch = chains(paths, True)
    d = {n: min(v) for n, v in ch.items()}
    us = sorted(n for n in d if n != role and node_kind(n) == "user")
    nodes = set(d) - set(us) - {role}
    far = max([d[n] for n in nodes] + [1])
    hold, kids = holds_of(role), sorted(holds.get(role, []))
    objs = list(dict.fromkeys(h["object"] for h in hold)) + [BUILTIN_NODE] * (role == "PUBLIC" and bool(hidden))
    stray = [x for x in writes if x["inherited"] and x["holder"] in kids and x["object"] not in objs]
    lanes = ([("Users", us)] if us else []) + by_depth(nodes, d, "Depth {}", range(far, 1, -1))
    sel = len(lanes)
    lanes += [("Depth 1 · Selected role", [role]), ("Holds", kids + objs)]
    if stray:
        lanes.append(("Writes through held roles", list(dict.fromkeys(x["object"] for x in stray))))
    edges = role_links(paths) + [(role, x) for x in kids] + list(dict.fromkeys(
        (role, h["object"], h["cls"], h["privilege"]) for h in hold))
    edges += [(role, BUILTIN_NODE, "use", "USAGE")] * (BUILTIN_NODE in objs)
    edges += [(x["holder"], x["object"], priv_class(pv, kinds.get(x["object"], "")), pv) for x in stray
              for pv in x["privileges"]]
    return lanes, edges, notes(ch, nodes), sel


def access_of(name, user=False, default_only=False, limit=None):
    """Privileges of a user or role: rows (privilege, type, object, path user->...->role)."""
    return [(pv, k, o, p) for p in walk(name, user, default_only, limit) for pv, k, o in granted.get(p[-1], [])]


def admin_paths(name, user=False, default_only=False, limit=None):
    """Paths from a user or role to the admin roles it holds: per admin role at most MAX_PATHS, shortest first (one
    shared cap would let 200 paths to SYSADMIN hide ACCOUNTADMIN)."""
    sts, kids, cnt, hops = fast(name, user, default_only, limit)
    best = shortest(sts, kids, hops)
    return [p for r in sorted(ADMIN & cnt.keys() - {name})
            for p in capped_paths(listed(sts, kids, hops, {r}), cnt[r], best[r])]


ADMIN_POWER = {"ACCOUNTADMIN": "reaches what SYSADMIN and SECURITYADMIN reach, plus its own grants",
               "SYSADMIN": "reaches the roles granted to it", "SECURITYADMIN": "can grant itself anything (MANAGE GRANTS)",
               "USERADMIN": "manages users and roles", "ORGADMIN": "manages the organization's accounts"}


def admin_below(role):
    """{role: shortest path role->...->it} an admin role reaches through its real links (admin_links: ACCOUNTADMIN ->
    SYSADMIN, SECURITYADMIN; SYSADMIN -> the roles granted to it), then the walks' links; itself included. Once per
    data set: no admin role reaches every object, only what is granted to it or below it."""
    def make():
        best, todo = {role: [role]}, [[role]]
        while todo:
            nxt = []
            for p in todo:
                for r in admin_links.get(p[-1], []) + holds.get(p[-1], []):
                    if r not in best:
                        best[r] = p + [r]
                        nxt.append(p + [r])
            todo = nxt
        return best
    return cached(("admin_below", role), make)


def admin_via(obj, privs=None, kind=None):
    """{admin role: shortest path role->...->holder->obj} of the admin roles that reach a grant on obj (privilege in
    privs, None = any; of type kind, None = any) through their real links (admin_below)."""
    hs = {r for r, pv, k in on.get(obj, []) if (privs is None or pv in privs) and kind in (None, k)}
    # two holders equally near: the one that gives the most, never whichever comes first out of a set
    gives = lambda h: max((OBJ_LEVELS.index(obj_level(pv, k)) for r, pv, k in on[obj] if r == h), default=-1)
    out = {}
    for r in sorted(ADMIN & set(admin_links) | ADMIN & hs):
        b = admin_below(r)
        p = min((b[h] for h in hs if h in b), key=lambda q: (len(q), -gives(q[-1]), q), default=None)
        if p:
            out[r] = p + [obj]
    return out


def admin_objects(role):
    """Data and runnable objects an admin role reaches through its real links (admin_below); names, roles, users owned
    and account privileges (red on their own) left out: nothing for SECURITYADMIN, USERADMIN, ORGADMIN unless something
    is granted to them."""
    return cached(("admin_objects", role), lambda: {o for r in admin_below(role) for pv, k, o in granted.get(r, [])
                                                    if category(pv, k) in ("data", "runnable") and k != "USER"})


def admin_can(name, obj, user=False, privs=None):
    """Paths name->...->admin role->...->holder->obj through the real links of the admin roles name holds (or is, a
    role): privs the privileges asked (OWNERSHIP implies them; None = any), shortest first, at most MAX_PATHS."""
    via = admin_via(obj, privs and set(privs) | {"OWNERSHIP"})
    ps = admin_paths(name, user) + ([[name]] if not user and name in ADMIN else []) if via else []
    return sorted((p + via[p[-1]][1:] for p in ps if p[-1] in via), key=len)[:MAX_PATHS]


def held_admin(name, user=False):
    """The admin roles a user (admin_users) or a role (itself, or one it holds) reaches."""
    return admin_users().get(name, []) if user else [r for r in bfs([name]) if r in ADMIN]


def admin_readers(obj, privs=None, kind=None):
    """{user: [admin roles]}: the users holding an admin role (admin_users) that reaches obj (admin_via)."""
    via = admin_via(obj, privs, kind)
    return {u: [r for r in rs if r in via] for u, rs in admin_users().items() if any(r in via for r in rs)}


def admin_ways_to(obj, privs=None, kind=None):
    """{user: paths user->...->admin role->...->holder->obj, shortest first}: how each admin user reaches obj
    through the real links of an admin role it holds (admin_via)."""
    via, out = admin_via(obj, privs, kind), {}
    for u, ps in admin_user_paths().items() if via else ():
        qs = sorted((p + via[p[-1]][1:] for p in ps if p[-1] in via), key=len)
        if qs:
            out[u] = qs
    return out


def account_privs(name, user=False, default_only=False, limit=None):
    """Account-level privileges (MANAGE GRANTS, CREATE DATABASE, ...): rows (privilege, path), at most MAX_PATHS
    paths."""
    acct = account_grants()
    sts, kids, cnt, hops = fast(name, user, default_only, limit)
    return [(pv, p) for p in listed(sts, kids, hops, cnt.keys() & acct.keys()) for pv in acct[p[-1]]]


def account_grants():
    """{role: [account-level privilege, in granted order]}, once per data set: a big role has 100k grants to scan."""
    def make():
        out = {}
        for r, gs in granted.items():
            for pv, k, _ in gs:
                if k == "ACCOUNT":
                    out.setdefault(r, []).append(pv)
        return out
    return cached("account_grants", make)


def admin_holders():
    """Users and roles holding an admin role: rows (grantee, path grantee->...->admin role), at most MAX_PATHS paths
    per grantee and admin role (admin_ways counts them all), once per data set."""
    def make():
        out = []
        for r in sorted(ADMIN):
            w = up_walk([r])
            ps = [(x, u, p) for x, u in w["rows"] if (x, u) != (r, False) for p in w["paths"]((x, u))]
            out += [(x, p[::-1]) for x, u, p in sorted(ps, key=lambda q: up_order(q[2], q[0], q[1]))]
        return out
    return cached("admin_holders", make)


def up_order(p, x, user):
    """Sort key of an up path p (src->...->grantee x) in the order up() lists them: each step's place among the
    holders, a role's users after the roles holding it."""
    roles = p[:-1] if user else p
    key = tuple(held_by[a].index(b) for a, b in zip(roles, roles[1:]))
    return key + ((len(held_by.get(roles[-1], [])) + users_on(roles[-1]).index(x),) if user else ())


def admin_ways():
    """{(grantee, is_user): paths to any admin role}, counted."""
    out = {}
    for r in sorted(ADMIN):
        for (x, u), (n, _) in up_walk([r])["rows"].items():
            if (x, u) != (r, False):
                out[(x, u)] = out.get((x, u), 0) + n
    return out


def up_rows(r):
    """up_walk([r])["rows"], once per data set."""
    return cached(("up", r), lambda: up_walk([r])["rows"])


def firsts(x, h):
    """The roles user x holds straight (PUBLIC too) that reach role h: the second step of x's paths to h."""
    f = memo.setdefault("firsts", {})
    if (x, h) not in f:
        f[(x, h)] = {g for g in roles_of.get(x, []) + ["PUBLIC"] if g in ups(h)[0]}
    return f[(x, h)]


def who_users(obj, kind=None):
    """The users of who_can(obj, kind), counted instead of listed: {(user, privilege): dict(path (the shortest,
    user->...->holder, as who_can() and a sort by length give it), firsts (their granted roles on any path), count)},
    in who_can() order."""
    out = {}
    for r, pv, k in on.get(obj, []):
        if kind not in (None, k):
            continue
        for (x, u), (n, p) in up_rows(r).items():
            if not u:
                continue
            e, q = out.get((x, pv)), p[::-1]
            if e is None:
                out[(x, pv)] = dict(path=q, firsts=set(firsts(x, r)), count=n)
            else:
                e["path"] = q if len(q) < len(e["path"]) else e["path"]
                e["firsts"] |= firsts(x, r)
                e["count"] += n
    return out


def from_user(path):
    """path grantee->...->role (from up()) starts at a user, not at a role of the same name (see uid)."""
    return len(path) > 1 and path[0] not in cached("rset", lambda: set(roles))


def who_can(obj, kind=None, limit=None):
    """Who has which privilege on obj (of type kind): rows (grantee, privilege, path grantee->...->holder).
    limit: max depth (grant holder = 1, see depth())."""
    rows = [(node_name(p[-1]), pv, p[::-1]) for r, pv, k in on.get(obj, []) if kind in (None, k) for p in up([r], limit)]
    return [x for x in rows if limit is None or depth(x[2], from_user(x[2])) <= limit]


def group(items):
    """[(key, path)] -> {key: [paths, shortest first]}."""
    out = {}
    for key, p in items:
        out.setdefault(key, []).append(p)
    return {key: sorted(ps, key=len) for key, ps in out.items()}


# ---------- users: status, dormancy ----------

def when(v):
    """Timestamp from Snowflake (datetime) or fake/DuckDB text; None for empty."""
    if v in (None, "", "now"):
        return None
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.strip()[:19].replace("T", " "))
        except ValueError:  # text Snowflake or an older copy gave that is no time: unknown
            return None
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)
    return datetime(v.year, v.month, v.day) if isinstance(v, date) else None


def ref_time():
    """Dormancy is measured from the run's FINISHED_AT, not the wall clock."""
    return when((run or {}).get("FINISHED_AT")) or datetime.now()


def login_days(u):
    """Days since the last login, None when the user never logged in; once per user and data set (every status and
    dormancy check asks it, and parsing two timestamps each time slowed pages that count thousands of readers)."""
    f = memo.setdefault("login_days", {})
    if u not in f:
        last = when((profile.get(u) or {}).get("LAST_SUCCESS_LOGIN"))
        f[u] = None if last is None else (ref_time() - last).days
    return f[u]


def is_service(u):
    return (profile.get(u) or {}).get("TYPE") in ("SERVICE", "LEGACY_SERVICE") or is_runtime(u)


# Snowflake's own users that run a container-runtime Streamlit app: the app itself, never a viewer
RUNTIME = os.environ.get("RUNTIME_USERS", "STPLATSTREAMLIT*").split(",")
RUNTIME_RE = re.compile("|".join(fnmatch.translate(b) for b in RUNTIME))


def is_runtime(u):
    return bool(u) and bool(RUNTIME_RE.match(u))


def app_self(app, obj):
    """Whether obj is the app itself or its version stage (DB.SCHEMA."versioned_STREAMLIT_<name>_<id>"): the runtime
    describes and lists them all day, which is housekeeping, not a query for a viewer."""
    pre, _, name = app.rpartition(".")
    return obj == app or obj.startswith(f'{pre}."versioned_STREAMLIT_{name}_')


def is_disabled(u):
    return str((profile.get(u) or {}).get("DISABLED")).lower() == "true"


def login_unknown(u):
    """My access: the last login is not readable for yourself (and you are logged in now)."""
    return bool((profile.get(u) or {}).get("LOGIN_UNKNOWN"))


def is_dormant(u):
    """No login for DORMANT_DAYS, or never logged in."""
    d = login_days(u)
    return not login_unknown(u) and (d is None or d >= DORMANT_DAYS)


def status(u):
    """disabled | never | dormant | active."""
    if is_disabled(u):
        return "disabled"
    if login_unknown(u):
        return "active"
    if login_days(u) is None:
        return "never"
    return "dormant" if is_dormant(u) else "active"


def stale(u):
    """Disabled, or a person (not a service user) dormant or never logged in: the users rules 8 and 16 flag."""
    return is_disabled(u) or (not is_service(u) and status(u) != "active")


def split_users(names, admin=()):
    """KPI split: people (enabled persons), disabled, service (enabled service users), admin (only via admin roles)."""
    names = set(names)
    return dict(people=sorted(u for u in names if not is_disabled(u) and not is_service(u)),
                disabled=sorted(u for u in names if is_disabled(u)),
                service=sorted(u for u in names if is_service(u) and not is_disabled(u)),
                admin=sorted(set(admin) - names))


def used_roles(user):
    """Roles this user ran queries with (USAGE: 30 days, or 7 with the fallback): {role: dict(kind, queries, last_used)}."""
    return {u["NAME"]: dict(kind=u["KIND"], queries=u["QUERIES"], last_used=u["LAST_USED"])
            for u in used.get(user, []) if u["KIND"] in ("ROLE", "SECONDARY ROLE")}


# ---------- sensitive data: tags and policies ----------

def tag_rules():
    """SENSITIVE_TAGS -> {tag (last name part, upper): {values} or None (any value)}."""
    out = {}
    for x in filter(None, SENSITIVE_TAGS.split(",")):
        t, _, v = x.partition("=")
        out[t.strip().upper()] = {y.strip().upper() for y in v.split("|")} if v else None
    return out


def tag_hit(rules, tag, value):
    vals = rules.get(tag.split(".")[-1].upper(), False)
    return vals is None or (vals is not False and str(value).upper() in vals)


def tag_index():
    """TAG rows by OBJECT_NAME, each with its place in tags, once per data set: tags_of looks up three names
    instead of scanning every tag for every object."""
    def make():
        out = {}
        for i, t in enumerate(tags):
            out.setdefault(t["OBJECT_NAME"], []).append((i, t))
        return out
    return cached("tag_at", make)


def tags_of(obj):
    """Every tag on obj, inherited ones included: [(column|None, tag, value, origin)], in TAG order."""
    db, sc, _ = split_name(obj)
    at, out = tag_index(), []
    for _, t in sorted((x for n in dict.fromkeys((obj, f"{db}.{sc}", db)) for x in at.get(n, [])), key=lambda x: x[0]):
        o, dm = t["OBJECT_NAME"], t["DOMAIN"]
        if o == obj:
            origin = "inherited" if t.get("APPLY_METHOD") == "INHERITED" else \
                "on column" if dm == "COLUMN" else f"on {(kinds.get(obj) or 'table').lower()}"
        elif dm == "SCHEMA" and o == f"{db}.{sc}":
            origin = f"inherited from schema {o}"
        elif dm == "DATABASE" and o == db:
            origin = f"inherited from database {o}"
        else:
            continue
        out.append((t["COLUMN_NAME"] if dm == "COLUMN" else None, t["TAG_NAME"], t["TAG_VALUE"], origin))
    return out


def sensitive():
    """Sensitive tables and views: {object: [(column|None, tag, value, origin)]}, sensitive tags only (SENSITIVE_TAGS).
    A database/schema/table tag makes the whole object sensitive (column None)."""
    return {o: t for o, t in sens.items() if is_data(kinds.get(o, ""))}


def sensitive_cols(obj):
    """Sensitive column names of obj, [] when the whole object is sensitive (or it is not)."""
    return sorted({c for c, *_ in sens.get(obj, []) if c})


def tag_coverage():
    """Column tags against masking, one row per tag, once per data set: [dict(tag, name, values, columns, masked,
    sensitive, objects, listed, drives)], most columns first. masked = columns with a masking policy (on the column or
    through a tag, as policies_of); sensitive = columns whose value SENSITIVE_TAGS counts; listed = SENSITIVE_TAGS names
    the tag; drives = a policy is attached to the tag. A tag that masks columns but is not counted as sensitive leaves
    those columns out of the Sensitive data pages and rule 6."""
    def make():
        rules, (_, by_tag), cols = tag_rules(), policy_index(), {}
        for t in tags:
            if t["DOMAIN"] == "COLUMN" and t["COLUMN_NAME"] and is_data(kinds.get(t["OBJECT_NAME"], "")):
                cols.setdefault(t["TAG_NAME"], {}).setdefault(str(t["TAG_VALUE"]), set()).add((t["OBJECT_NAME"], t["COLUMN_NAME"]))
        ps = {o: policies_of(o)["columns"] for o in {o for vs in cols.values() for cs in vs.values() for o, _ in cs}}
        out = []
        for t, vs in cols.items():
            cs = set().union(*vs.values())
            hit = set().union(*(c for v, c in vs.items() if tag_hit(rules, t, v)))
            out.append(dict(tag=t, name=t.split(".")[-1], values=len(vs), columns=len(cs), masked=sum(c in ps[o] for o, c in cs),
                            sensitive=len(hit), objects=len({o for o, _ in cs}), listed=t.split(".")[-1].upper() in rules,
                            drives=t.upper() in by_tag))
        return sorted(out, key=lambda r: (-r["columns"], r["tag"]))
    return cached("tag_coverage", make)


def tag_gap():
    """Columns masked through a tag SENSITIVE_TAGS does not name, and not sensitive by any tag it does: each once
    (a column with several such tags counts once), once per data set."""
    def make():
        rules, (_, by_tag) = tag_rules(), policy_index()
        miss = {t for t in by_tag if t.split(".")[-1] not in rules}
        cols, hit = set(), set()
        for t in tags:
            if t["DOMAIN"] == "COLUMN" and t["COLUMN_NAME"] and is_data(kinds.get(t["OBJECT_NAME"], "")):
                c = (t["OBJECT_NAME"], t["COLUMN_NAME"])
                if t["TAG_NAME"].upper() in miss:
                    cols.add(c)
                if tag_hit(rules, t["TAG_NAME"], t["TAG_VALUE"]):
                    hit.add(c)
        ps = {o: policies_of(o)["columns"] for o in {o for o, _ in cols - hit}}
        return sum(c in ps[o] for o, c in cols - hit)
    return cached("tag_gap", make)


SQL_OK = {"IS_ROLE_IN_SESSION", "CURRENT_ROLE", "CURRENT_USER", "INVOKER_ROLE", "CURRENT_ACCOUNT", "IN", "AND", "OR",
          "NOT", "IFF", "IFNULL", "NVL", "NVL2", "COALESCE", "NULLIF", "SHA2", "SHA1", "MD5", "HASH", "LEFT", "RIGHT",
          "SUBSTR", "SUBSTRING", "CONCAT", "REGEXP_REPLACE", "REPLACE", "LENGTH", "LEN", "REPEAT", "TO_VARCHAR",
          "TO_CHAR", "TO_NUMBER", "TO_DATE", "CAST", "TRY_CAST", "UPPER", "LOWER", "TRIM", "DATE_TRUNC", "YEAR",
          "OBJECT_INSERT", "CURRENT_DATE", "CURRENT_TIMESTAMP", "WHEN", "THEN"}


ROLE_CHECK = re.compile(r"IS_ROLE_IN_SESSION|CURRENT_ROLE")
BARE = re.compile(r"^\(?\s*[A-Z_][A-Z0-9_$]*\s*\)?(\s*::\s*[A-Z_]+(\s*\([0-9, ]+\))?)?$")  # the column itself, maybe cast


def args_of(b, at):
    """The top-level arguments of the call whose "(" is at b[at]."""
    out, depth, cur, q = [], 0, "", False
    for ch in b[at + 1:]:
        if ch == "'":
            q = not q
        if not q and ch in "(" :
            depth += 1
        elif not q and ch == ")":
            if depth == 0:
                return out + [cur.strip()]
            depth -= 1
        if not q and ch == "," and depth == 0:
            out, cur = out + [cur.strip()], ""
            continue
        cur += ch
    return out + [cur.strip()]


def bare(v):
    """The column itself (maybe cast), not NULL."""
    return bool(BARE.match(v.strip())) and v.strip("() ") != "NULL"


def role_shows_value(b):
    """Whether every role check in a masking body leads to the column itself (an allow-list): CASE WHEN <role check>
    THEN <value> and IFF(<role check>, <value>, ...). A role check that leads to '***', NULL or a hash is a deny-list:
    the roles named are the masked ones, so they are no "sees clear"."""
    for cond, val in re.findall(r"WHEN\s+(.+?)\s+THEN\s+(.+?)(?=\s+WHEN\s|\s+ELSE\s|\s+END\b|$)", b, re.S):
        if ROLE_CHECK.search(cond) and not bare(val):
            return False
    for m in re.finditer(r"\bIFF\s*\(", b):
        xs = args_of(b, m.end() - 1)
        if len(xs) >= 2 and ROLE_CHECK.search(xs[0]) and not bare(xs[1]):
            return False
    return True


@functools.lru_cache(maxsize=4096)  # the same policy text on thousands of columns; read only, never changed
def clear_for(body):
    """Roles that see a masking policy's value in clear (or a row policy's rows), from the policy text, not evaluated.
    Returns (roles, exact): roles {role: "session" (IS_ROLE_IN_SESSION, hierarchy-aware) | "primary" (CURRENT_ROLE)};
    exact False when the body also checks the user or account. None = cannot derive (subquery, mapping table,
    UDF, database roles)."""
    if not body:
        return None
    b = body.upper()
    if re.search(r"\bSELECT\b|IS_DATABASE_ROLE_IN_SESSION|\w+\.\w+\s*\(", b):
        return None
    if set(re.findall(r"([A-Z_][A-Z0-9_$]*)\s*\(", b)) - SQL_OK:
        return None
    if re.search(r"\bNOT\b", b) or not role_shows_value(b):  # a deny-list: the roles named are the masked ones
        return None
    out = {r: "session" for r in re.findall(r"IS_ROLE_IN_SESSION\s*\(\s*'([^']+)'", b)}
    for m in re.finditer(r"CURRENT_ROLE\s*\(\s*\)\s*(?:=\s*'([^']+)'|IN\s*\(([^)]*)\))", b):
        for r in [m.group(1)] if m.group(1) else re.findall(r"'([^']+)'", m.group(2)):
            out.setdefault(r, "primary")
    return out, not re.search(r"CURRENT_USER|INVOKER_ROLE|CURRENT_ACCOUNT", b)


def pol(p, via=None):
    return dict(name=p["POLICY_NAME"], kind=p["POLICY_KIND"], body=p["POLICY_BODY"], args=p.get("ARG_COLUMNS"),
                tag=p.get("TAG_NAME"), via=via, clear=clear_for(p["POLICY_BODY"]))


def policy_index():
    """POLICY rows by object, and those attached to a tag by tag name, each with its place in policies, once per data
    set: policies_of looks up obj instead of scanning every policy for every object."""
    def make():
        on, by_tag = {}, {}
        for i, p in enumerate(policies):
            if p["OBJECT_NAME"] and (p["POLICY_KIND"] == "ROW_ACCESS_POLICY" or p["COLUMN_NAME"]):
                on.setdefault(p["OBJECT_NAME"], []).append((i, p))
            elif not p["OBJECT_NAME"] and p.get("TAG_NAME"):
                by_tag.setdefault(p["TAG_NAME"].upper(), []).append((i, p))
        return on, by_tag
    return cached("policy_at", make)


def policies_of(obj):
    """Policies on obj: dict(columns={column: [policy]}, rows=[policy]). policy: name, kind, body, args, tag,
    via (tag the column carries for a tag-based policy, else None), clear (clear_for(body))."""
    on, by_tag = policy_index()
    hits = [(i, 0, p, None, None) for i, p in on.get(obj, [])]
    if by_tag:  # attached to a tag: every column carrying that tag
        hits += [(i, j, p, c, t) for j, (c, t, _, _) in enumerate(tags_of(obj)) if c for i, p in by_tag.get(t.upper(), [])]
    cols, rows = {}, []
    for _, _, p, c, t in sorted(hits, key=lambda x: x[:2]):  # the order one scan of policies gives
        if t is not None:
            cols.setdefault(c, []).append(pol(p, t))
        elif p["POLICY_KIND"] == "ROW_ACCESS_POLICY":
            rows.append(pol(p))
        else:
            cols.setdefault(p["COLUMN_NAME"], []).append(pol(p))
    return dict(columns=cols, rows=rows)


def masked(name, obj, col=None):
    """clear | masked | ? for a column (col) or the rows (col None: all rows = clear, filtered or no rows = masked) of
    obj, when name is in use. Short form of data_view(), which gives the reason."""
    v = data_view(name, obj)
    x = next((c for c in v["columns"] if c["column"] == col), None) if col else v["rows"]
    return {"clear": "clear", "all": "clear", "masked": "masked", "filtered": "masked", "none": "masked"}.get(
        x["state"] if x else "clear", "?")


HOW = {"session": "in session", "primary": "primary role"}
HOW_NOTE = {"session": "in session = the role or any role it inherits", "primary": "primary role = only the role in USE ROLE"}


def split_top(s, word):
    """s split on the keyword word (AND / OR) outside quotes and brackets."""
    out, depth, q, start, i, n = [], 0, False, 0, 0, len(word)
    while i < len(s):
        ch = s[i]
        if ch == "'":
            q = not q
        elif not q and ch == "(":
            depth += 1
        elif not q and ch == ")":
            depth -= 1
        elif (not q and depth == 0 and s[i:i + n].upper() == word and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == "_"))
              and (i + n == len(s) or not (s[i + n].isalnum() or s[i + n] == "_"))):
            out.append(s[start:i])
            start = i = i + n
            continue
        i += 1
    return [x.strip() for x in out + [s[start:]]]


def unwrap(s):
    """s without brackets around all of it."""
    s = s.strip()
    while s.startswith("(") and s.endswith(")"):
        depth = 0
        for i, ch in enumerate(s):
            depth += (ch == "(") - (ch == ")")
            if depth == 0 and i < len(s) - 1:
                return s
        s = s[1:-1].strip()
    return s


def row_terms(p):
    """A row access policy body (pol() dict) as OR-terms when it is simple: [dict(roles=[[(role, how), ...] (any of),
    ...] (all of), conds=[condition on an argument column])]. None when not derivable: mapping table, function, NOT,
    CASE, user or account checks, a condition that does not use an argument column (ARG_COLUMNS)."""
    c = p["clear"]
    if c is None or not c[1]:
        return None
    args = [x.upper() for x in re.findall(r"[A-Za-z_][A-Za-z0-9_$]*", p.get("args") or "")]
    out = []
    for term in split_top(unwrap(p["body"]), "OR"):
        t = dict(roles=[], conds=[])
        for atom in map(unwrap, split_top(unwrap(term), "AND")):
            u = re.sub(r"'[^']*'", "''", atom).upper()
            m = re.fullmatch(r"IS_ROLE_IN_SESSION\s*\(\s*'([^']+)'\s*\)", atom, re.I)
            m2 = re.fullmatch(r"CURRENT_ROLE\s*\(\s*\)\s*=\s*'([^']+)'", atom, re.I)
            m3 = re.fullmatch(r"CURRENT_ROLE\s*\(\s*\)\s+IN\s*\(([^)]*)\)", atom, re.I)
            if m:
                t["roles"].append([(m.group(1).upper(), "session")])
            elif m2:
                t["roles"].append([(m2.group(1).upper(), "primary")])
            elif m3:
                t["roles"].append([(r.upper(), "primary") for r in re.findall(r"'([^']+)'", m3.group(1))])
            elif (re.search(r"\b(NOT|CASE|IS_ROLE_IN_SESSION|CURRENT_ROLE)\b", u)
                  or not any(re.search(rf"\b{re.escape(x)}\b", u) for x in args)):
                return None
            else:
                t["conds"].append(atom)
        if not t["roles"] and not t["conds"]:
            return None
        out.append(t)
    return out


def ok_for(group, name, user, inside):
    """One role check of a policy holds for name: IS_ROLE_IN_SESSION when the role is inside name's hierarchy;
    CURRENT_ROLE() when name is that role (a user may USE ROLE any role they hold)."""
    return any(r in inside if how == "session" or user else r == name for r, how in group)


def either(pairs):
    return " or ".join(f"{r} ({HOW[h]})" for r, h in dict.fromkeys(pairs))


def notes_for(pairs):
    return " (" + "; ".join(HOW_NOTE[h] for h in sorted({h for _, h in pairs})) + ")" if pairs else ""


def neither(n):
    return "does not hold it" if n == 1 else "holds neither" if n == 2 else "holds none of them"


def row_view(name, user, p, inside):
    """Rows name sees under row access policy p: dict(state all | filtered | none | unknown, reason, policy, body,
    condition)."""
    short, terms = p["name"].split(".")[-1], row_terms(p)
    out = dict(policy=p["name"], body=p["body"], condition=None)
    if terms is None:
        return out | dict(state="unknown", reason=f"{short}: unknown, depends on policy logic (mapping table, function "
                                                  "or other conditions), not derived from the policy text")
    pairs = [x for t in terms for g in t["roles"] for x in g]
    for t in terms:
        if t["roles"] and not t["conds"] and all(ok_for(g, name, user, inside) for g in t["roles"]):
            hit = [x for g in t["roles"] for x in g if ok_for([x], name, user, inside)]
            r = hit[0][0]
            how = "holds it" if user else "is that role" if r == name else f"inherits {r}"
            return out | dict(state="all", reason=f"{short} allows {either(hit)}; {name} {how} -> sees all rows"
                                                   + notes_for(hit))
    conds = [" AND ".join(t["conds"]) for t in terms if t["conds"] and all(ok_for(g, name, user, inside)
                                                                           for g in t["roles"])]
    if conds:
        cond = " OR ".join(conds)
        return out | dict(state="filtered", condition=cond,
                          reason=f"{short} lets {name} see only rows where {cond}" + notes_for(pairs))
    n = len(dict.fromkeys(r for r, _ in pairs))
    return out | dict(state="none", reason=f"{short} allows only {either(pairs)}; {name} {neither(n)} -> sees no rows"
                                           + notes_for(pairs))


def col_view(name, user, ps, inside):
    """A column for name: dict(state clear | masked | unknown, reason, policy, body); ps: its masking policies."""
    if not ps:
        return dict(state="clear", reason="no masking policy", policy=None, body=None)
    p = min(ps, key=lambda p: p["via"] is not None)  # a direct policy wins over a tag-based one
    short, c = p["name"].split(".")[-1], p["clear"]
    out = dict(policy=p["name"], body=p["body"])
    if c is None or not c[1]:
        return out | dict(state="unknown", reason=f"{short}: unknown, depends on policy logic (mapping table, function, "
                                                  "user or account checks), not derived from the policy text")
    pairs = list(c[0].items())
    hit = [x for x in pairs if ok_for([x], name, user, inside)]
    if hit:
        return out | dict(state="clear", reason=f"{short} shows the value to {either(hit)}; {name} holds it"
                                                 + notes_for(hit))
    if not pairs:
        return out | dict(state="masked", reason=f"{short} masks the value for every role")
    return out | dict(state="masked", reason=f"{short} shows the value only to {either(pairs)}; {name} "
                                             f"{neither(len(pairs))} -> masked" + notes_for(pairs))


def data_view(name, obj, user=None):
    """What name (a role used as primary role, or a user with any role they hold) sees of table/view obj, from the
    policy text (not evaluated; never more certain than the text). Returns dict(object, name, can_read (reaches
    SELECT or OWNERSHIP and USAGE on its database and schema, usage_gaps()), tags [labels on the object, inherited ones included], columns [dict(column, tags, sensitive,
    state clear | masked | unknown, reason, policy, body)] for every tagged or masked column, rows dict(state all |
    filtered | none | unknown, reason, policy, body, condition), summary)."""
    user = kind_of(name) == "user" if user is None else user
    inside = cached(("inside", name, user), lambda: {r for s in starts(name, user) for r in bfs(s)})
    ps, tg, sc = policies_of(obj), tags_of(obj), sensitive_cols(obj)
    cols = sorted(set(ps["columns"]) | {c for c, *_ in tg if c})
    columns = [dict(column=c, tags=[tag_label(t, v) for x, t, v, _ in tg if x == c], sensitive=c in sc,
                    **col_view(name, user, ps["columns"].get(c, []), inside)) for c in cols]
    rows = row_view(name, user, ps["rows"][0], inside) if ps["rows"] else \
        dict(state="all", reason="no row access policy", policy=None, body=None, condition=None)
    read = any(pv in READ_PRIVS and r in inside for r, pv, k in on.get(obj, []))
    gaps = usage_gaps(name, obj, user) if read else []
    seen = {"all": "all rows", "filtered": "filtered rows", "none": "no rows", "unknown": "rows unknown"}[rows["state"]]
    bits = [seen] + [f"{c['column']} {c['state']}" for c in columns if c["state"] != "clear"]
    return dict(object=obj, name=name, can_read=read and not gaps,
                tags=[f"{tag_label(t, v)} ({o})" for c, t, v, o in tg if not c], columns=columns, rows=rows,
                summary=f"holds SELECT, but {gap_text(gaps)}: blocked" if gaps else ("can read: " + ", ".join(bits))
                if read else "cannot read it (no SELECT or OWNERSHIP)")


def governed():
    """Tables and views with a tag (their own, or their schema's or database's) or a policy of their own: the only
    ones data_views() checks (a tag-based policy needs a tag), not every object."""
    own = {t["OBJECT_NAME"] for t in tags} | {p["OBJECT_NAME"] for p in policies if p["OBJECT_NAME"]}
    up = {t["OBJECT_NAME"] for t in tags if t["DOMAIN"] in ("SCHEMA", "DATABASE")}
    out = []
    for o in objects:
        if is_data(kinds[o]):
            db, sc, _ = split_name(o)
            if o in own or f"{db}.{sc}" in up or db in up:
                out.append(o)
    return out


def data_views(name, user=None):
    """data_view() of every table/view name can read that has a tag or a policy (the per-role / per-user summary), once
    per data set."""
    return cached(("data_views", name, user), lambda: views_of(name, user))


def views_of(name, user):
    out = []
    for o in cached("governed", governed):
        if tags_of(o) or policies_of(o)["columns"] or policies_of(o)["rows"]:
            v = data_view(name, o, user)
            if v["can_read"]:
                out.append(v)
    return out


def policy_text(p):
    """One line for a policy card (pol() dict), e.g. "RAP_REGION: all rows for F_FINANCE (in session) or F_DEPLOY
    (primary role); everyone else: no rows"."""
    short = p["name"].split(".")[-1]
    if p["kind"] == "ROW_ACCESS_POLICY":
        terms = row_terms(p)
        if terms is None:
            return f"{short}: rows unknown for every role, depends on policy logic (not derived from the text)"
        parts = [(" and ".join(either(g) for g in t["roles"]) or "every role") + ": "
                 + (f"only rows where {' AND '.join(t['conds'])}" if t["conds"] else "all rows") for t in terms]
        rest = next((f"only rows where {' AND '.join(t['conds'])}" for t in terms if not t["roles"]), "no rows")
        return f"{short}: " + "; ".join(parts) + f"; everyone else: {rest}"
    c = p["clear"]
    if c is None or not c[1]:
        return f"{short}: masked or clear depends on policy logic (not derived from the text)"
    return f"{short}: clear for {either(c[0].items())}; everyone else: masked" if c[0] else f"{short}: masked for every role"


def row_tables():
    """Objects with a row access policy: {object: [policy names]}, sorted by object."""
    out = {}
    for p in policies:
        if p["POLICY_KIND"] == "ROW_ACCESS_POLICY" and p["OBJECT_NAME"]:
            out.setdefault(p["OBJECT_NAME"], []).append(p["POLICY_NAME"])
    return {o: sorted(set(v)) for o, v in sorted(out.items())}


def governance_kpis():
    """Account KPIs: dict(row_tables, masked_columns, tagged_objects, text {label: "N tables" | "not used"})."""
    return cached("gov", governance)


def governance():
    rows = len(row_tables())
    cols = sum(len(policies_of(o)["columns"]) for o in objects if is_data(kinds[o]))
    tagged = len({t["OBJECT_NAME"] for t in tags})
    text = {label: plural(n, word) if n else "not used" for label, n, word in [
        ("Row access policies used", rows, "table"), ("Masking", cols, "column"), ("Tags", tagged, "object")]}
    return dict(row_tables=rows, masked_columns=cols, tagged_objects=tagged, text=text)


def reads(path):
    """Objects the end of path reads (READ_PRIVS), shortest path each: {object: path ...->holder->object}."""
    out = {}
    for r, p in bfs(path).items():
        for pv, k, o in granted.get(r, []):
            if pv in READ_PRIVS and (o not in out or len(p) + 1 < len(out[o])):
                out[o] = p + [o]
    return out


def sensitive_reach(user):
    """Sensitive data per granted role (depth 1, PUBLIC included): one row per (sensitive object, granted role).
    Row: object, cols (sensitive columns, [] = whole object), role, path (user->role->...->holder->object) or None,
    masked {column: clear|masked|?} and rows (row policy: clear|masked|?) when there is a path. Once per data set: the
    rows are shared, do not change them."""
    def make():
        out, cols = [], {o: sensitive_cols(o) for o in sorted(sensitive())}
        for st in starts(user, True):
            b = bfs(st)  # reads(st) for the sensitive objects only: the first reader in bfs order (shortest) wins
            idx = {r: i for i, r in enumerate(b)}
            for o, cs in cols.items():
                hs = [r for r, pv, k in on.get(o, ()) if pv in READ_PRIVS and r in idx]
                p = b[min(hs, key=idx.get)] + [o] if hs else None
                out.append(dict(object=o, cols=cs, role=st[1], path=p,
                                masked={c: masked(st[1], o, c) for c in cs} if p else {},
                                rows=masked(st[1], o) if p else None))
        return out
    return cached(("sensitive_reach", user), make)


def readers(obj):
    """Users who can read obj (READ_PRIVS, any path)."""
    return set().union(*(ups(r)[1] for r, pv, k in on.get(obj, []) if pv in READ_PRIVS))


def read_roles(obj):
    """Roles that can read obj (READ_PRIVS, any path), the holders included."""
    return set().union(*(ups(r)[0] for r, pv, k in on.get(obj, []) if pv in READ_PRIVS))


def sens_roles():
    """{role: the sensitive objects it reads (READ_PRIVS, any path)}, once per data set: what reads() would give
    for every role, from the sensitive side."""
    def make():
        out = {}
        for o in sensitive():
            for r in read_roles(o):
                out.setdefault(r, set()).add(o)
        return out
    return cached("sens_roles", make)


def sens_readers(objs):
    """Users who read one of objs (sensitive objects) through a role they were granted (PUBLIC too): {user: (the
    objects of objs they read, the granted roles that reach them)}, who_users() of every object from the role side."""
    sr, objs, out = sens_roles(), set(objs), {}
    for g in dict.fromkeys([*users_of, "PUBLIC"]):
        got = sr.get(g, set()) & objs
        for u in users_on(g) if got else ():
            o, r = out.setdefault(u, (set(), set()))
            o |= got
            r.add(g)
    return out


def sens_path(user, objs):
    """The shortest path user->...->holder->object to one of objs (READ_PRIVS), the first of objs on a tie."""
    best, out = best_paths(user, True), None
    for o in objs:
        for h, pv, _ in on.get(o, []):
            if pv in READ_PRIVS and h in best and (out is None or len(best[h]) + 1 < len(out)):
                out = best[h] + [o]
    return out


def read_path(role, obj):
    """reads([role])[obj] without reading everything else: the shortest path role->...->holder->obj."""
    hs = {h for h, pv, _ in on.get(obj, []) if pv in READ_PRIVS}
    return next((p + [obj] for x, p in below(role).items() if x in hs), None)


def sensitive_rank():
    """Sensitive objects, most people first. Row: object, database, schema, name, kind, tags, cols, masked (k, n),
    row_policies, users, people, disabled, service, admin, roles (roles with read). Once per data set."""
    def make():
        out = []
        for o, t in sensitive().items():
            us, cols, ps, adm = readers(o), sensitive_cols(o), policies_of(o), admin_readers(o, READ_PRIVS)
            db, sc, nm = split_name(o)
            out.append(dict(object=o, database=db, schema=sc, name=nm, kind=kinds.get(o), tags=t, cols=cols,
                            masked=(sum(c in ps["columns"] for c in cols), len(cols)),
                            row_policies=[p["name"] for p in ps["rows"]], users=sorted(us), **split_users(us, adm),
                            roles=sorted(read_roles(o))))
        return sorted(out, key=lambda r: (-len(r["people"]) - len(r["disabled"]) - len(r["service"]), r["object"]))
    return cached("sensitive_rank", make)


PII_TAGS = re.compile(os.environ.get("PII_TAGS", "IDENTIFIER|PII|PERSONAL"), re.I)  # catalog filter "PII / identifiers"
CONF_TAGS = re.compile(os.environ.get("CONFIDENTIAL_TAGS", "CONFIDENTIAL|SECRET|RESTRICTED"), re.I)
PROTECTION = ("not", "whole", "partly", "protected")  # most exposed first: a whole object nothing protects next to "not"


def protection(cols, k, rows=()):
    """not (no sensitive column masked) | partly | protected | whole (tagged as a whole object, no columns, and no row
    policy: nothing protects it; with a row policy it is protected)."""
    return ("protected" if rows else "whole") if not cols else "not" if not k else "partly" if k < len(cols) else "protected"


def catalog():
    """Screen 8: sensitive_rank() rows with protection (status, columns [dict(column, masked, policies)], unmasked),
    labels (tag=value), groups (pii / confidential from the tag values), readers (users who can read it, any
    path) and clear (those of them who see a sensitive value in clear, clear_readers). Most exposed first: status,
    then unmasked columns, then who sees clear, then readers. Once per data set."""
    def make():
        out = []
        for r in sensitive_rank():
            ps = policies_of(r["object"])["columns"]
            cols = [dict(column=c, masked=c in ps, policies=[p["name"] for p in ps.get(c, [])]) for c in r["cols"]]
            labs = list(dict.fromkeys(tag_label(t, v) for _, t, v, _ in r["tags"]))
            out.append(r | dict(status=protection(r["cols"], r["masked"][0], r["row_policies"]), columns=cols,
                                unmasked=sum(not c["masked"] for c in cols), labels=labs, readers=len(r["users"]),
                                clear=clear_readers(r["users"], r["cols"], ps),
                                groups=[g for g, rx in (("pii", PII_TAGS), ("confidential", CONF_TAGS))
                                        if any(rx.search(x) for x in labs)]))
        return sorted(out, key=lambda r: (PROTECTION.index(r["status"]), -r["unmasked"], -(r["clear"] or 0), -r["readers"],
                                          r["object"]))
    return cached("catalog", make)


def clear_readers(users, cols, ps):
    """How many of users (readers of an object with sensitive columns cols, masking policies ps {column: [policy]})
    see a sensitive value in clear: every reader when a column has no masking or the object is tagged whole, else
    those holding a role a policy shows the value to (clear_for, from the policy text). None: a policy text gives no
    answer."""
    if not cols or any(c not in ps for c in cols):
        return len(users)
    roles = set()
    for c in cols:
        for p in ps[c]:
            if p["clear"] is None:
                return None
            roles |= set(p["clear"][0])
    return len(set().union(*(ups(r)[1] for r in roles)).intersection(users))


ADMIN_BOX = "Admin roles"  # flow: users who read an object through the real links of an admin role they hold
FLOW_WORD = dict(active="Active people", risky="Dormant or disabled", admin="Admins", service="Service users")


def flow_group(u, adm):
    """Flow column 1: admin | risky (stale: disabled, or a dormant person) | service | active."""
    return "admin" if u in adm else "risky" if stale(u) else "service" if is_service(u) else "active"


def flow_sets(max_roles=None):
    """sens_flow() with the users of every box and link: dict(groups [(id, label, users)], roles [(id, kind, users)],
    objects [(node, users)], links {(source, target): users}, group_of {user: group}), once per data set. A user reads
    an object through each role they were granted (PUBLIC too) that reaches a holder of a read grant on it
    (sens_roles), so one user set per granted role serves every object it reaches: no walk per object."""
    def make():
        s, adm, sr = sensitive(), admin_users(), sens_roles()
        ar = {o: us for o in s if (us := set(admin_readers(o, READ_PRIVS)))}  # what the admin box reaches, per object
        au = set().union(*ar.values()) if ar else set()
        per = {g: set(users_on(g)) - au for g in dict.fromkeys([*users_of, "PUBLIC"]) if sr.get(g)}
        per = {g: us for g, us in per.items() if us} | ({ADMIN_BOX: au} if au else {})
        keep = sorted(per, key=lambda r: (r != ADMIN_BOX, -len(per[r]), r))
        other = set(keep[max_roles or MAX_OBJECTS:])
        box = lambda r: f"Other roles ({len(other)})" if r in other else r
        links, roles, objs, grp = {}, {}, {}, {}
        for r in keep:
            for o in ar if r == ADMIN_BOX else sr[r]:
                us = ar[o] if r == ADMIN_BOX else per[r]
                links.setdefault((box(r), o), set()).update(us)
                objs.setdefault(o, set()).update(us)
            roles.setdefault(box(r), set()).update(per[r])
        for u in set().union(*per.values()) if per else ():
            grp.setdefault(flow_group(u, adm), set()).add(u)
        for g, us in grp.items():
            for b, bu in roles.items():
                if us & bu:
                    links[(g, b)] = us & bu
        cat = {r["object"]: r for r in catalog()}
        reach = {r: set(ar) if r == ADMIN_BOX else sr[r] for r in keep}
        via = Counter(o for r in keep for o in reach[r])  # real roles per object, not boxes
        nodes = [(dict(id=o, label=split_name(o)[2] or o, ns=".".join(split_name(o)[:2]), status=cat[o]["status"],
                       unmasked=[c["column"] for c in cat[o]["columns"] if not c["masked"]],
                       masked=[c["column"] for c in cat[o]["columns"] if c["masked"]],
                       row_policies=cat[o]["row_policies"], roles=via[o]), us) for o, us in objs.items()]
        return dict(groups=[(g, w, grp[g]) for g, w in FLOW_WORD.items() if g in grp],
                    roles=[(r, "admin" if r == ADMIN_BOX else "fold" if r not in per else role_kind(r), us)
                           for r, us in roles.items()],
                    every=[dict(id=r, kind="admin" if r == ADMIN_BOX else role_kind(r), count=len(per[r]), idle=len(per[r] & grp.get("risky", set())),
                                objects=len(reach[r])) for r in keep],
                    objects=sorted(nodes, key=lambda x: (-len(x[1]), x[0]["id"])), links=links,
                    group_of={u: g for g, us in grp.items() for u in us})
    return cached(("flow", max_roles), make)


def fold_objects(f, max_objects):
    """{object: its box}: past the max_objects most read, every object goes into one "Other objects (N)" box."""
    rest = [n["id"] for n, _ in f["objects"][max_objects:]] if max_objects else []
    box = f"Other objects ({len(rest)})"
    return {o: box for o in rest}


def sens_flow(max_roles=None, max_objects=None):
    """Screen 16, where sensitive data flows: people (by flow_group) -> the role they were granted (first role on the
    path) -> sensitive object they read (READ_PRIVS). Admin users go through one ADMIN_BOX to the sensitive objects
    their admin roles reach through real links (admin_readers).
    Over max_roles roles, those with the fewest users fold into "Other roles (N)". Returns dict(groups, roles,
    objects, links): nodes dict(id, label, count (users)), roles also kind, objects also ns, status, unmasked, masked,
    row_policies, roles (real roles that reach it); links dict(source, target, count): the users that flow over the
    link; every: each real role [dict(id, kind, count, objects)], most people first. Over max_objects objects, the
    least read fold into one "Other objects (N)" box (fold_objects). Who they are: flow_follow."""
    f = flow_sets(max_roles)
    fold = fold_objects(f, max_objects)
    objs, links = [n | dict(count=len(us)) for n, us in f["objects"] if n["id"] not in fold], {}
    for (x, y), us in f["links"].items():
        links.setdefault((x, fold.get(y, y)), set()).update(us)
    if fold:
        rest = set().union(*(us for n, us in f["objects"] if n["id"] in fold))
        objs.append(dict(id=next(iter(fold.values())), label=next(iter(fold.values())), ns="", status=None, unmasked=[],
                         masked=[], row_policies=[], roles=0, count=len(rest), kind="fold"))
    return dict(groups=[dict(id=g, label=w, count=len(us)) for g, w, us in f["groups"]],
                roles=[dict(id=r, label=r, count=len(us), kind=k) for r, k, us in f["roles"]],
                objects=objs, every=f["every"],
                links=[dict(source=x, target=y, count=len(us)) for (x, y), us in sorted(links.items())])


def flow_follow(sel, max_roles=None, cap=MAX_PATHS, max_objects=None):
    """Screen 16, following one box sel (None or not a box: everyone): every user through it, then each user's own
    role and object links. dict(sel, lit [boxes at full strength] | None, width {"source>target": users on the link},
    tone {"source>target": the group of most of them}, headline, users (sel's box, sorted, first cap; None: all), count)."""
    f = flow_sets(max_roles)
    fold = fold_objects(f, max_objects)
    gof, rids = f["group_of"], {r for r, _, _ in f["roles"]}
    names = {g: w for g, w, _ in f["groups"]} | {n["id"]: n["label"] for n, _ in f["objects"]} | {r: r for r in rids}
    names |= {b: b for b in fold.values()}
    sel = sel if sel in names else None
    mine = next((us for g, _, us in f["groups"] if g == sel), None)  # sel is a group of people
    on, real = {}, set()  # role box -> {object box: the selection's users on that link}; the objects themselves
    for (b, o), us in f["links"].items():
        ob = fold.get(o, o)
        if b in rids and (mine is not None or sel in (None, b, ob)):
            got = us & mine if mine is not None else us
            if got:
                on.setdefault(b, {}).setdefault(ob, set()).update(got)
                real.add(o)
    width, tone, every, objs = {}, {}, set(), set()
    for b, per in on.items():
        into = {}
        for o, us in per.items():
            n = Counter(gof[u] for u in us)
            width[f"{b}>{o}"], tone[f"{b}>{o}"] = len(us), max(FLOW_WORD, key=lambda g: (n[g], g == "risky"))
            for u in us:
                into.setdefault(gof[u], set()).add(u)
            every |= us
            objs.add(o)
        for g, us in into.items():
            width[f"{g}>{b}"], tone[f"{g}>{b}"] = len(us), g
    rs = sorted(on)
    pl = lambda k, w, many=None: f"{k} {w if k == 1 else many or w + 's'}"
    lst = lambda xs: (f"{', '.join(xs[:3])} and {len(xs) - 3} more" if len(xs) > 3
                      else " and ".join([", ".join(xs[:-1]), xs[-1]]) if len(xs) > 1 else "".join(xs))
    who, reach = pl(len(every), "person", "people"), pl(len(real), "sensitive object")
    head = (f"{who} reach {pl(len(f['objects']), 'sensitive object')} through {pl(len(f['every']), 'role')}." if sel is None
            else f"{pl(len(every), 'dormant or disabled person', 'dormant or disabled people')} still reach {reach}, "
                 f"through {lst(rs)}." if sel == "risky"
            else f"{names[sel]}: {who} reach {reach}, through {lst(rs)}." if mine is not None
            else f"{sel}: {who} reach {reach} through it." if sel in rids
            else f"{names[sel]}: reached by {who} through {lst(rs)}.")
    box = mine if mine is not None else every
    return dict(sel=sel, lit=None if sel is None else sorted({sel, *rs, *objs, *(gof[u] for u in every)}), width=width,
                tone=tone, headline=head, users=sorted(box)[:cap], count=len(box))


GRID_MAX = int(os.environ.get("GRID_MAX", "60"))  # review grid: object columns drawn, most-reached first


def grid_cell(rs, kind):
    """One review grid cell from [(privilege, path)]: level (highest obj_level), privileges, path (shortest)."""
    lv = lambda pv: OBJ_LEVELS.index(obj_level(pv, kind))
    pvs = sorted({pv for pv, _ in rs}, key=lambda pv: (-lv(pv), pv))
    return dict(level=obj_level(pvs[0], kind), privileges=pvs, path=min((p for _, p in rs), key=len))


def review_grid(scope="sensitive", db=None, obj=None, hide_usage=True, cap=GRID_MAX, people=None, keep=None):
    """Screen 6: people x objects. scope sensitive (the sensitive objects), db (objects of database db) or all;
    obj: people x the privileges on that one object instead (columns = privileges). A cell: grid_cell(), path
    user->...->holder->object; a user holding an admin role has "admin" in every column its real links reach
    (admin_ways_to, path user->...->admin role->...->holder->object). hide_usage drops USAGE
    (objects left without a cell drop out). Rows: user, type, status, days, admin (admin roles held), roles (granted
    roles on the paths: what a revoke takes away), cells {column id: cell}; keep(user, roles) picks the rows, people
    caps them (admins, highest access, most cells first; cells built for those only). People who reach only objects
    past cap are rows too, last, with beyond (objects they reach that are not drawn). Returns dict(columns, rows,
    total (objects), users (every row's user, before keep), matched (rows keep picked))."""
    adm, has, roles = admin_users(), {}, {}  # has: user -> [(column, [(privilege, who_users entry)], kind, object)]
    reached = Counter()  # user -> objects reached, drawn or not
    if obj:
        k, got = kinds.get(obj, ""), {}
        for (x, pv), e in who_users(obj).items():
            got.setdefault(x, {})[pv] = e
        pvs = sorted({pv for v in got.values() for pv in v}, key=lambda pv: (-OBJ_LEVELS.index(obj_level(pv, k)), pv))
        cols = [dict(id=pv, name=pv, ns=obj, note=obj_level(pv, k), sensitive=False) for pv in pvs]
        for x, v in got.items():
            has[x] = [(pv, [(pv, e)], k, obj) for pv, e in v.items()]
            roles[x] = set().union(*(e["firsts"] for e in v.values()))
        total = len(cols)
    else:
        s, reach, per = sensitive(), {}, {}
        objs = sorted(s) if scope == "sensitive" else \
            [o for o in objects if split_name(o)[0] and (scope != "db" or split_name(o)[0] == db)]
        for o in objs:  # who_users() reads only the grant holders: objects with the same ones (a schema's tables) share it
            sig = tuple(on.get(o, []))
            if sig not in per:
                per[sig] = got = {}
                for (x, pv), e in who_users(o).items():
                    if not (hide_usage and pv == "USAGE"):
                        got.setdefault(x, []).append((pv, e))
                for x, rs in got.items():
                    roles.setdefault(x, set()).update(*(e["firsts"] for _, e in rs))
            if per[sig]:
                reach[o] = len(per[sig])
        objs = sorted(reach, key=lambda o: (o not in s, -reach[o], o))
        one = {tuple(on.get(o, [])): o for o in objs}
        for sig, k in Counter(tuple(on.get(o, [])) for o in objs).items():
            for x in per[sig].keys() | (admin_readers(one[sig]).keys() if adm else set()):
                reached[x] += k
        total, objs = len(objs), objs[:cap]
        for o in objs:
            for x, rs in per[tuple(on.get(o, []))].items():
                has.setdefault(x, []).append((o, rs, kinds.get(o, ""), o))
        cols = [dict(id=o, name=split_name(o)[2] or o, ns=".".join(x for x in split_name(o)[:2] if x),
                     note=", ".join(sensitive_cols(o)) or ("whole object" if o in s else ""), sensitive=o in s)
                for o in objs]
    lv, top = {}, OBJ_LEVELS.index("admin")  # level per shared row list and type, not per cell

    def level(rs, k):
        if (id(rs), k) not in lv:
            lv[(id(rs), k)] = max(OBJ_LEVELS.index(obj_level(pv, k)) for pv, _ in rs)
        return lv[(id(rs), k)]
    ac = {}  # admin user -> {column: admin cell}: what the real links of its admin roles reach
    for c in cols if adm else ():
        for u, ps in admin_ways_to(obj or c["id"], {c["id"]} if obj else None).items():
            ac.setdefault(u, {})[c["id"]] = dict(level="admin", path=ps[0], privileges=sorted(
                {pv for h, pv, _ in on.get(ps[0][-1], []) if h == ps[0][-2]} if not obj else [c["id"]]))
    for u, held in adm.items():
        roles.setdefault(u, set()).update(*(firsts(u, r) for r in held))
    rank = {u: (True, -max(level(rs, k) for _, rs, k, _ in xs), -len(xs), u) for u, xs in has.items() if u not in ac}
    rank.update({u: (False, -top, -len(ac[u]), u) for u in ac})
    rank.update({u: (True, 1, 0, u) for u in reached if u not in rank})
    shown = sorted((u for u in rank if not keep or keep(u, sorted(roles.get(u, set()) - {"PUBLIC"}))), key=rank.get)
    rows = []
    for u in shown[:people]:
        cs = {c: grid_cell([(pv, e["path"] + [o]) for pv, e in rs], k) for c, rs, k, o in has.get(u, [])} | ac.get(u, {})
        rows.append(dict(user=u, type=str((profile.get(u) or {}).get("TYPE") or "PERSON"), status=status(u),
                         days=login_days(u), admin=adm.get(u, []), roles=sorted(roles.get(u, set()) - {"PUBLIC"}), cells=cs,
                         beyond=0 if obj else max(0, reached[u] - len(cs))))
    return dict(columns=cols, rows=rows, total=total, users=list(rank), matched=len(shown))


# ---------- page aggregations: plain lists of dicts ----------

def grants(name, user=False, default_only=False, limit=None):
    """grant_rows(), once per data set and walk (a page asks for the same walk two or three times): the rows are
    shared, do not change them."""
    return cached(("grants", name, user, default_only, limit, MAX_PATHS), lambda: grant_rows(name, user, default_only, limit))


def grant_rows(name, user=False, default_only=False, limit=None):
    """User or role page (effective privileges, inherited included): one row per (privilege, type, object).
    Row: privilege, type, object, database, schema, name, cls (priv_class), holder, granted (depth-1 role: "Use role"),
    direct (held by the role itself), depth, path (shortest, name->...->holder->object), paths (shortest first, at
    most MAX_PATHS, see paths_note; shared between rows of one holder and object, do not change them), count (every
    path, counted without listing them), holders (every role holding the grant; shared between rows of one holder
    set, do not change it)."""
    sts, kids, cnt, hops = fast(name, user, default_only, limit)
    keys, best, per, base = {}, None, {}, {}
    for h in cnt:
        for g in granted.get(h, ()):
            hs = keys.setdefault(g, {})
            hs[h] = hs.get(h, 0) + 1  # duplicate grant rows count twice, as in access_of()
    out, cur = [], None
    for g in sorted(keys, key=operator.itemgetter(2, 0, 1)):
        pv, k, o = g
        hs = keys[g]
        hk = tuple(hs.items())
        b = base.get(hk)  # role paths, count and row fields depend only on the holders: once per holder set
        if b is None:
            count = sum(cnt[h] * n for h, n in hs.items())
            if len(hs) == 1:
                h = next(iter(hs))
                if h not in per:
                    per[h] = listed(sts, kids, hops, {h})
                qs = [q for q in per[h] for _ in range(hs[h])][:MAX_PATHS]
            else:
                qs = [q for q in listed(sts, kids, hops, set(hs)) for _ in range(hs[q[-1]])][:MAX_PATHS]
            if count > len(qs):
                best = best or shortest(sts, kids, hops)
                qs = capped_paths(qs, count, min((best[h] for h in hs), key=len))
            else:
                qs = sorted(qs, key=len)
            q = qs[0]
            fields = dict(holder=q[-1], granted=q[1] if user else q[0], direct=len(q) == 1 and not user,
                          depth=depth(q, user))
            b = base[hk] = (qs, count, fields, sorted(hs))
        qs, count, fields, holders = b
        if o != cur:  # rows come sorted by object: what one object's rows share is kept until the next object
            cur, done = o, {}
        ps = done.get(hk)  # the privileges of one holder on one object share their path list
        if ps is None:
            ps = done[hk] = [q + [o] for q in qs]
        db, sc, nm = split_name(o, k)
        out.append(dict(privilege=pv, type=k, object=o, database=db, schema=sc, name=nm, cls=priv_class(pv, k),
                        **fields, path=ps[0], paths=ps, count=count, holders=holders))
    return out


def grant_count(name, user=False, default_only=False, limit=None):
    """len(grants()) without building its rows (a big user's default-role banner counts the other walk)."""
    k = ("grants", name, user, default_only, limit, MAX_PATHS)
    if k in memo:
        return len(memo[k])
    cnt = fast(name, user, default_only, limit)[2]
    return len({g for h in cnt for g in granted.get(h, [])})


def reach(name, user=False, default_only=False, limit=None):
    """Roles a user or role reaches. Row: role, kind, depth (shortest, see depth()), direct (granted to name itself),
    path (shortest), paths (at most MAX_PATHS), count (every path)."""
    sts, kids, cnt, hops = fast(name, user, default_only, limit)
    best, out = shortest(sts, kids, hops), []
    for r, n in cnt.items():
        if user or r != name:
            ps = capped_paths(listed(sts, kids, hops, {r}), n, best[r])
            out.append(dict(role=r, kind=role_kind(r), depth=depth(ps[0], user), direct=len(ps[0]) == 2, path=ps[0],
                            paths=ps, count=n))
    return sorted(out, key=lambda x: (len(x["path"]), x["role"]))


def holds_of(role):
    """Role page, holds (down): the role's own grants. Row: privilege, type, object, database, schema, name, cls."""
    out = []
    for pv, k, o in sorted(granted.get(role, []), key=lambda x: (x[2], x[0])):
        db, sc, nm = split_name(o, k)
        out.append(dict(privilege=pv, type=k, object=o, database=db, schema=sc, name=nm, cls=priv_class(pv, k)))
    return out


def held(role, limit=None):
    """Role page, held by (up). Row: grantee, kind, depth (roles from the grantee to this role, both included;
    a user holding it directly = 1, a role holding it directly = 2), direct, path (shortest, grantee->...->role),
    paths (at most MAX_PATHS), count (every path, counted), only_via (roles every path passes through: revoking one of
    them removes it)."""
    w, out = up_walk([role], limit, limit), []
    for (x, u), (n, best) in w["rows"].items():
        d = depth(best[::-1], u)
        if (x, u) == (role, False) or (limit is not None and d > limit):
            continue
        ps = [p[::-1] for p in w["paths"]((x, u))]
        via = [v for v in ps[0][1:-1] if all(v in p for p in ps)] if n == len(ps) else \
            [v for v in ps[0][1:-1] if up_only_via([role], (x, u), v)]
        out.append(dict(grantee=x, kind="user" if u else role_kind(x), depth=d, direct=len(ps[0]) == 2, path=ps[0],
                        paths=ps, count=n, only_via=via))
    return sorted(out, key=lambda r: (len(r["path"]), r["grantee"], r["kind"] == "user"))


def loses(user, grantee, role):
    """[(privilege, object)] user no longer reaches once role is revoked from grantee (every path uses that grant)."""
    return sorted(grant_keys(best_paths(user, True)) - grant_keys(reach_without(user, True, {(grantee, role)})))


def loses_objects(user, role):
    """Objects of loses(user, user, role) counted, once per data set: only the grants of the roles the user no longer
    reaches are checked, against the holders of each object (40 granted roles over 200k grants took 9 s)."""
    def count():
        kept = reach_without(user, True, {(user, role)})
        gone = set(best_paths(user, True)) - kept
        return len({o for pv, o in grant_keys(gone)
                    if not any(r in kept and p == pv for r, p, _ in on.get(o, []))})
    return cached(("loses_objects", user, role), count)


def role_stats(role, limit=None):
    """Role page KPIs: kind, privileges, effective (privileges incl. inherited), future, above, above_direct, users,
    users_direct, farthest (max depth), holds_roles (direct child roles), sensitive (sensitive objects read)."""
    h, own = held(role, limit), granted.get(role, [])
    above, us = [x for x in h if x["kind"] != "user"], [x for x in h if x["kind"] == "user"]
    return dict(kind=role_kind(role), privileges=len(own), effective=len(grants(role)),
                future=sum(k.startswith("FUTURE") for _, k, _ in own),
                above=len(above), above_direct=sum(x["direct"] for x in above),
                users=len(us), users_direct=sum(x["direct"] for x in us),
                farthest=max((x["depth"] for x in h), default=0), holds_roles=sorted(holds.get(role, [])),
                sensitive=len(set(reads([role])) & set(sensitive())))


def grantees(obj, kind=None, limit=None):
    """Object page, all grantees: one row per (grantee, privilege). Row: grantee, kind, privilege, cls,
    depth (see depth(): grant holder = 1, ANALYST_01 on TBL_CUSTOMER = 3), path (shortest, grantee->...->holder->object),
    paths (at most MAX_PATHS), count (every path, counted). The last object's rows are kept: the object page asks
    three times (stats, matrix, grantees)."""
    last = memo.get("grantees")
    if last and last[0] == (obj, kind, limit):
        capped.update(last[2])  # the walks cut at MAX_HOPS, as the first call met them
        return last[1]
    k0, out, was = kind or kinds.get(obj), [], set(capped)
    rows = [(r, pv) for r, pv, k in on.get(obj, []) if kind in (None, k)]
    for pv in dict.fromkeys(pv for _, pv in rows):
        w = up_walk([r for r, q in rows if q == pv], None if limit is None else limit - 1, limit)
        for (x, u), (n, _) in w["rows"].items():
            ps = [p[::-1] + [obj] for p in w["paths"]((x, u))]
            out.append(dict(grantee=x, kind="user" if u else role_kind(x), privilege=pv, cls=priv_class(pv, k0),
                            depth=depth(ps[0][:-1], u), path=ps[0], paths=ps, count=n))
    out = sorted(out, key=lambda r: (len(r["path"]), r["grantee"], r["kind"] == "user", r["privilege"]))
    memo["grantees"] = ((obj, kind, limit), out, capped - was)
    return out


STANDARD = {"TABLE": {"SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES"}, "VIEW": {"SELECT", "REFERENCES"},
            "WAREHOUSE": {"USAGE", "OPERATE", "MODIFY", "MONITOR"}, "PROCEDURE": {"USAGE"}, "FUNCTION": {"USAGE"},
            "TASK": {"OPERATE", "MONITOR"}, "STREAM": {"SELECT"}, "STAGE": {"USAGE", "READ", "WRITE"},
            "SEQUENCE": {"USAGE"}, "PIPE": {"OPERATE", "MONITOR"}, "DYNAMIC TABLE": {"SELECT", "OPERATE", "MONITOR"},
            "SCHEMA": {"USAGE", "MONITOR", "CREATE TABLE", "CREATE VIEW"}, "DATABASE": {"USAGE", "MONITOR", "CREATE SCHEMA"},
            "STREAMLIT": {"USAGE"}, "NOTEBOOK": {"USAGE"}}


# The privileges Snowflake documents per type (Access control privileges, 2026-11; REBUILD from grants), so Can they?
# can ask about one nobody holds yet.
CREATES = {"CREATE " + x for x in (
    "AGENT", "ALERT", "APPLICATION SERVICE", "ARTIFACT REPOSITORY", "AUTHENTICATION POLICY", "BACKUP POLICY", "BACKUP SET",
    "CODE BUNDLE", "CONTACT", "CORTEX SEARCH SERVICE", "DATA METRIC FUNCTION", "DATA MOVEMENT POLICY", "DATA MOVEMENT RULE",
    "DATASET", "DBT PROJECT", "DCM PROJECT", "DYNAMIC TABLE", "EVENT TABLE", "EXPERIMENT", "EXTERNAL TABLE", "FILE FORMAT",
    "FUNCTION", "GIT REPOSITORY", "HYBRID TABLE", "ICEBERG TABLE", "IMAGE REPOSITORY", "INTERACTIVE TABLE",
    "MAINTENANCE POLICY", "MASKING POLICY", "MATERIALIZED VIEW", "MCP SERVER", "METADATA CONNECTOR", "MODEL",
    "MODEL MONITOR", "NETWORK RULE", "NOTEBOOK", "ONLINE FEATURE TABLE", "PACKAGES POLICY", "PASSWORD POLICY", "PIPE",
    "PROCEDURE", "RESTRICTED SESSION SCOPE", "ROW ACCESS POLICY", "SECRET", "SEMANTIC VIEW", "SEQUENCE", "SERVICE",
    "SESSION POLICY", "SNAPSHOT", "STAGE", "STORAGE LIFECYCLE POLICY", "STREAM", "STREAMLIT", "TABLE", "TAG", "TASK",
    "TYPE", "VARIABLE", "VIEW", "WORKSPACE")}
SNOWFLAKE_PRIVS = {
    "TABLE": {"SELECT", "SELECT ERROR TABLE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "REBUILD",
              "EVOLVE SCHEMA", "APPLYBUDGET"},
    "ICEBERG TABLE": {"SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "APPLYBUDGET"},
    "HYBRID TABLE": {"SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "APPLYBUDGET"},
    "EVENT TABLE": {"SELECT", "DELETE", "TRUNCATE", "REFERENCES", "INGEST TELEMETRY", "APPLYBUDGET"},
    "INTERACTIVE TABLE": {"SELECT", "MONITOR", "REFERENCES"}, "SEMANTIC VIEW": {"SELECT", "REFERENCES", "MONITOR"},
    "VIEW": {"SELECT", "REFERENCES"}, "MATERIALIZED VIEW": {"SELECT", "REFERENCES", "APPLYBUDGET"},
    "EXTERNAL TABLE": {"SELECT", "REFERENCES"}, "DYNAMIC TABLE": {"SELECT", "OPERATE", "MONITOR"},
    "WAREHOUSE": {"USAGE", "OPERATE", "MODIFY", "MONITOR", "MANAGE ATTACHED TABLES", "APPLYBUDGET"},
    "COMPUTE POOL": {"USAGE", "OPERATE", "MODIFY", "MONITOR"}, "SERVICE": {"DROP", "OPERATE", "MONITOR"},
    "TASK": {"OPERATE", "MONITOR", "APPLYBUDGET"}, "PIPE": {"OPERATE", "MONITOR", "APPLYBUDGET"},
    "ALERT": {"OPERATE", "MONITOR"}, "STAGE": {"USAGE", "READ", "WRITE"}, "SECRET": {"USAGE", "READ", "MODIFY"},
    "STREAM": {"SELECT"}, "SEQUENCE": {"USAGE"}, "FUNCTION": {"USAGE"}, "PROCEDURE": {"USAGE"},
    "FILE FORMAT": {"USAGE"}, "STREAMLIT": {"USAGE", "EMBED"}, "NOTEBOOK": {"USAGE"}, "MODEL": {"USAGE"},
    "INTEGRATION": {"USAGE", "USE_ANY_ROLE"}, "IMAGE REPOSITORY": {"READ", "WRITE", "SERVICE READ", "SERVICE WRITE"},
    "GIT REPOSITORY": {"READ", "WRITE"}, "CORTEX SEARCH SERVICE": {"USAGE", "OPERATE", "MONITOR"},
    "EXTERNAL VOLUME": {"USAGE"}, "RESOURCE MONITOR": {"MODIFY", "MONITOR"}, "NETWORK POLICY": {"USAGE"},
    "TAG": {"APPLY", "READ"}, "MASKING POLICY": {"APPLY"}, "ROW ACCESS POLICY": {"APPLY"},
    "SCHEMA": {"USAGE", "MONITOR", "MODIFY", "APPLYBUDGET", "ADD SEARCH OPTIMIZATION", "EXECUTE AUTO CLASSIFICATION"} | CREATES,
    "DATABASE": {"USAGE", "MONITOR", "MODIFY", "APPLYBUDGET", "CREATE SCHEMA", "CREATE DATABASE ROLE", "REFERENCE_USAGE",
                 "EXECUTE AUTO CLASSIFICATION"},
}


def ask_privs(kind):
    """valid_privs, then every other privilege Snowflake has on the type: the choices of the Can they? question."""
    v = valid_privs(kind)
    return v + sorted(SNOWFLAKE_PRIVS.get(kind, set()) - set(v))


def priv_types():
    """{privilege: the object types it exists on}: documented, standard or in the data (OWNERSHIP, on every type, left out)."""
    def make():
        out = {}
        for by in (SNOWFLAKE_PRIVS, STANDARD):
            for k, pvs in by.items():
                for pv in pvs:
                    out.setdefault(pv, set()).add(k)
        for _, pv, k, _ in privs:
            if pv and pv != "OWNERSHIP":
                out.setdefault(pv, set()).add(k.removeprefix("FUTURE "))
        return out
    return cached("priv_types", make)


def valid_privs(kind):
    """Privileges that exist on objects of this type (in the data, plus the standard ones of the type, so My access
    can ask about one it lacks), common ones first; OWNERSHIP always."""
    order = ["OWNERSHIP", "SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "USAGE"]
    by = cached("valid", lambda: {})  # per type once per data set: a graph asks for every edge
    if kind not in by:
        by[kind] = sorted({pv for _, pv, k, _ in privs if k == kind} | STANDARD.get(kind, set()) | {"OWNERSHIP"},
                          key=lambda p: (order.index(p) if p in order else 99, p))
    return list(by[kind])


def admin_users():
    """Users holding an admin role: {user: [admin roles]}, once per data set."""
    def make():
        out = {}
        for x, p in admin_holders():
            if from_user(p) and p[-1] not in out.get(x, []):
                out.setdefault(x, []).append(p[-1])
        return out
    return cached("admin_users", make)


def admin_people():
    """Users holding an admin role or an account-level privilege (MANAGE GRANTS, ...), service users included.
    Row: user, roles, paths (user->...->admin role), account [(privilege, path)], service, status, last_login, days."""
    ps = group((x, p) for x, p in admin_holders() if from_user(p))
    some = set().union(*(ups(r)[1] for r, pv, k, o in privs if k == "ACCOUNT" and not (r == "PUBLIC" and pv in DEFAULT_PUBLIC)))
    acct = {u: [(pv, p) for pv, p in account_privs(u, True) if not (p[-1] == "PUBLIC" and pv in DEFAULT_PUBLIC)]
            if u in some else [] for u in users}  # Snowflake's defaults on PUBLIC: every user has them; walk only who
    # reaches another account privilege
    return [dict(user=u, roles=sorted({p[-1] for p in ps.get(u, [])}), paths=ps.get(u, []), account=acct[u],
                 service=is_service(u), status=status(u), last_login=(profile.get(u) or {}).get("LAST_SUCCESS_LOGIN"),
                 days=login_days(u))
            for u in sorted(set(ps) | {u for u, v in acct.items() if v})]


def title(pv, path):
    """Tooltip of a matrix tick: "INSERT via F_ENGINEER > T_SALES_CORE_WRITE"."""
    return f"{pv} via {' > '.join(path[1:-1])}"


def matrix(obj, kind=None, limit=None, priv=None):
    """Object page, effective access by user. Row: user, admin ([admin roles held]),
    status, service, privs {privilege: dict(has, owner (implied by OWNERSHIP), depth, count, title, path, admin (the admin
    role it comes through, else None))}, unknown ([]) over
    the privileges of valid_privs(kind or the object's type) found in the data, via {cls: [granted roles]} ("Read via / Write via"), holders {cls: [grant
    holders]}.
    priv: only users who have it (or OWNERSHIP, which implies it). Users with a path first, then the admin users who
    reach obj only through the real links of an admin role (admin_ways_to; path user->...->admin role->...->obj)."""
    k0 = kind or kinds.get(obj)
    found = cached(("privs_on", k0), lambda: {pv for _, pv, k, _ in privs if k == k0})
    cols = [c for c in valid_privs(k0) if c == "OWNERSHIP" or c in found]
    got = {}
    for r in grantees(obj, kind, limit):
        if r["kind"] == "user" and from_user(r["path"]):
            got.setdefault(r["grantee"], {})[r["privilege"]] = r
    adm, out = admin_users(), []
    for u, g in sorted(got.items()):
        if priv and priv not in g and "OWNERSHIP" not in g:
            continue
        own = "OWNERSHIP" in g
        cells = {}
        for c in cols:
            r = g.get(c)
            cells[c] = dict(has=r is not None, owner=r is None and own, depth=r["depth"] if r else None,
                            count=r["count"] if r else 0, path=r["path"] if r else None, admin=None,
                            title=title(c, r["path"]) if r else "implied by OWNERSHIP" if own else "")
        via, hs = {}, {}
        for pv, r in g.items():
            via.setdefault(priv_class(pv, k0), set()).update(p[1] for p in r["paths"])
            hs.setdefault(priv_class(pv, k0), set()).update(p[-2] for p in r["paths"])
        out.append(dict(user=u, admin=adm.get(u, []), status=status(u), service=is_service(u), privs=cells, unknown=[],
                        via={c: sorted(v) for c, v in via.items()}, holders={c: sorted(v) for c, v in hs.items()}))
    aw = {c: admin_ways_to(obj, {c}, kind) for c in cols}
    for u, a in sorted(adm.items()):
        own = u in aw.get("OWNERSHIP", {})
        if u in got or not any(u in w for w in aw.values()) or (priv and not own and u not in admin_ways_to(obj, {priv}, kind)):
            continue
        cells = {}
        for c in cols:
            ps = aw[c].get(u)
            cells[c] = dict(has=bool(ps), owner=not ps and own, depth=depth(ps[0][:-1], True) if ps else None,
                            count=len(ps or []), path=ps[0] if ps else None,
                            admin=next((x for x in (ps or aw["OWNERSHIP"].get(u) or [[]])[0] if x in ADMIN), None),
                            title=title(c, ps[0]) if ps else "implied by OWNERSHIP" if own else "")
        out.append(dict(user=u, admin=a, status=status(u), service=is_service(u), privs=cells, unknown=[], via={}, holders={}))
    return out


def object_stats(obj, kind=None, priv=None, limit=None):
    """Object page KPIs for priv (None = any; OWNERSHIP implies every privilege): users, admin_users (more users only
    through the real links of an admin role, admin_readers), people, disabled, service, admin (split_users), roles, direct (grant holders),
    owners (roles with an OWNERSHIP grant, whatever priv), deployers (users reaching OWNERSHIP, whatever priv),
    owner_note ("" | "no OWNERSHIP grant in snapshot" | "no user reaches it"), longest (max depth)."""
    every = grantees(obj, kind, limit)
    g = [r for r in every if priv in (None, r["privilege"])]
    has = {r["grantee"] for r in g if r["kind"] == "user" and from_user(r["path"])}
    owns = {r["grantee"] for r in every if r["privilege"] == "OWNERSHIP" and r["kind"] == "user" and from_user(r["path"])}
    us = has | (owns if priv else set())
    adm = admin_readers(obj, priv and {priv, "OWNERSHIP"}, kind)
    direct = {r for r, pv, k in on.get(obj, []) if kind in (None, k) and priv in (None, pv)}
    owners = sorted({r for r, pv, k in on.get(obj, []) if kind in (None, k) and pv == "OWNERSHIP"})
    return dict(users=len(us), admin_users=len(set(adm) - us), **split_users(us, adm),
                roles=len({r["grantee"] for r in g if r["kind"] != "user"}), direct=len(direct), owners=owners,
                deployers=sorted(owns),
                owner_note="" if owns else "no user reaches it" if owners else "no OWNERSHIP grant in snapshot",
                longest=max((r["depth"] for r in g), default=0))


# ---------- has / lacks ----------

def has_lacks(name, obj, user=False):
    """The privileges of obj's type (valid_privs) that name reaches on obj, directly or inherited, and the rest
    (OWNERSHIP left out):
    dict(type, has, lacks, implied (the rest when OWNERSHIP is held: it implies them), text, e.g.
    "SELECT, INSERT, UPDATE but not DELETE, TRUNCATE")."""
    k = kinds.get(obj, "")
    got = privs_on(name, user).get(obj, set())
    valid = valid_privs(k)
    has = [p for p in valid if p in got] + sorted(got - set(valid))
    rest = [p for p in valid if p not in got and p != "OWNERSHIP"]  # not owning is normal, not a gap
    lacks, implied = ([], rest) if "OWNERSHIP" in got else (rest, [])
    text = ", ".join(has) or "nothing"
    text += f" (OWNERSHIP implies {', '.join(implied)})" if implied else f" but not {', '.join(lacks)}" if has and lacks else ""
    return dict(type=k, has=has, lacks=lacks, implied=implied, text=text)


def privs_on(name, user=False):
    """{object: privileges name reaches on it, directly or inherited}, once per data set."""
    def make():
        got = {}
        for r in best_paths(name, user):
            for pv, k, o in granted.get(r, []):
                got.setdefault(o, set()).add(pv)
        return got
    return cached(("privs_on", name, user), make)


# ---------- big accounts: objects rolled up to schema / database ----------

CLS_ORDER = ["read", "write", "own", "use", "manage", "admin"]


def group_key(r, level):
    """Group of a grants() row: "DB.SCHEMA" (level schema) or "DB" (level database); an object outside any schema
    (level schema: a database grant such as CREATE SCHEMA) or outside any database (a warehouse) stays itself."""
    db, sc = r["database"], r["schema"]
    if level == "database":
        return db or r["object"]
    return f"{db}.{sc}" if sc else r["object"]


def in_scope(r, scope):
    """A grants() / holds_of() row inside scope ("DB.SCHEMA", or a database name); no scope: every row."""
    return not scope or r["database"] == scope or (bool(r["schema"]) and f'{r["database"]}.{r["schema"]}' == scope)


def scopes(rows):
    """Valid scopes (?schema=) of rows: their schemas and databases."""
    return {f'{r["database"]}.{r["schema"]}' for r in rows if r["schema"]} | {r["database"] for r in rows if r["database"]}


def finding_index():
    """Where the findings sit: ({graph node id: {finding index}}, {(from node id, to, privilege): {finding index}},
    findings list)."""
    def make():
        fs, nodes, edges = cached("findings", findings), {}, {}
        for i, f in enumerate(fs):  # keyed by graph node id (uid): a user's findings never land on a role of its name
            for n in {uid(f["grantee"], f["user"])} | ({f["path"][-1]} if len(f["path"]) > 1 else set()):
                nodes.setdefault(n, set()).add(i)
            if f["edge"]:
                x, y, pv = f["edge"]
                edges.setdefault((uid(x, f["user"] and x == f["grantee"]), y, pv), set()).add(i)
        return nodes, edges, fs
    return cached("findex", make)


def by_first(fe):
    """finding_index()'s edges by their first node: {node: [((a, b, pv), ids)]}."""
    out = {}
    for k, ids in fe.items():
        out.setdefault(k[0], []).append((k, ids))
    return out


def rules_of(ids):
    """[(num, severity, title)] of findings by index, one per rule, in rule order."""
    fs = finding_index()[2]
    worst = {}
    for i in ids:
        n = fs[i]["num"]
        worst[n] = min(worst.get(n, "Low"), sev_of(fs[i]), key=SEV_ORDER.index)
    return [(n, worst[n], RULES[n][0]) for n in sorted(worst, key=int)]


def group_objects(rows, level="schema", keys=None):
    """grants() rows rolled up to schema ("DB.SCHEMA") or database: one row per group, most objects first.
    Row: group, level (schema | database | object for account-level objects), database, schema, objects (count),
    names, classes (read/write/own/use/manage/admin), sensitive (objects), findings (findings on its objects),
    holders (grant holder roles). keys: group_key() of each row when the caller has them."""
    by, fi, s = {}, finding_index()[0], sensitive()
    for r, k in zip(rows, keys or [group_key(r, level) for r in rows]):
        by.setdefault(k, []).append(r)
    res = []
    for key, rs in by.items():
        f = rs[0]  # the first row of a group gives its level, database and schema
        lv = ("schema" if level == "schema" and f["schema"] else "database" if level == "database" and f["database"]
              else "object")
        names = sorted({r["object"] for r in rs})
        cls = {r["cls"] for r in rs}
        hs = set().union(*{id(r["holders"]): r["holders"] for r in rs}.values())  # rows of one holder set share a list
        res.append(dict(group=key, level=lv, database=f["database"], schema=f["schema"] if lv == "schema" else "",
                        names=names, classes=[c for c in CLS_ORDER if c in cls], holders=sorted(hs),
                        objects=len(names), sensitive=sum(o in s for o in names),
                        findings=len({i for o in names for i in fi.get(o, ())})))
    return sorted(res, key=lambda g: (-g["objects"], g["group"]))


MAX_OBJECTS = 12  # objects drawn one by one; more roll up into groups (the React graph shows 12 boxes per lane, graphs.ts MAX_BOXES)


def lean_rows(rows, start, user, default_only=False, limit=None):
    """The grants() rows a graph draws first: without databases and schemas themselves, future grants, and what only
    PUBLIC gives (unless start is PUBLIC). Returns (rows, what was left out in words); all rows when none would stay."""
    sts, kids, _, _ = fast(start, user, default_only, limit)

    def below(todo, stop=None):
        seen = set()
        while todo:
            x = todo.pop()
            if x not in seen and x != stop:
                seen.add(x)
                todo += kids.get(x, [])
        return seen
    if start == "PUBLIC" and not user:
        mine, pub = below(["PUBLIC"]), set()
    else:
        mine = below([s[-1] for s in sts if "PUBLIC" not in s[1:]], "PUBLIC")
        pub = below(["PUBLIC"])
    out, left, cut = [], {}, {}  # cut: path lists without PUBLIC, kept shared between rows as grant_rows() shares them
    for r in rows:
        hs = r["holders"]
        if not any(h in mine for h in hs):
            left.setdefault("reached only through PUBLIC", set()).add(r["object"])
        elif r["type"] in ("DATABASE", "SCHEMA"):
            left.setdefault("databases and schemas", set()).add(r["object"])
        elif r["type"].startswith("FUTURE"):
            left.setdefault("future grants", set()).add(r["object"])
        elif not any(h in pub for h in hs):
            out.append(r)
        else:
            k = id(r["paths"])
            if k not in cut:
                cut[k] = [p for p in r["paths"] if "PUBLIC" not in p[1:]]
            if len(cut[k]) < len(r["paths"]):
                left.setdefault("with a PUBLIC route too", set()).add(r["object"])
            out.append(r | dict(holders=[h for h in hs if h in mine], paths=cut[k]))
    return (out, ", ".join(f"{len(v):,} {k}" for k, v in left.items())) if out else (rows, "")


def graph_input(start, schema=None, max_objects=MAX_OBJECTS, default_only=False, limit=None, user=None, otype=None,
                cat=None, lean=False):
    """User / role graph for any account size: grants() of start (USAGE on databases and schemas left out). Over
    max_objects objects, objects become schema nodes, or database nodes when there are more schemas than that; an
    object outside a schema (a database grant, a warehouse) stays an object node. schema="DB.SCHEMA" (or a database
    name, see in_scope): only that scope's objects and the roles that reach them (grouped by schema, else by object
    type, if still over). user: start is a user (None: kind_of). None when nothing is reached. Returns dict(lanes,
    edges [(a, b) role links, (holder, object, cls, privilege), (holder, group, cls, privilege, objects)], notes (see
    notes()), info (graph_info() plus {group: count, noun, sensitive, findings}), kinds {group node: schema | database
    | type-group}, header e.g. "1,234 objects, grouped by schema", level (object | schema | database | type), shown,
    total, groups (group_objects() when grouped by schema or database), types {type-group: object type}).
    default_only, limit: as grants(). otype: only objects of this type ("TABLE"), drawn one by one. cat: only the
    privileges of this priv_cat() (a Privileges tab; "usage" keeps database and schema USAGE), no role without one.
    lean: only lean_rows(); left says what was left out, rows are the drawn ones."""
    user = kind_of(start) == "user" if user is None else user
    sid = uid(start, user)
    every = [r for r in grants(start, user, default_only, limit)
             if (priv_cat(r["privilege"], r["type"]) == cat if cat else
                 not (r["privilege"] == "USAGE" and r["type"] in ("DATABASE", "SCHEMA")))]
    rows = [r for r in every if in_scope(r, schema) and otype in (None, r["type"])]
    rows, left = lean_rows(rows, start, user, default_only, limit) if lean else (rows, "")
    if not rows:
        return None
    objs = list(dict.fromkeys(r["object"] for r in rows))
    n_schemas = len({group_key(r, "schema") for r in rows})
    if len(objs) <= max_objects or otype:
        level = "object"
    elif schema and "." not in schema and n_schemas > 1:  # a database: its schemas
        level = "schema"
    elif schema:
        level = "type"
    else:
        level = "schema" if n_schemas <= max_objects else "database"

    def group(r):  # the group box of r, None when its object is drawn itself
        if level == "type":
            return f"{schema} · {r['type']}"
        within = r["schema"] if level == "schema" else level == "database" and r["database"]
        return group_key(r, level) if within else None

    gs = [group(r) for r in rows]
    ks = [g or r["object"] for r, g in zip(rows, gs)]  # the end box of each row

    sts, kids, _, hops = fast(start, user, default_only, limit)
    if level == "object":
        part = [x[:-1] for r in rows for x in r["paths"]]
    else:  # one listing per holder, not per object: thousands of objects share a few hundred holders
        part = [p for h in sorted({h for r in rows for h in r["holders"]}) for p in listed(sts, kids, hops, {h})]
    if schema is None and not cat:  # roles that lead to no object still show
        part += list(shortest(sts, kids, hops).values())
    if left and start != "PUBLIC":
        part = [p for p in part if "PUBLIC" not in p[1:]]
    part = [[sid] + p[1:] for p in part]
    ch = chains(part)
    d = {n: min(v) for n, v in ch.items()}
    nodes = set(d) - {sid}
    ends = list(dict.fromkeys(ks))
    word = {"object": "Object" if len(ends) == 1 else "Objects", "schema": "Schemas", "database": "Databases",
            "type": "Object types"}[level]
    lanes = ([("User" if user else "Role", [sid])]
             + by_depth(nodes, d, "Depth {}", range(1 if user else 2, max([d[n] for n in nodes] + [0]) + 1))
             + [(word, ends)])
    edges, per, members, okey = role_links(part), {}, {}, {}
    for r, k in zip(rows, gs):
        if k:
            members.setdefault(k, set()).add(r["object"])
            okey[r["object"]] = k
            for h in r["holders"]:
                per.setdefault((h, k, r["cls"], r["privilege"]), set()).add(r["object"])
    edges += priv_links([r for r, k in zip(rows, gs) if not k])
    edges += [(a, b, c, pv, len(o)) for (a, b, c, pv), o in per.items()]
    bi = builtin_info() if schema is None and not otype else None
    if bi and "PUBLIC" in nodes | {sid}:  # Snowflake's own grants: one fold box under PUBLIC
        lanes[-1] = (lanes[-1][0], lanes[-1][1] + [BUILTIN_NODE])
        edges.append(("PUBLIC", BUILTIN_NODE, "use", "USAGE", bi["objects"]))
    info, fi, sens = graph_info(lanes, edges, okey), finding_index()[0], sensitive()
    for g, os_ in members.items():
        info.setdefault(g, {}).update(count=len(os_), noun="object" if len(os_) == 1 else "objects",
                                      sensitive=sum(o in sens for o in os_),
                                      findings=len({i for o in os_ for i in fi.get(o, ())}))
    how = {"schema": ", grouped by schema", "database": ", grouped by database", "type": ", grouped by object type"}
    header = (f"{len(objs):,} {otype.lower() + ' ' if otype else ''}object{'s' * (len(objs) != 1)}"
              + (f" in {schema}" if schema else "")
              + how.get(level, ""))
    kinds_ = {g: "type-group" if level == "type" else level for g in members}
    nts = notes(ch, nodes)
    if bi and BUILTIN_NODE in lanes[-1][1]:
        kinds_[BUILTIN_NODE] = "fold"
        info[BUILTIN_NODE] = dict(count=bi["grants"], noun="built-in grants")
        nts[BUILTIN_NODE] = ("hidden", f"{bi['grants']} grants Snowflake makes to every account through PUBLIC, "
                                       f"{bi['objects']} objects: {', '.join(bi['roles'])}\nShow built-in draws them")
    return dict(lanes=lanes, edges=edges, notes=nts, info=info, kinds=kinds_, header=header, level=level, left=left, rows=rows,
                shown=len(objs), total=len({r["object"] for r in every}),
                groups=group_objects(rows, level, ks) if level in ("schema", "database") else [],
                types={k: r["type"] for r, k in zip(rows, gs)} if level == "type" else {})


SUMMARY_ROLES, SUMMARY_LANES = 30, 6  # over this many role boxes or role lanes a graph is drawn as a summary


def too_big(g):
    """Does a graph_input() graph need the summary? Role lanes counted with a run of 3+ lanes of one role each
    as one lane."""
    sizes = [len(ns) for _, ns in g["lanes"][1:-1]]
    n, i = 0, 0
    while i < len(sizes):
        j = i
        while j < len(sizes) and sizes[j] == 1:
            j += 1
        i = j if j - i >= 3 else i + 1
        n += 1
    return sum(sizes) > SUMMARY_ROLES or n > SUMMARY_LANES


def summary(g):
    """A big graph_input() graph as start -> roles granted directly -> one "⋯ N roles ⋯" box per granted role (the
    roles between it and its grant holders) -> grant holders -> objects / groups. Granted roles and holders ranked by
    objects reached (the graph shows the first 12 per lane); no also-deeper links. Returns a copy of g with
    kinds[fold box] = "fold" and folded = the number of roles hidden in fold boxes."""
    lanes, edges = g["lanes"], g["edges"]
    sid, ends = lanes[0][1][0], lanes[-1][1]
    depth = {n: int(lab.split()[-1]) for lab, ns in lanes[1:-1] for n in ns}
    kids, objs = {}, {}
    for e in edges:
        if len(e) == 2:
            kids.setdefault(e[0], []).append(e[1])
        else:  # objects a holder grants on; a group counts its objects (the most of any privilege)
            t = objs.setdefault(e[0], {})
            t[e[1]] = max(t.get(e[1], 0), e[4] if len(e) > 4 else 1)
    objs = {h: sum(t.values()) for h, t in objs.items()}
    direct = lanes[1][1]
    below = {}
    for r in direct:
        seen, todo = set(), list(kids.get(r, []))
        while todo:
            x = todo.pop()
            if x not in seen and x != r:
                seen.add(x)
                todo += kids.get(x, [])
        below[r] = seen
    rank = lambda xs, n: sorted(xs, key=lambda x: (-n(x), x))
    reached = lambda r: sum(objs.get(h, 0) for h in below[r] | {r})
    direct = rank(direct, reached)
    by_end = {}
    for e in edges:
        if len(e) > 2 and e[0] not in direct:
            by_end.setdefault(e[1], set()).add(e[0])
    # the best holder of every object / group first, then the second best of each: no group is left without a line
    queues = [rank(hs, objs.get) for hs in by_end.values()]
    holders = list(dict.fromkeys(q[i] for i in range(max(map(len, queues), default=0)) for q in queues if i < len(q)))
    out, folds, notes, hidden = [(sid, r) for r in direct], [], {}, set()
    for i, r in enumerate(direct[:12]):  # the graph shows 12 a lane: no fold box for a granted role it never draws
        mids = {x for x in below[r] if x not in objs and x not in direct}
        word = f"{len(mids)} role" + "s" * (len(mids) != 1)
        fid = f"⋯ {word} ⋯" + " " * i  # unique when two boxes fold as many roles
        if mids:
            folds.append(fid)
            hidden |= mids
            deep = max(depth.get(x, 0) for x in mids)
            notes[fid] = (f"down to D{deep}", f"{word} between {r} and its grant holders, the deepest at "
                                             f"depth {deep}\nShow full chain draws them")
            out.append((r, fid))
        for h in sorted(below[r] & set(holders)):
            out.append((r, h) if h in kids.get(r, []) or not mids else (fid, h))
    out += [e for e in edges if len(e) > 2]
    keep = set(direct) | set(holders) | {sid}
    new = [lanes[0], ("Granted roles", direct)] + [("Roles between", folds)] * bool(folds) \
        + [("Grant holders", holders)] * bool(holders) + [lanes[-1]]
    return g | dict(lanes=new, edges=out, notes={n: v for n, v in g["notes"].items() if n in keep} | notes,
                    kinds=g["kinds"] | {f: "fold" for f in folds}, folded=len(hidden))


def graph_info(lanes, edges, okey=None):
    """Rule hits and Has / Lacks of any graph (the graph's info): {node: {rules}} for the drawn nodes with
    findings, {(a, b, cls): {rules, has, lacks}} for the drawn edges a finding applies to, Has / Lacks on arrows into
    single objects. okey: {object: its group node} when objects are grouped (their findings go to the group)."""
    fi, fe, _ = finding_index()
    okey, info = okey or {}, {}
    drawn_nodes = {n for _, ns in lanes for n in ns}
    hit = {n: set(fi.get(n, ())) for n in drawn_nodes}
    for o, g in okey.items():
        hit.setdefault(g, set()).update(fi.get(o, ()))
    for n, ids in hit.items():
        if ids:
            info[n] = dict(rules=rules_of(ids))
    drawn = {e[:3] if len(e) > 2 else (e[0], e[1], "inherit"): e for e in edges}
    by = cached("findex_by", lambda: by_first(fe))  # only the finding edges that leave a drawn box, not all of them
    for (a, b, pv), ids in (x for n in drawn_nodes for x in by.get(n, ())):
        k = (a, okey.get(b, b), priv_class(pv, kinds.get(b, ""))) if pv else (a, b, "inherit")
        if k in drawn:
            x = info.setdefault(k, {})
            x["rules"] = sorted(set(x.get("rules", [])) | set(rules_of(ids)), key=lambda t: int(t[0]))
    for k, e in drawn.items():
        if len(e) == 4 and e[1] in kinds:
            x = has_lacks(node_name(e[0]), e[1], node_kind(e[0]) == "user")
            info.setdefault(k, {}).update(has=x["has"], lacks=x["lacks"])
    return info


# ---------- removal and requests ----------

def sql_name(n):
    """A role, user or column name for copy-paste SQL: plain upper-case names as they are, anything else quoted, so a
    crafted name can't add a statement."""
    return n if re.fullmatch(r"[A-Z_][A-Z0-9_$]*", n) else ident(n)


def sql_obj(o):
    """DB.SCHEMA.OBJECT for copy-paste SQL, each part through sql_name."""
    return ".".join(sql_name(p) for p in o.split(".", 2))


def role_edge(grantee, role, user=False):
    return dict(grantee=grantee, to=role, priv=None, kind=None, user=user)


def priv_edge(role, pv, k, obj):
    return dict(grantee=role, to=obj, priv=pv, kind=k, user=False)


def holder_edge(role, pv, obj):
    """The grant edge of pv on obj held by role itself."""
    return priv_edge(role, pv, next(k for p, k, o in granted[role] if p == pv and o == obj), obj)


def role_sql(n):
    """ROLE R, or DATABASE ROLE DB.R for a database role, in GRANT / REVOKE."""
    return f"DATABASE ROLE {sql_obj(n)}" if role_kind(n) == "database" else f"ROLE {sql_name(n)}"


def revoke(e, pvs=None):
    """(infrastructure-as-code text, equivalent SQL) to remove one grant edge; pvs: several privileges of the same role
    on the same object, in one statement. OWNERSHIP can't be revoked in Snowflake, only transferred."""
    g, x, k = e["grantee"], e["to"], e["kind"]
    if e["priv"] is None:
        who = "USER" if e["user"] else "ROLE"
        return (f"Remove in the infrastructure-as-code repo: role {x} granted to {who.lower()} {g}",
                f"REVOKE {role_sql(x)} FROM {'USER ' + sql_name(g) if e['user'] else role_sql(g)};")
    pv, k = ", ".join(pvs or [e["priv"]]), k.replace("_", " ")  # DATABASE_ROLE -> DATABASE ROLE in SQL
    if k == "ACCOUNT":
        return (f"Remove in the infrastructure-as-code repo: {pv} on account granted to role {g}",
                f"REVOKE {pv} ON ACCOUNT FROM {role_sql(g)};")
    if k.startswith("FUTURE"):
        kk, where = k.replace("FUTURE ", "") + "S", x.rsplit(".", 1)[0]
        place = "SCHEMA " if "." in where else "DATABASE "
        return (f"Remove in the infrastructure-as-code repo: {pv} on future {kk.lower()} in {place.lower()}{where} "
                f"granted to role {g}", f"REVOKE {pv} ON FUTURE {kk} IN {place}{sql_obj(where)} FROM {role_sql(g)};")
    if pv == "OWNERSHIP":
        return (f"Transfer ownership in the infrastructure-as-code repo: {k.lower()} {x}, now owned by role {g}",
                f"GRANT OWNERSHIP ON {k} {sql_obj(x)} TO ROLE <new owner role> COPY CURRENT GRANTS;")
    return (f"Remove in the infrastructure-as-code repo: {pv} on {k.lower()} {x} granted to role {g}",
            f"REVOKE {pv} ON {k} {sql_obj(x)} FROM {role_sql(g)};")


def fix_text(edges):
    """(iac, sql) for several grant edges; the privileges of one role on one object go in one statement."""
    groups = {}
    for e in edges:
        key = (e["grantee"], e["to"], e["kind"], e["priv"] == "OWNERSHIP") if e["priv"] else (e["grantee"], e["to"])
        groups.setdefault(key, {})[e["priv"]] = e
    ts = [revoke(next(iter(es.values())), None if None in es else sorted(es)) for es in groups.values()]
    return "; ".join(t[0] for t in ts), " ".join(t[1] for t in ts)


def with_sql(c):
    """A Compare / Request change (op grant | revoke, role | privilege + objectType + object, to, toUser) plus its SQL
    and roleDb / toDb (database roles, from the grant data), so no page writes SQL or guesses a role's kind."""
    to = f"USER {sql_name(c['to'])}" if c["toUser"] else role_sql(c["to"])
    r = c.get("role")
    if c["op"] == "revoke":
        e = role_edge(c["to"], r, c["toUser"]) if r else priv_edge(c["to"], c["privilege"], c["objectType"], c["object"])
        sql = revoke(e)[1]
    elif r:
        sql = f"GRANT {role_sql(r)} TO {to};\n-- undo: REVOKE {role_sql(r)} FROM {to};"
    else:
        sql = f"GRANT {c['privilege']} ON {c['objectType'].replace('_', ' ')} {sql_obj(c['object'])} TO {to};"
    return c | dict(sql=sql, roleDb=bool(r) and role_kind(r) == "database",
                    toDb=not c["toUser"] and role_kind(c["to"]) == "database")


def lose(e):
    """Users who lose something when grant edge e goes, net of their other paths: a role edge -> users who no longer
    reach the role; a privilege edge -> users who no longer hold that privilege on the object. Once per edge."""
    return cached(lose_key(e), lambda: losing(e))


def losing(e):
    g, x, out = e["grantee"], e["to"], set()
    hs = {r for r, pv, k in on.get(x, []) if pv == e["priv"]} - {g}  # other holders of the privilege
    for v in users_through(g, e.get("user")):
        sts, kids, cnt, _ = cached(("walk", v), lambda: fast(v, True))  # counted, not listed: big accounts stay fast
        if e["priv"] is None:  # every path to x uses the link g -> x
            via = sum(s == [v, x] for s in sts) if e.get("user") else cnt.get(g, 0) * kids.get(g, []).count(x)
            if via == cnt.get(x, 0):
                out.add(v)
        elif not any(h in cnt for h in hs):
            out.add(v)
    return out


def tidy_stamp():
    """This code's version, for tidy(): a data set tidied by older code is tidied again."""
    return cached_stamp()[:12]


@functools.cache
def cached_stamp():
    return hashlib.sha1(pathlib.Path(__file__).read_bytes()).hexdigest()


def rules_stamp():
    """What rule results depend on besides the data: this code and the settings it reads from the environment."""
    src = pathlib.Path(__file__).read_bytes()
    names = sorted(set(re.findall(rb'environ\.get\(\s*"(\w+)"', src)))  # the name may sit on the next line
    return hashlib.sha1(src + repr([(n, os.environ.get(n.decode())) for n in names]).encode()).hexdigest()


DUCKS = weakref.WeakSet()  # the duck() connections alive: a dropped data set's goes with it; the rest closed at exit


@atexit.register
def close_ducks():
    for con in list(DUCKS):
        con.close()


def duck_table(con, name, cols, rows):
    """Table name (cols: "NAME TYPE, ...") from Python rows, one list per column unnested side by side."""
    pairs = [c.split(" ") for c in cols.split(", ")]
    vals = [list(v) for v in zip(*rows)] or [[] for _ in pairs]
    con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT "
                + ", ".join(f"UNNEST(?::{t}[]) AS {c}" for c, t in pairs), vals)


def duck():
    """An in-memory DuckDB connection holding this data set's role links (E: parent, child, K grant rows), the start
    roles of every user (S) and the path counts between roles (RP: role, reached role, paths, itself included), from one
    SQL walk, one INSERT ... GROUP BY per hop; once per data set. A user's paths to a role are the sum over its start
    roles (= fast(user, True)'s counts). None without duckdb, or when a loop or MAX_HOPS makes the counted walk differ
    (the Python walk handles those)."""
    def make():
        try:
            import duckdb
        except ImportError:
            return None
        if loops():
            return None
        con = duckdb.connect()
        DUCKS.add(con)
        con.execute("SET enable_progress_bar = false")
        duck_table(con, "E", "P VARCHAR, C VARCHAR", [(r, c) for r, cs in holds.items() for c in cs])
        duck_table(con, "S", "V VARCHAR, R VARCHAR", [(v, r) for v in dict.fromkeys(list(users) + list(roles_of)) for r in
                                                      roles_of.get(v, []) + ([] if "PUBLIC" in roles_of.get(v, []) else ["PUBLIC"])])
        con.execute("CREATE OR REPLACE TABLE E AS SELECT P, C, COUNT(*) AS K FROM E GROUP BY P, C")  # K: as dag() counts duplicates
        con.execute("CREATE TABLE CUR AS SELECT DISTINCT R, R AS X, 1::HUGEINT AS N FROM (SELECT P AS R FROM E UNION "
                    "SELECT C FROM E UNION SELECT R FROM S UNION SELECT UNNEST(?::VARCHAR[]))", [list(roles)])
        con.execute("CREATE TABLE RP AS SELECT * FROM CUR")
        try:
            for _ in range(MAX_HOPS - 1):  # a user's hop 1 is its start role
                con.execute("CREATE OR REPLACE TABLE CUR AS SELECT CUR.R, E.C AS X, SUM(CUR.N * E.K)::HUGEINT AS N "
                            "FROM CUR JOIN E ON E.P = CUR.X GROUP BY CUR.R, E.C")
                if not con.execute("SELECT COUNT(*) FROM CUR").fetchone()[0]:
                    break
                con.execute("INSERT INTO RP SELECT * FROM CUR")
            else:
                raise OverflowError("paths longer than MAX_HOPS")  # counts() caps them
            con.execute("CREATE OR REPLACE TABLE RP AS SELECT R, X, SUM(N)::HUGEINT AS N FROM RP GROUP BY R, X")
        except (duckdb.Error, OverflowError):  # more than 2^127 paths, or MAX_HOPS: the Python walk answers
            con.close()
            return None
        return con
    return cached("duck", make)


def read_shares():
    """{role: (data objects reached, of them read only, of them written or owned, of them owned, schema CREATE grants
    reached)} for every role, from
    the roles each role reaches (RP in duck(), itself included) joined with the holders' own data grants,
    once per data set: rules 17 and 23 then walk only the roles they can flag. None without duck()."""
    def make():
        con = duck()
        if con is None:
            return None
        duck_table(con, "OWN", "X VARCHAR, O VARCHAR, C VARCHAR", [(x, o, c) for x in roles for o, cs in own_use(x).items() for c in cs])
        got = con.execute("""SELECT R, COUNT(*), COUNT(*) FILTER (WHERE RD AND NOT WR), COUNT(*) FILTER (WHERE WR),
                COUNT(*) FILTER (WHERE OW)
            FROM (SELECT RP.R, OWN.O, BOOL_OR(OWN.C = 'read') AS RD, BOOL_OR(OWN.C IN ('write', 'own')) AS WR,
                         BOOL_OR(OWN.C = 'own') AS OW
                  FROM RP JOIN OWN ON OWN.X = RP.X GROUP BY RP.R, OWN.O) GROUP BY R""").fetchall()
        duck_table(con, "CR", "X VARCHAR", [(x,) for x in roles for pv, k, _ in granted.get(x, [])
                                             if k == "SCHEMA" and pv.startswith("CREATE ")])
        made = dict(con.execute("SELECT RP.R, COUNT(*) FROM RP JOIN CR ON CR.X = RP.X GROUP BY RP.R").fetchall())
        out = {r: (n, ro, st, ow, made.get(r, 0)) for r, n, ro, st, ow in got}
        return out | {r: (0, 0, 0, 0, k) for r, k in made.items() if r not in out}
    return cached("shares", make)


def lose_all(edges):
    """lose(e) for many edges at once: role links from one DuckDB query (a user loses the role when every path to it
    uses the link: paths(user, grantee) x links(grantee, role) = paths(user, role)); privilege edges as users who reach
    the grantee and no other holder. Without duck() each edge walks per user in lose()."""
    con = duck()
    todo = {lose_key(e): e for e in edges if lose_key(e) not in memo}
    if con is None or not todo:
        return
    # a role link G -> X (K grant rows) or a user's grant of X (U set): who has no path to X without it
    ask = list(dict.fromkeys((e["grantee"], e["to"], bool(e.get("user"))) for e in todo.values() if e["priv"] is None))
    got = {}
    if ask:
        duck_table(con, "Q", "G VARCHAR, X VARCHAR, U BOOLEAN", ask)
        # a user's paths to a role: the sum over its start roles S of the role paths RP
        sql = """WITH UG AS (SELECT Q.G, Q.X, S.V, SUM(RP.N) AS N FROM Q JOIN RP ON RP.X = Q.G JOIN S ON S.R = RP.R
                             WHERE NOT Q.U GROUP BY Q.G, Q.X, S.V),
                      UX AS (SELECT Q.G, Q.X, S.V, SUM(RP.N) AS N FROM Q JOIN RP ON RP.X = Q.X JOIN S ON S.R = RP.R
                             WHERE NOT Q.U GROUP BY Q.G, Q.X, S.V),
                      ME AS (SELECT Q.G, Q.X, SUM(RP.N) AS N FROM Q JOIN S ON S.V = Q.G JOIN RP ON RP.R = S.R AND RP.X = Q.X
                             WHERE Q.U GROUP BY Q.G, Q.X)
                 SELECT UG.G, UG.X, FALSE, UG.V FROM UG JOIN UX USING (G, X, V) JOIN E ON E.P = UG.G AND E.C = UG.X
                 WHERE UG.N * E.K = UX.N
                 UNION ALL
                 SELECT ME.G, ME.X, TRUE, ME.G FROM ME
                 JOIN (SELECT V, R, COUNT(*) AS K FROM S GROUP BY V, R) D ON D.V = ME.G AND D.R = ME.X WHERE ME.N = D.K"""
        try:
            rows = con.execute(sql).fetchall()
        except Exception:  # duckdb.Error, e.g. a product past HUGEINT: lose() walks per edge
            return
        for g, x, u, v in rows:
            got.setdefault((g, x, u), set()).add(v)
    for k, e in todo.items():
        g, x = e["grantee"], e["to"]
        if e["priv"] is None:
            memo[k] = got.get((g, x, bool(e.get("user"))), set())
        elif e.get("user"):
            memo[k] = losing(e)
        else:
            hs = {r for r, pv, _ in on.get(x, []) if pv == e["priv"]} - {g}
            memo[k] = set(users_through(g)).difference(*(ups(h)[1] for h in hs))


def lose_key(e):
    return ("lose",) + tuple(e.values())


def losers(edges, privs, obj):
    """Users who no longer hold one of privs on obj once every edge in edges is cut (each of their paths uses one):
    reach without the cut links, per user who reaches a cut. A privilege None: any one of them."""
    gone = {(e["grantee"], e["to"]) for e in edges}
    hs = [{r for r, pv, k in on.get(obj, []) if q in (None, pv) and (r, obj) not in gone} for q in privs]
    us = set().union(*(users_through(e["grantee"], e.get("user")) for e in edges))
    out = set()
    for v in us:
        left = reach_without(v, True, gone)
        if any(not h & left for h in hs):
            out.add(v)
    return out


def removal(user, priv, obj, is_user=True):
    """Ways to remove priv on obj from user (or a role, is_user=False), fewest users losing it first, then closest to
    the user: one option per grant edge that every path uses (a choke point, found by counting paths, not listing
    them); when no single grant to the user cuts every path, one option revoking each granted role on a path (all
    needed). Option: edges, edge (first), iac, sql, affects (users who lose priv on obj, net of their other paths),
    users. priv None: everything held on obj, role links only."""
    t = tally(fast(user, is_user), holding(obj, lambda pv: priv in (None, pv)))
    if not t["total"]:
        return []
    first, out = first_path(t, obj), []

    def option(edges, order):
        iac, sql = fix_text(edges)
        us = losers(edges, [priv], obj)
        out.append(dict(edges=edges, edge=edges[0], iac=iac, sql=sql, affects=len(us), users=sorted(us), order=order))

    for i, (x, y) in enumerate(zip(first, first[1:])):
        if y == "PUBLIC" or (priv is None and y == obj) or via_link(t, x, None if y == obj else y, is_user, i == 0 and is_user) != t["total"]:
            continue  # every user holds PUBLIC: not revocable
        option([holder_edge(x, priv, obj) if y == obj else role_edge(x, y, i == 0 and is_user)], i)
    down = t["down"]  # a role's own grant has no role link
    firsts = list(dict.fromkeys(s[1] for s in t["sts"] if down.get(s[-1]))) if is_user else \
        [r for r in dict.fromkeys(t["kids"].get(user, [])) if down.get(r)]
    if not any(o["order"] == 0 for o in out) and "PUBLIC" not in firsts and (is_user or not t["w"].get(user)):
        option([role_edge(user, r, is_user) for r in firsts], -1)
    return sorted(out, key=lambda r: (r["affects"], r["order"]))


def reaches_admin(role):
    return any(r in ADMIN for r in bfs([role]))


def ask_for(priv, obj):
    """Functional roles that reach priv on obj, fewest effective privileges first, then the closest to the grant:
    [dict(role, privileges, path)]. Build roles (BUILD) and roles that reach an admin role are never suggested."""
    out = {x: p + [obj] for x, p in reverse(obj, priv).items() if role_kind(x) == "functional"
           and not any(fnmatch.fnmatch(x, b) for b in BUILD) and not reaches_admin(x)}
    return sorted((dict(role=r, privileges=sum(len(granted.get(y, [])) for y in bfs([r])), path=p)
                   for r, p in out.items()), key=lambda r: (r["privileges"], len(r["path"]), r["role"]))


def closest_up(priv, obj):
    """Can they? No: the shortest chain grantee->...->holder->obj holding priv on obj, from a user when one reaches it
    (the first such up() lists), else the first holder; None when nobody holds it. BFS, no path listing."""
    hs = list(dict.fromkeys(r for r, pv, k in on.get(obj, []) if pv == priv))
    if not hs:
        return None
    dist = {v: 1 for v in list(users_of) + ["PUBLIC"] if users_on(v)}  # hops up to a user
    todo = list(dist)
    while todo:
        nxt = []
        for v in todo:
            for c in holds.get(v, []):
                if c not in dist:
                    dist[c] = dist[v] + 1
                    nxt.append(c)
        todo = nxt
    near = min((dist[h] for h in hs if h in dist), default=None)
    if near is None:
        return [hs[0], obj]
    p = [next(h for h in hs if dist.get(h) == near)]
    while dist[p[-1]] > 1:
        p.append(next(g for g in held_by.get(p[-1], []) if dist.get(g) == dist[p[-1]] - 1))
    return [uid(users_on(p[-1])[0], True)] + p[::-1] + [obj]


def containers(obj, kind=None):
    """[(type, name)] a statement on obj also needs USAGE on (Snowflake checks them before the object privilege): its
    database, and its schema for an object inside one. None for a database or an account-level object."""
    k = (kind or kinds.get(obj) or "").replace("FUTURE ", "")
    db, sc, _ = split_name(obj, k)
    if not db or k == "DATABASE":
        return []
    return [("DATABASE", db)] + ([("SCHEMA", f"{db}.{sc}")] if sc and k != "SCHEMA" else [])


def usage_reach(typ, name):
    """(roles, users) that reach USAGE, OWNERSHIP or IMPORTED PRIVILEGES (a shared database: its schemas too) on a
    database or schema through any role (primary and secondary
    roles together, as a query is checked). A database role has USAGE on its own database (Snowflake grants it when
    the role is made). Future grants don't count: they only reach schemas made later, which then hold their own
    grant. Once per data set; reach only, no paths."""
    def make():
        hs = {r for r, pv, k, o in privs if k == typ and o == name and pv in ("USAGE", "OWNERSHIP", "IMPORTED PRIVILEGES")}
        if typ == "DATABASE":
            hs |= {r for r in db_roles if role_db(r) == name}
        else:  # IMPORTED PRIVILEGES on a shared database cover its schemas too
            db = name.split(".", 1)[0]
            hs |= {r for r, pv, k, o in privs if k == "DATABASE" and o == db and pv == "IMPORTED PRIVILEGES"}
        rs, us = set(), set()
        for h in hs:
            x, u = ups(h)
            rs |= x
            us |= u
        return rs, us
    return cached(("usage_reach", typ, name), make)


def admin_reach():
    """(roles, users) that hold an admin role: never reported as blocked (an admin can give itself the USAGE; TF_CAN
    does the same)."""
    def make():
        rs, us = set(), set()
        for r in ADMIN & set(roles):
            x, u = ups(r)
            rs |= x
            us |= u
        return rs, us
    return cached("admin_reach", make)


def usage_gaps(name, obj, user=True, kind=None):
    """The containers of obj (containers()) name has no USAGE on through any role it reaches: [(type, name)]. A
    privilege on obj without them is blocked: Snowflake refuses the statement."""
    i = 1 if user else 0
    if name in admin_reach()[i]:
        return []
    return [(t, c) for t, c in containers(obj, kind) if name not in usage_reach(t, c)[i]]


INSIDE_NEEDS = {"read": ("SELECT",), "dml": ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"), "ddl": ("OWNERSHIP",)}


def inside_access(name, user, scope, mode, rows=None):
    """Can they? on a database or schema: every table and view in it (is_data) with what name holds, and whether that
    is enough to read (SELECT), read and change data (DML) or own it (DDL: OWNERSHIP, what ALTER and DROP need), with
    USAGE on its database and schema (else blocked). OWNERSHIP or an admin role's real links give everything. rows:
    grants(name, user) when the caller has them. dict(rows [dict(object, type, ok, has, missing, blocked)], cannot
    first, then by name; create: the CREATE privileges held on the schema itself, for new objects)."""
    k = kinds[scope]
    db, sc, _ = split_name(scope, k)
    held = {}
    for r in rows if rows is not None else grants(name, user):
        held.setdefault(r["object"], set()).add(r["privilege"])
    adm = set().union(set(), *(admin_objects(x) for x in held_admin(name, user)))
    out = []
    for o in objects:
        if not is_data(kinds[o]):
            continue
        d, s, _ = split_name(o, kinds[o])
        if d != db or (k == "SCHEMA" and s != sc):
            continue
        h = held.get(o, set())
        full = "OWNERSHIP" in h or o in adm
        want = [p for p in INSIDE_NEEDS[mode] if p in valid_privs(kinds[o])] or ["OWNERSHIP"]
        miss = [] if full else [p for p in want if p not in h]
        gaps = [] if miss or o in adm else usage_gaps(name, o, user, kinds[o])
        out.append(dict(object=o, type=kinds[o], ok=not miss and not gaps, has=sorted(h) + (["admin role"] if o in adm else []),
                        missing=miss, blocked=gap_word(gaps)))
    out.sort(key=lambda x: (x["ok"], x["object"]))
    return dict(rows=out, create=sorted(p for p in held.get(scope, ()) if p.startswith("CREATE")) if k == "SCHEMA" else [])


def gap_text(gaps):
    """"no USAGE on schema D.S" (TF_CAN's BLOCKED says the same), None when nothing is missing."""
    return ", ".join(f"no USAGE on {t.lower()} {c}" for t, c in gaps) or None


def gap_word(gaps):
    """Short form for a list: "no schema USAGE", "no database and schema USAGE"; None when nothing is missing."""
    return f"no {' and '.join(t.lower() for t, _ in gaps)} USAGE" if gaps else None


def unblock(gaps, role):
    """(iac, sql) of the smallest fix: USAGE on each missing container granted to role, the role holding the object
    privilege (everyone reaching it needs the same). Text only, never run."""
    who = f"{'database role' if role_kind(role) == 'database' else 'role'} {role}"
    return ("; ".join(f"Add in the infrastructure-as-code repo: USAGE on {t.lower()} {c} granted to {who}" for t, c in gaps),
            " ".join(f"GRANT USAGE ON {t} {sql_obj(c)} TO {role_sql(role)};" for t, c in gaps))


def can(user, priv, obj, default_only=False, is_user=True):
    """Can they? page, for a user or a role (is_user=False: its own grants and the roles it inherits). Returns dict:
    paths: [dict(path user->...->holder->object, depth, holder, how)], shortest first, at most MAX_PATHS; count: every
    path, counted; shortest: depth or None; choke: roles on every path (counted), in shortest-path order; owner: paths
    to OWNERSHIP (at most MAX_PATHS, owner_count all) when priv is another privilege (OWNERSHIP implies it: "Yes, via
    ownership"); options: removal(); ask: ask_for() when there is no path; use_role, warehouse: what to run with (a
    role: itself; a database role: None, USE ROLE can't take one); status: user status (None for a role);
    closest: when no path, the shortest chain grantee->...->holder->object holding priv on obj (from a user if any,
    else from a role), else None; blocked: usage_gaps() (a grant without USAGE on the database or schema: the statement
    is refused), unblock: (iac, sql) granting them to the holder of the shortest path, else None; warehouses: every
    warehouse the subject can use (a query needs one; none = it can't run queries). Depth as everywhere: a role start
    is depth 1 itself."""
    dr = (profile.get(user) or {}).get("DEFAULT_ROLE")
    f = fast(user, is_user, default_only)
    t = tally(f, holding(obj, lambda pv: pv == priv))
    ps = paths_to(t, obj)
    # in session without secondary roles: what the default role reaches, and PUBLIC's (every session has PUBLIC)
    primary = set(bfs([dr])) | set(bfs(["PUBLIC"])) if is_user and dr else None
    rows = []
    for p in ps:
        how = f"direct grant on {p[-2]}"
        if len(p) > (3 if is_user else 2) and role_kind(p[-3]) in ("technical", "database"):
            how = f"inherited through {role_kind(p[-3])} role {p[-3]}"
        if primary is not None and p[-2] not in primary:
            how += ", via secondary role"
        rows.append(dict(path=p, depth=len(p) - (2 if is_user else 1), holder=p[-2], how=how))
    ot = None if priv == "OWNERSHIP" else tally(f, holding(obj, lambda pv: pv == "OWNERSHIP"))
    owner = paths_to(ot, obj) if ot else []
    choke = [r for r in ps[0][1:-1] if via_role(t, r, is_user) == t["total"]] if ps else []
    whs = sorted({o for h in f[2] for pv, k, o in granted.get(h, []) if k == "WAREHOUSE" and pv in ("USAGE", "OWNERSHIP")})
    wh = (profile.get(user) or {}).get("DEFAULT_WAREHOUSE") if is_user else None
    best = ps or owner
    gaps = usage_gaps(user, obj, is_user)
    return dict(blocked=gaps, unblock=unblock(gaps, best[0][-2]) if gaps and best else None, warehouses=whs,
                paths=rows, count=t["total"], shortest=rows[0]["depth"] if rows else None, choke=choke,
                closest=None if ps else closest_up(priv, obj), owner=owner, owner_count=ot["total"] if ot else 0,
                options=removal(user, priv, obj, is_user), ask=[] if best else ask_for(priv, obj),
                use_role=(best[0][1] if is_user else None if role_kind(user) == "database" else user) if best else None,
                warehouse=wh if wh in whs else (whs[0] if whs else None), status=status(user) if is_user else None)


def lanes(paths):
    """Can they? path lanes from can() paths (with privilege): one per distinct route user->...->holder->object with
    the privileges it carries, shortest first; and the roles on every lane (a place to cut; never PUBLIC)."""
    by = {}
    for q in paths:
        by.setdefault(tuple(q["path"]), []).append(q["privilege"])
    ls = sorted((dict(path=list(p), privileges=list(dict.fromkeys(v))) for p, v in by.items()),
                key=lambda x: (len(x["path"]), x["path"]))
    cut = [r for r in ls[0]["path"][1:-1] if r != "PUBLIC" and all(r in x["path"] for x in ls)] if ls else []
    return ls, cut


def cut_points(user, privs, obj, is_user=True):
    """Where to cut (Can they? Yes): one entry per grant link on every path from user (or a role, is_user=False) to
    any of privs on obj, fewest side effects first (paths counted, not listed). Entry: edges, iac, sql, people (users
    who lose one of privs on obj, net of their other paths), lost (the subject's other privileges whose every path uses
    the link). OWNERSHIP held: transfer text, not a revoke."""
    t = tally(fast(user, is_user), holding(obj, lambda pv: pv in privs))
    if not t["total"]:
        return []
    first, every, out = first_path(t, obj), None, []
    for i, (x, y) in enumerate(zip(first, first[1:])):
        if y == "PUBLIC" or x == "PUBLIC" or \
                via_link(t, x, None if y == obj else y, is_user, i == 0 and is_user) != t["total"]:
            continue  # every user holds PUBLIC
        es = [holder_edge(x, pv, obj) for pv in privs if any(q == pv and o == obj for q, _, o in granted.get(x, []))] \
            if y == obj else [role_edge(x, y, i == 0 and is_user)]
        iac, sql = fix_text(es)
        us = losers(es, privs, obj)
        if y != obj and every is None:
            every = grant_keys(t["cnt"], obj)
        lost = 0 if y == obj else len(every - grant_keys(reach_without(user, is_user, {(x, y)}), obj))
        out.append(dict(edges=es, iac=iac, sql=sql, people=sorted(us), lost=lost, order=i))
    return sorted(out, key=lambda r: (len(r["people"]), r["lost"], -r["order"]))


def reverse(obj, priv):
    """Reverse BFS from obj over the roles holding priv on it, up the role graph: {role: shortest path
    role->...->holder}."""
    best = {r: [r] for r, pv, k in on.get(obj, []) if pv == priv}
    todo = list(best)
    while todo:
        nxt = []
        for r in todo:
            for g in held_by.get(r, []):
                if g not in best:
                    best[g] = [g] + best[r]
                    nxt.append(g)
        todo = nxt
    return best


def brings(role, obj):
    """What else a role brings besides obj: extra (privilege rows), also [dict(level, count, where)] (other data objects
    per schema at their highest step, most first). From the roles it reaches (bfs), no path listing; the role's
    objects are summed once and obj taken out."""
    def make():
        x = role_objects(role)
        g = dict(x["where"])
        if obj in x["data"]:
            k = x["data"][obj]
            g[k] -= 1
        also = sorted((dict(level=lv, count=n, where=w) for (lv, w), n in g.items() if n),
                      key=lambda e: (-e["count"], -LEVELS.index(e["level"]), e["where"]))
        return dict(extra=x["rows"] - x["on"].get(obj, 0), also=also[:4])
    return cached(("brings", role, obj), make)


def role_rows(role):
    """What role reaches, once per data set: keys {(privilege, type, object): holders}, rows (their count), on
    {object: rows}. Enough to rank the ways in (extra_of); role_objects() adds the levels for the ones shown."""
    def make():
        keys, on_ = {}, {}
        for h in bfs([role]):
            for pv, k, o in granted.get(h, []):
                if (pv, k, o) not in keys:
                    keys[(pv, k, o)] = set()
                    on_[o] = on_.get(o, 0) + 1
                keys[(pv, k, o)].add(h)
        return dict(keys=keys, rows=len(keys), on=on_)
    return cached(("role_rows", role), make)


def extra_of(role, obj):
    """Privilege rows role brings besides those on obj: brings()["extra"] without the levels."""
    x = role_rows(role)
    return x["rows"] - x["on"].get(obj, 0)


def role_objects(role):
    """What role reaches, for brings(), once per data set: rows (privilege rows), on {object: rows}, data {data object:
    (level, where)}, where {(level, where): data objects}, as access_objects() of grants(role) gives them."""
    def make():
        data, where = {}, {}
        for x in object_levels(role_rows(role)["keys"], role):
            if x["category"] == "data" and x["level"]:
                w = (x["level"], f"{x['database']}.{x['schema']}" if x["schema"] else x["database"] or x["object"])
                data[x["object"]] = w
                where[w] = where.get(w, 0) + 1
        return dict(rows=role_rows(role)["rows"], on=role_rows(role)["on"], data=data, where=where)
    return cached(("role_objects", role), make)


def suggestable(r):
    return r not in ADMIN and r != "PUBLIC" and not any(fnmatch.fnmatch(r, b) for b in BUILD) and not reaches_admin(r)


BROAD = int(os.environ.get("BROAD_PEOPLE", "1"))  # a nearest way that also gives the access to more people: a warning


def nearest(user, priv, obj, limit=5, is_user=True):
    """Can they? No: the nearest ways in. For each role R reaching priv on obj (reverse()) that the user does not reach
    (no admin, build or admin-reaching role, not PUBLIC): grant R to the user (1 grant; a database role can't be
    granted to a user: a new account role between, 2 grants) or to a role the user is granted directly (1 grant, but
    everyone holding that role gets it too). Ranked by grants needed, then people who would also get it, then what else
    R brings. Option: path (user[, via], R, ..., holder, obj), missing (index i: the link path[i] -> path[i+1] is
    missing), role, to, to_user, cost, people (others who would get it), holders (users holding R today), extra, also,
    rule1 (a technical role on a user or group role), broad (warning or None).
    is_user=False, a role S as subject: grant R to S (1 grant; everyone holding S gets it too: people), never a role
    that already holds S (a loop) and, for a database role S, only a database role of the same database (an account
    role can't go to one, nor a database role of another database). brings() runs only for the options that can still
    make the first limit."""
    have = set(best_paths(user, is_user))
    loop = set() if is_user else ups(user)[0]
    rev = {r: p for r, p in reverse(obj, priv).items() if r not in have and r not in loop and suggestable(r)
           and (is_user or role_kind(user) != "database" or role_db(r) == role_db(user))}
    if not rev:
        return []
    already = set().union(*(ups(r)[1] for r, pv, k in on.get(obj, []) if pv == priv), {user} if is_user else set())
    direct = [h for h in roles_of.get(user, []) if h != "PUBLIC" and role_kind(h) != "database"] if is_user else []
    out = []
    for r, p in rev.items():
        k = role_kind(r)
        base = dict(role=r, holders=len(ups(r)[1]), extra=0, also=[])
        if not is_user:
            n = len(ups(user)[1] - already)
            out.append(base | dict(path=[user] + p + [obj], missing=0, to=user, to_user=False, cost=1, people=n,
                                   rule1=k == "technical" and role_kind(user) == "group",
                                   broad=f"gives it to all {n} people holding {user}" if n > BROAD else None))
        elif k == "database":
            out.append(base | dict(path=[user, "<NEW_ROLE>"] + p + [obj], missing=0, to=user, to_user=True, cost=2,
                                   people=0, rule1=False, broad=None))
        else:
            out.append(base | dict(path=[user] + p + [obj], missing=0, to=user, to_user=True, cost=1, people=0,
                                   rule1=k == "technical", broad=None))
        for h in direct:
            n = len(ups(h)[1] - already)
            out.append(base | dict(path=[user, h] + p + [obj], missing=1, to=h, to_user=False, cost=1, people=n,
                                   rule1=k == "technical" and role_kind(h) == "group",
                                   broad=f"gives it to all {n} other people holding {h}" if n >= BROAD else None))
    head = lambda o: (o["cost"], o["people"], o["rule1"])
    out.sort(key=head)
    cut = head(out[min(limit, len(out)) - 1]) if limit else None
    out = [o for o in out if cut is None or head(o) <= cut]  # the rest can't make the first limit
    for o in out:
        o["extra"] = extra_of(o["role"], obj)
    out.sort(key=lambda o: (o["cost"], o["people"], o["rule1"], o["extra"], len(o["path"]), o["role"], o["to"]))
    out = out[:limit]
    for o in out:  # the levels only for the ones shown: a big role reaches 100k objects
        o["also"] = brings(o["role"], obj)["also"]
    return out


def narrowest(name, user, priv, obj):
    """Can they? No: the narrowest way in: priv on obj granted to the smallest role name already reaches that has USAGE
    on obj's schema (else its database), so nothing else comes with it; its holders get it too. None when no role
    fits (no container, or none name reaches). Text only, never run."""
    cs = containers(obj, kinds[obj])
    if not cs:
        return None
    rs = [r for r in usage_reach(*cs[-1])[0] & set(best_paths(name, user)) if suggestable(r)]
    if not rs:
        return None
    r = min(rs, key=lambda x: (role_rows(x)["rows"], x))
    return dict(role=r, holders=len(ups(r)[1]), privilege=priv,
                change=with_sql(dict(op="grant", privilege=priv, objectType=kinds[obj], object=obj, to=r, toUser=False)))


def basic_priv(kind):
    """The privilege Can they? asks about when none is picked: read for data, else use."""
    return next((p for p in ("SELECT", "USAGE", "READ", "OPERATE", "MONITOR") if p in valid_privs(kind)), "OWNERSHIP")


def need_privs(kind, need):
    """Privileges a request needs: read (one read privilege), change (INSERT and UPDATE on a table, else the type's
    change privileges), own (OWNERSHIP)."""
    vs = valid_privs(kind)
    if need == "own":
        return ["OWNERSHIP"]
    if need == "change":
        return [p for p in ("INSERT", "UPDATE") if p in vs] or [p for p in vs if obj_level(p, kind) == "change"][:2] \
            or ["OWNERSHIP"]
    return [basic_priv(kind)]


OWNER_TAGS = os.environ.get("OWNER_TAGS", "OWNER,DATA_OWNER").upper().split(",")


def approver(obj):
    """The approver of an access request: the value of an owner tag on obj (inherited ones included), else None."""
    return next((v for c, t, v, _ in tags_of(obj) if not c and t.split(".")[-1].upper() in OWNER_TAGS), None)


def suggest(privs, obj, user=None, limit=5, is_user=True):
    """Request access: existing functional roles that reach every one of privs on obj (no build role, nothing reaching
    an admin role), smallest first (fewest other privileges), the ones the user already reaches left out. Entry: role,
    path (role->...->holder->obj), holders (users holding it), extra, also, unmasked (sensitive columns of obj the role
    sees in clear), here (what else it gives on obj itself, counted in the order and not in extra). is_user=False: for the role user (GRANT ROLE r TO ROLE user), never a role that holds it (a
    loop), none for a database role (an account role can't be granted to one)."""
    if user and not is_user and role_kind(user) == "database":
        return []
    have = set(best_paths(user, is_user)) if user else set()
    loop = ups(user)[0] if user and not is_user else set()
    revs = [reverse(obj, pv) for pv in privs]
    rs = [r for r in revs[0] if all(r in x for x in revs) and r not in have and r not in loop
          and role_kind(r) == "functional" and suggestable(r)]
    here = lambda r: sorted({pv for pv, _, o in role_rows(r)["keys"] if o == obj} - set(privs))
    out = sorted((dict(role=r, path=revs[0][r] + [obj], holders=len(ups(r)[1]), extra=extra_of(r, obj), here=here(r)) for r in rs),
                 key=lambda e: (e["extra"] + len(e["here"]), len(e["path"]), e["role"]))[:limit]
    for e in out:  # the levels and the data view only for the ones shown
        v = data_view(e["role"], obj, False) if is_data(kinds.get(obj, "")) else None
        e.update(also=brings(e["role"], obj)["also"],
                 unmasked=[c["column"] for c in (v["columns"] if v else []) if c["sensitive"] and c["state"] == "clear"])
    return out


# ---------- screen 4: access graph ----------

LV_CLS = {"names": "use", "use": "use", "read": "read", "change": "write", "own": "own", "admin": "admin"}
EVERY = "Through admin roles"  # what the admin roles reach through their real links (hierarchy hidden): one box


def top(levels):
    """Highest step of OBJ_LEVELS among levels (None when there is none)."""
    return max((x for x in levels if x), key=OBJ_LEVELS.index, default=None)


def step_of(pv, kind):
    """obj_level, and "admin" for an account privilege (Snowflake's defaults on PUBLIC excepted: "use")."""
    return ("use" if pv in DEFAULT_PUBLIC else "admin") if kind == "ACCOUNT" else obj_level(pv, kind)


def flow(own, links):
    """Highest step each node leads to over links [(a, b)]: its own (own) or that of any node below it. A step only
    rises, so a loop ends."""
    lv, par = dict(own), {}
    for x, y in links:
        par.setdefault(y, []).append(x)
    todo = list(lv)
    while todo:
        n = todo.pop()
        for p in par.get(n, []):
            if lv.get(p) is None or OBJ_LEVELS.index(lv[n]) > OBJ_LEVELS.index(lv[p]):
                lv[p] = lv[n]
                todo.append(p)
    return lv


def steps(srcs, links, first=1):
    """Shortest step of every node from srcs (at first) over links [(a, b)]: {node: step}."""
    kids = {}
    for x, y in links:
        kids.setdefault(x, []).append(y)
    lane, todo = {s: first for s in srcs}, list(srcs)
    while todo:
        nxt = []
        for n in todo:
            for c in kids.get(n, []):
                if c not in lane:
                    lane[c] = lane[n] + 1
                    nxt.append(c)
        todo = nxt
    return lane


def grants_out(rs):
    """Object lines of the roles rs: [(role, object, privilege, kind)]; names (USAGE on a database or schema) and
    roles held left out."""
    return [(r, o, pv, k) for r in rs for pv, k, o in granted.get(r, []) if category(pv, k) not in ("names", "hold")]


def access_graph(start, name, same=True, admin=True):
    """Screen 4, the access graph from an object (start "object"), a role or a user. Columns by shortest step; every
    line carries the step it ends up granting (cls read / write / own / use; admin = an admin role's real links, drawn
    as one line: the "every role -> SYSADMIN" hierarchy stays hidden); people with the same lines stacked in one box
    (same); people holding an admin role that reaches the object or role, and those roles (admin, from an object or a
    role); the admin roles a user or role reaches lead to one EVERY box (every_objects: how many objects their real
    links reach); PUBLIC's hidden built-ins as one fold box. Returns dict(start (node id), lanes [(label, [ids])],
    edges [(a, b, cls, privilege, people)], kinds {id: stack | every | fold}, stacks {id: [users]}, levels {id: step},
    people {id: {users through it}}, leads {id: frozenset of the objects it leads to}, risky {(a, b): why}, risky_nodes
    {id: why}; why: admin | public | writes). ValueError for an unknown name."""
    adm = {}
    if admin and start != "user":
        near = set(admin_via(name)) if start == "object" else {r for r in ADMIN if name in admin_below(r)}
        adm = {u: [r for r in rs if r in near] for u, rs in admin_users().items() if near & set(rs)}
    if start == "object":
        if name not in kinds:
            raise ValueError(f"{name} is not in this snapshot")
        hold = [(r, pv) for r, pv, k in on.get(name, [])]
        rs = set().union(*(ups(h)[0] for h, _ in hold)) if hold else set()
        links = [(p, r) for r in sorted(rs) for p in held_by.get(r, []) if p in rs]
        ues = [(u, r) for r in sorted(rs) for u in (users if r == "PUBLIC" else users_of.get(r, []))]
        oes = [(r, name, pv, kinds[name]) for r, pv in hold]
        lane = steps([r for r in rs if r == "PUBLIC" or users_of.get(r) or not any(p in rs for p in held_by.get(r, []))],
                     links)
        sid, at = name, name
    elif start == "role":
        if name not in roles:
            raise ValueError(f"{name} is not in this snapshot")
        up_, dn = ups(name)[0], bfs([name])
        rs = set(up_) | set(dn)
        above = [(p, r) for r in sorted(up_) for p in held_by.get(r, []) if p in up_]
        links = above + [(r, c) for r in sorted(dn) for c in holds.get(r, [])]
        ues = [(u, r) for r in sorted(up_) for u in (users if r == "PUBLIC" else users_of.get(r, []))]
        oes = grants_out(sorted(dn))
        far = steps([name], [(y, x) for x, y in above], 0)
        u0 = max(list(far.values()) + [1 if adm else 0])
        lane = {r: u0 + 1 - d for r, d in far.items()} | {r: u0 + len(p) for r, p in dn.items()}
        sid, at = name, name
    else:
        if name not in users:
            raise ValueError(f"{name} is not in this snapshot")
        best = best_paths(name, True)
        rs = set(best)
        links = [(r, c) for r in sorted(rs) for c in holds.get(r, [])]
        ues = [(name, p[1]) for p in starts(name, True)]
        oes = grants_out(sorted(rs))
        lane = {r: len(p) - 1 for r, p in best.items()}
        sid, at = uid(name, True), None
    objs = [name] if start == "object" else list(dict.fromkeys(o for _, o, _, _ in oes))
    rank = {k: i for i, k in enumerate(OBJ_LEVELS)}  # top() per grant was seconds on a user with 450k grants
    higher = lambda a, b: a if b is None or rank[a] > rank[b] else b
    own = {}
    for r, o, pv, k in oes:
        if k != "ACCOUNT":  # an account privilege is its own red line, not a step on the objects
            own[r] = higher(step_of(pv, k), own.get(r))
    for r in rs & ADMIN:
        own[r] = "admin"
    lv = flow(own, links)
    kinds_, adm_roles = {}, {}
    for u, ars in adm.items():
        for ar in ars:
            if ar != at:
                adm_roles.setdefault(ar, []).append(u)
    for ar in adm_roles:
        lane.setdefault(ar, lane[at] - 1 if start == "role" else 1)
    every = sorted(r for r in rs & ADMIN if admin_objects(r)) if start != "object" else []
    if every:
        objs.append(EVERY)
        kinds_[EVERY] = "every"
    fold = "PUBLIC" in rs and bool(hidden) and start != "object"
    if fold:
        objs.append(BUILTIN_NODE)
        kinds_[BUILTIN_NODE] = "fold"
    # who comes through each node: users drawn that reach it (sets: sorting 6k people per role took seconds)
    drawn = {u for u, _ in ues} | set(adm)
    people = {uid(u, True): {u} for u in drawn}
    for r in rs | set(adm_roles):
        people[r] = (set(ups(r)[1]) & drawn) | set(adm_roles.get(r, [])) if start != "user" else {name}
    by_obj, union = {}, {}  # holders per object; objects with the same holders share one union
    for r, x, _, _ in oes:
        by_obj.setdefault(x, set()).add(r)
    for o in objs:
        src = by_obj.get(o, set()) | set(every if o == EVERY else ["PUBLIC"] if o == BUILTIN_NODE else [])
        src |= set(adm_roles) if o == at else set()
        k = frozenset(src)
        if k not in union:
            union[k] = set().union(*(people.get(r, ()) for r in k))
        people[o] = union[k]
    cls = lambda n: LV_CLS[lv[n]] if lv.get(n) else "inherit"
    # user lines, people with the same lines stacked into one box
    outs = {}
    for u, r in ues:
        outs.setdefault(u, set()).add((r, cls(r)))
    for u, ars in adm.items():
        outs.setdefault(u, set()).update((ar, "admin") for ar in ars)
    by, stacks, edges, ucol = {}, {}, [], []
    for u, xs in sorted(outs.items()):
        by.setdefault(tuple(sorted(xs)), []).append(u)
    for key, us in by.items():
        if same and len(us) > 1:
            s = "people:" + "|".join(f"{r}/{c}" for r, c in key)
            stacks[s], kinds_[s], people[s] = us, "stack", set(us)
            edges += [(s, r, c, None, len(us)) for r, c in key]
            ucol.append(s)
        else:
            edges += [(uid(u, True), r, c, None, 1) for u in us for r, c in key]
            ucol += [uid(u, True) for u in us]
    edges += [(p, c, cls(c), None, len(people.get(p, []))) for p, c in links]
    best_on = {}
    for r, o, pv, k in oes:
        best_on[(r, o)] = higher(step_of(pv, k), best_on.get((r, o)))
    edges += [(r, o, LV_CLS[best_on[(r, o)]], pv, len(people.get(r, []))) for r, o, pv, k in oes]
    edges += [(ar, at, "admin", None, len(us)) for ar, us in adm_roles.items()]
    edges += [(ar, EVERY, "admin", None, len(people.get(ar, []))) for ar in every]
    if fold:
        edges.append(("PUBLIC", BUILTIN_NODE, "use", "USAGE", len(people.get("PUBLIC", []))))
    # columns: people, roles by step, then the objects
    last = max(list(lane.values()) + [0]) + 1
    col = {n: lane[n] for n in rs | set(adm_roles)} | {n: 0 for n in ucol} | {o: last for o in objs}
    if start == "role":
        word = lambda i: ("Held by" if i == 0 else "Role" if i == lane[name] else "Reaches" if i == last
                          else f"{lane[name] - i} up" if i < lane[name] else f"Step {i - lane[name]}")
    elif start == "user":
        word = lambda i: "Person" if i == 0 else "Roles held" if i == 1 else "Reaches" if i == last else f"Step {i}"
    else:
        word = lambda i: "People" if i == 0 else kinds[name].title() if i == last else f"Step {i}"
    lanes = [(word(i), sorted(n for n, c in col.items() if c == i)) for i in range(last + 1)]
    # what each node leads to, and the risky lines
    kids = {}
    for e in edges:
        kids.setdefault(e[0], set()).add(e[1])
    oset, leads, seen_ = set(objs), {}, set()  # objects below each node, from those of its children
    looped = set().union(*loops()) & col.keys()
    for n in col:
        if looped:  # inside a loop a node ends before the member pointing back: each node walks on its own
            got, todo = set(), [n]
            while todo:
                for c in kids.get(todo.pop(), ()):
                    if c not in got:
                        got.add(c)
                        todo.append(c)
            leads[n] = frozenset(got & oset)
            continue
        todo = [(n, False)]
        while todo:
            x, done = todo.pop()
            if done:
                ks = kids.get(x, ())
                leads[x] = frozenset().union({c for c in ks if c in oset}, *(leads.get(c, ()) for c in ks))
            elif x not in seen_:
                seen_.add(x)
                todo += [(x, True)] + [(c, False) for c in kids.get(x, ()) if c not in seen_]
    leads = {n: leads[n] for n in col}
    radm = lambda r: r in ADMIN or (r in roles and cached(("radm", r), lambda: reaches_admin(r)))
    pub = set(bfs(["PUBLIC"])) if "PUBLIC" in rs else set()
    risky, rnodes = {}, {}
    for x, y, c, *_ in edges:
        if c == "admin" or (y in rs and radm(y)):
            risky[(x, y)] = "admin"
        elif x in pub or y == "PUBLIC":
            risky[(x, y)] = "public"
    for r in rs | set(adm_roles):
        if radm(r):
            rnodes[r] = "admin"
        elif r in pub:
            rnodes[r] = "public"
    pairs = {(e[0], e[1]) for e in edges}
    for x in cached("rw", readonly_writes):
        if x["role"] in rs and x["object"] in oset:
            rnodes[x["role"]] = "writes"
            for ab in zip(x["path"], x["path"][1:]):
                if ab in pairs:
                    risky[ab] = "writes"
    return dict(start=sid, lanes=[x for x in lanes if x[1]], edges=edges, kinds=kinds_, stacks=stacks,
                levels={n: v for n, v in lv.items() if v}, people=people, leads=leads, risky=risky, risky_nodes=rnodes,
                every_objects=len(set().union(*map(admin_objects, every))) if every else 0)


# ---------- screen 7: what they see ----------

def seen(name, user=None):
    """Screen 7, what name sees when it queries: one card per table / view it can read with a tag or a policy
    (data_views), sensitive ones first. Card: object, type, sensitive, rows dict(state, reason, policy), columns
    [dict(column, sensitive, state, reason, policy, fix)] (fix: sensitive, in clear and no masking policy at all).
    counts: objects, sensitive (objects), columns (sensitive ones), clear, masked, unknown, unprotected (fix), rows
    (objects whose row policy does not show every row)."""
    cards = []
    for v in data_views(name, user):
        cols = [dict(column=c["column"], sensitive=c["sensitive"], state=c["state"], reason=c["reason"], policy=c["policy"],
                     fix=c["sensitive"] and c["state"] == "clear" and not c["policy"]) for c in v["columns"]]
        cards.append(dict(object=v["object"], type=kinds.get(v["object"], ""),
                          sensitive=v["object"] in sens or any(c["sensitive"] for c in cols),
                          rows=dict(state=v["rows"]["state"], reason=v["rows"]["reason"], policy=v["rows"]["policy"]),
                          columns=sorted(cols, key=lambda c: (not c["sensitive"], c["column"]))))
    cards.sort(key=lambda x: (not x["sensitive"], -sum(c["fix"] for c in x["columns"]), x["object"]))
    sc = [c for x in cards if x["sensitive"] for c in x["columns"] if c["sensitive"]]
    n = lambda s: sum(c["state"] == s for c in sc)
    return dict(cards=cards, counts=dict(objects=len(cards), sensitive=sum(x["sensitive"] for x in cards), columns=len(sc),
                                         clear=n("clear"), masked=n("masked"), unknown=n("unknown"),
                                         unprotected=sum(c["fix"] for c in sc),
                                         rows=sum(x["rows"]["state"] != "all" for x in cards)))


# ---------- screen 9: compare two people or roles ----------

DIFF = ("only_a", "only_b", "different", "same")
ROWS_TEXT = {"all": "all rows", "filtered": "filtered rows", "none": "no rows", "unknown": "rows unknown"}


def sees_text(name, obj, user=False):
    """What name sees of a table or view in one line: "EMAIL masked · PHONE clear · no rows (RAP_REGION)"; "whole
    object, clear" for a sensitive object without policies, else ""."""
    v = data_view(name, obj, user)
    m = [f'{c["column"]} {c["state"]}' for c in v["columns"] if c["sensitive"] or c["policy"]]
    p = v["rows"]["policy"]
    m += [f'{ROWS_TEXT[v["rows"]["state"]]} ({p.split(".")[-1]})'] if p else []
    return " · ".join(m) or ("whole object, clear" if obj in sens else "")


def compare(x, xu, y, yu, scope="sensitive", db=None):
    """Screen 9, A (x, a user when xu) against B (y, yu): one row per object either reaches in scope (sensitive
    objects; "all" data and runnable objects; "db" those in database db), differences first. Row: object, type,
    database, schema, name, diff (only_a | only_b | different | same), a / b dict(level, privileges, sees) or None,
    extra_a / extra_b (privileges only that side has). counts per diff. match: the changes that give B what only A
    has (B a user: the role A starts the path with, or A itself; B a role: the grant holder role, or the privilege
    when A holds it itself); extras: the changes that take A's extras away (the first link of A's path, or A's own
    grant); trim: every first link of B's paths to an extra (or B's own grant); equal_match: match's changes for all
    that A has and B no longer reaches after trim, so equal_match + trim make B equal to A. A side holding an admin role reaches
    what that role's real links reach (admin_objects: level admin, no extras against it).
    A change: op, role | privilege + objectType + object, to, toUser. Text only: nothing runs."""
    def side(n, u):
        rows = grants(n, u)
        objs = {o["object"]: o for o in access_objects(rows, u) if o["category"] in ("data", "runnable")}
        best = {}
        for r in rows:
            k = (r["privilege"], r["object"])
            if k not in best or len(r["path"]) < len(best[k]):
                best[k] = r["path"]
        return objs, best
    (ax, ap), (bx, bp) = side(x, xu), side(y, yu)
    boss = {n: set().union(*map(admin_objects, held_admin(n, u))) for n, u in ((x, xu), (y, yu))}
    god = lambda n, u: dict(level="admin", privileges=[], sees=f"through admin role {', '.join(held_admin(n, u))}")
    keep = {"sensitive": lambda o: o in sens, "db": lambda o: split_name(o, kinds.get(o))[0] == db}.get(scope, lambda o: True)
    out, pa_of = [], {}  # pa_of: A's privileges per object
    for o in sorted(set(ax) | set(bx)):
        if not keep(o):
            continue
        ea, eb = ax.get(o), bx.get(o)
        data = is_data(kinds.get(o, ""))
        va = dict(level=ea["level"], privileges=ea["privileges"], sees=sees_text(x, o, xu) if data else "") if ea             else god(x, xu) if o in boss[x] else None
        vb = dict(level=eb["level"], privileges=eb["privileges"], sees=sees_text(y, o, yu) if data else "") if eb             else god(y, yu) if o in boss[y] else None
        pa, pb = set(ea["privileges"]) if ea else set(), set(eb["privileges"]) if eb else set()
        if pa:
            pa_of[o] = pa
        ea, eb = va, vb
        d = "only_a" if not eb else "only_b" if not ea else "same" if va == vb else "different"
        db_, sc, nm = split_name(o, kinds.get(o))
        out.append(dict(object=o, type=kinds.get(o, ""), database=db_, schema=sc, name=nm, diff=d, a=va, b=vb,
                        extra_a=[] if o in boss[y] else sorted(pa - pb), extra_b=[] if o in boss[x] else sorted(pb - pa)))
    out.sort(key=lambda r: (DIFF.index(r["diff"]), r["object"]))
    def cut(n, u, p, pv, r):  # the first link of the path, or the role's own grant
        return dict(op="revoke", privilege=pv, objectType=r["type"], object=r["object"], to=n, toUser=False) \
            if len(p) == 2 and not u else dict(op="revoke", role=p[1], to=n, toUser=u)

    def give(pv, r):  # B a user: the role A starts the path with, or A; B a role: the holder, or the privilege
        p = ap[(pv, r["object"])]  # (when A holds it itself or through PUBLIC, which no role can be granted)
        if yu:
            return dict(op="grant", role=p[1] if xu else x, to=y, toUser=True)
        if p[-2] in (x, "PUBLIC"):
            return dict(op="grant", privilege=pv, objectType=r["type"], object=r["object"], to=y, toUser=False)
        return dict(op="grant", role=p[-2], to=y, toUser=False)
    hold = lambda pv, o: {h for h, p2, _ in on.get(o, []) if p2 == pv}
    # trim cuts every first hop that reaches a holder of a B extra (every path, not only the shortest), counted by
    # reach; a cut hop can also carry what both have, so equal gives back what B no longer reaches after the trim
    firsts = {f: set(below(f)) for f in dict.fromkeys((roles_of if yu else holds).get(y, [])) if f != "PUBLIC"}
    match, extras, trim, equal = [], [], [], []
    for r in out:
        for pv in r["extra_b"]:
            hs = hold(pv, r["object"])
            cs = [dict(op="revoke", privilege=pv, objectType=r["type"], object=r["object"], to=y, toUser=False)] \
                if not yu and y in hs else []
            for c in cs + [dict(op="revoke", role=f, to=y, toUser=yu) for f, d in firsts.items() if d & hs]:
                if c not in trim:
                    trim.append(c)
        for pv in r["extra_a"]:
            c = give(pv, r)
            if c not in match and c.get("role") != "PUBLIC":  # every user holds PUBLIC
                match.append(c)
            c = cut(x, xu, ap[(pv, r["object"])], pv, r)
            if c not in extras and c.get("role") != "PUBLIC":
                extras.append(c)
    gone = {c["role"] for c in trim if "role" in c}
    cutp = {(c["privilege"], c["object"]) for c in trim if "privilege" in c}
    left = set().union(*(d for f, d in firsts.items() if f not in gone)) | (set(below("PUBLIC")) if yu else {y})
    boss_left = set().union(*map(admin_objects, (r for r in held_admin(y, yu) if r in left)))  # admin roles not cut
    for r in out:
        o = r["object"]
        for pv in pa_of.get(o, ()) if o not in boss_left else ():
            if not any(h in left and not (h == y and (pv, o) in cutp) for h in hold(pv, o)):
                c = give(pv, r)
                if c not in equal and c.get("role") != "PUBLIC":
                    equal.append(c)
    return dict(rows=out, counts={d: sum(r["diff"] == d for r in out) for d in DIFF},
                match=[with_sql(c) for c in match], extras=[with_sql(c) for c in extras],
                equal_match=[with_sql(c) for c in equal],
                trim=[with_sql(c) for c in trim])


def review(db=None):
    """Access review export for one database (None: every database): one row per (user, object) with any privilege,
    then one row per admin user. Row: database, schema, object, type, user, user_type, status, last_login, privileges, classes, sensitive
    (tags), granted (depth-1 roles), path (shortest), reviewer, decision (blank, for sign-off)."""
    rv = review_parts(db)
    return [dict(database=d, schema=sc, object=nm, type=k, user=x, **e, sensitive=tags, granted=g, path=f"{p} > {o}",
                 reviewer="", decision="") for o, d, sc, nm, k, tags, sig in rv["objects"] for x, e, g, p in rv["rows"][sig]]         + rv["admins"]


def review_parts(db=None):
    """review() without a row per (user, object), once per data set and db: objects [(object, database, schema,
    name, type, tags, sig)] that have a row, in objects order; rows {sig: [(user, fields, granted, path to the
    holder)]} sorted by user (objects with the same grant holders and type share them); admins (the admin rows)."""
    def make():
        objs, adm, who, seen, base, cls = [], admin_users(), {}, {}, {}, {}
        for o in objects:
            d, sc, nm = split_name(o)
            if not d or db not in (None, d):
                continue
            k = kinds.get(o)
            sig = (tuple(on.get(o, [])), k)  # objects with the same grant holders (a schema's tables) share their rows
            if sig not in seen:
                h = tuple((r, pv) for r, pv, _ in sig[0])  # who_users() reads holder and privilege: tables and views share it
                if h not in base:
                    per = {}
                    for (x, pv), e in who_users(o).items():
                        per.setdefault(x, []).append((pv, e))
                    base[h] = [(x, tuple(sorted(pv for pv, _ in v)), ", ".join(sorted(set().union(*(e["firsts"] for _, e in v)))),
                                " > ".join([x] + min((e["path"] for _, e in v), key=len)[1:])) for x, v in sorted(per.items())]
                seen[sig] = rows = []
                for x, pvs, g, path in base[h]:
                    if x not in who:  # per user once, not per object
                        pr = profile.get(x) or {}
                        who[x] = dict(user_type=pr.get("TYPE") or "PERSON", status=status(x), last_login=pr.get("LAST_SUCCESS_LOGIN"))
                    if (pvs, k) not in cls:
                        cls[(pvs, k)] = dict(privileges=", ".join(pvs), classes=", ".join(sorted({priv_class(pv, k) for pv in pvs})))
                    rows.append((x, who[x] | cls[(pvs, k)], g, path))
            if seen[sig]:
                objs.append((o, d, sc, nm, k, ", ".join(sorted({tag_label(t, val) for _, t, val, _ in sens.get(o, [])})), sig))
        admins, ns = [], {}
        for u, rs in sorted(adm.items()):
            k = tuple(sorted(rs))  # admins share a few role sets: count each once, not per user over every object
            if k not in ns:
                dbs = cached("db_of", lambda: {o: split_name(o)[0] for o in objects})
                ns[k] = sum(bool(dbs.get(o)) and db in (None, dbs.get(o)) for o in set().union(*map(admin_objects, rs)))
            n = ns[k]
            admins.append(dict(database=db or "(every database)", schema="", type="", user=u,
                               object=f"({n} objects, through the real links of an admin role)" if n else
                               f"(no object: {'; '.join(r + ' ' + ADMIN_POWER[r] for r in rs)})",
                               user_type=(profile.get(u) or {}).get("TYPE") or "PERSON", status=status(u),
                               last_login=(profile.get(u) or {}).get("LAST_SUCCESS_LOGIN"), privileges="ALL" if n else "",
                               classes="own" if n else "admin", sensitive="", granted=", ".join(rs), path="", reviewer="",
                               decision=""))
        return dict(objects=objs, rows=seen, admins=admins)
    return cached(("review", db), make)


FUZZY_MAX = 20000


def search(q, names):
    """Search ranking: every word of q anywhere in the name, in any order ("core order" finds DWH.CORE.TBL_ORDER);
    names holding q as typed first (prefix, then earlier position), then shorter; fuzzy matches only when nothing
    holds every word."""
    q = q.strip().upper()
    if not q:
        return list(names)
    words = q.split()
    hits = [n for n in names if all(w in n.upper() for w in words)]
    if hits:
        def rank(n):
            u = n.upper()
            at = u.find(q)
            return (at < 0, at != 0, at if at >= 0 else u.find(words[0]), len(n), n)
        return sorted(hits, key=rank)
    names = list(names)  # fuzzy costs seconds per key over 200k names: only on smaller accounts
    return difflib.get_close_matches(q, names, n=10, cutoff=0.6) if len(names) <= FUZZY_MAX else []


# ---------- what if: grants removed in memory, before / after diff (read-only: prints the IaC / REVOKE text) ----------

WHAT_IF_OPS = ("revoke_role_from_user", "revoke_role_from_role", "revoke_priv", "drop_role", "empty_public")
REBOUND = ("roles", "users", "objects", "run")  # build() binds these anew; it refills the other lookups in place
STATE = REBOUND + ("role_grants", "user_grants", "privs", "holds", "held_by", "users_of", "roles_of", "profile", "used",
                   "granted", "on", "kinds", "tags", "policies", "sens", "streams", "app_runs", "deps", "dep_of", "cols_of", "moved_from", "moved_to", "lin_in", "lin_out", "capped", "db_roles", "memo",
                   "hidden", "source", "obj_use", "acts", "thru", "file_cmds", "file_rows", "file_link", "copy_via", "admin_links")


def changes_of(changes, gone=None):
    """what_if() changes checked against the loaded grants: (cut, [dict(change, label, iac, sql)]). cut: dict(user
    {(user, role)}, link {(role, grantee role)}, priv {(role, privilege, object)}, drop {role}, public). ValueError
    for an unknown op, and for a grant that is not there unless gone (a list) takes it: dict(change, why), left out."""
    cut, out = dict(user=set(), link=set(), priv=set(), drop=set(), public=False), []
    held = {}  # role -> {(privilege, object): types}: one pass over a role's grants, not one per change (a trim has 1000s)

    def missing(c, why):
        if gone is None:
            raise ValueError(why)
        gone.append(dict(change=c, why=why))

    for c in changes:
        op, r = c.get("op"), c.get("role")
        if op in ("revoke_role_from_user", "revoke_role_from_role"):
            user = op == "revoke_role_from_user"
            g = c.get("user" if user else "grantee")
            direct = r in (roles_of if user else holds).get(g, [])
            # held further down: cut r where it is granted, at every role on g's paths that holds it directly
            via = sorted(h for h in dict.fromkeys(held_by.get(r, [])) if h != g and (g in ups(h)[1] if user else g in ups(h)[0]))
            if not direct and not via:
                missing(c, f"{'User' if user else 'Role'} {g} does not reach role {r}")
                continue
            if direct:
                cut["user" if user else "link"].add((g, r) if user else (r, g))
            cut["link"].update((r, h) for h in via)
            edges = ([role_edge(g, r, user)] if direct else []) + [role_edge(h, r) for h in via]
            label = f"Revoke role {r} from {'user' if user else 'role'} {g}" + (
                f" (held through {', '.join(via)}: revoked there too, so their other holders lose it as well)" if via and direct else
                f" (held through {', '.join(via)}: revoked there, so their other holders lose it as well)" if via else "")
            iac, sql = fix_text(edges)
        elif op == "revoke_priv":
            pv, o = c.get("privilege"), c.get("object")
            if r not in held:
                held[r] = {}
                for p, k, x in granted.get(r, []):
                    held[r].setdefault((p, x), set()).add(k)
            ks = sorted(held[r].get((pv, o), ()))
            if not ks:
                missing(c, f"Role {r} holds no {pv} on {o}")
                continue
            cut["priv"].add((r, pv, o))
            label, (iac, sql) = f"Revoke {pv} on {o} from role {r}", fix_text([priv_edge(r, pv, k, o) for k in ks])
        elif op == "drop_role":
            if r not in roles or r == "PUBLIC" or r in ADMIN:  # PUBLIC and the system roles can't be dropped
                missing(c, f"Role {r} can't be dropped" if r in roles else f"No role {r}")
                continue
            cut["drop"].add(r)
            label, iac, sql = (f"Drop role {r}", f"Remove in the infrastructure-as-code repo: role {r}, with every "
                                                 "grant to and from it", f"DROP {role_sql(r)};")
        elif op == "empty_public":  # PUBLIC itself can't be revoked: every user holds it
            cut["public"] = True
            edges = [priv_edge("PUBLIC", pv, k, o) for pv, k, o in granted.get("PUBLIC", [])]
            edges += [role_edge("PUBLIC", x) for x in dict.fromkeys(holds.get("PUBLIC", []))]
            label, (iac, sql) = "Remove every grant to PUBLIC", fix_text(edges) if edges else ("PUBLIC holds nothing", "")
        else:
            raise ValueError(f"Unknown op {op!r}; ops: {', '.join(WHAT_IF_OPS)}")
        out.append(dict(change=c, label=label, iac=iac, sql=sql))
    return cut, out


def without_cuts(d, cut):
    """d without the GRANT / USER_ROLE rows the cut removes."""
    def gone(g):
        r, o, link = g["GRANTEE_ROLE"], g["OBJECT_NAME"], g["GRANTED_ON"] in ROLE_ON
        return (r in cut["drop"] or (link and o in cut["drop"]) or (cut["public"] and r == "PUBLIC")
                or ((o, r) in cut["link"] if link and g["PRIVILEGE"] == "USAGE" else (r, g["PRIVILEGE"], o) in cut["priv"]))
    return d | dict(GRANT=[g for g in d["GRANT"] if not gone(g)],
                    USER_ROLE=[x for x in d["USER_ROLE"] if (x["USER_NAME"], x["ROLE_NAME"]) not in cut["user"]
                               and x["ROLE_NAME"] not in cut["drop"]])


def paths_from(sts):
    """Shortest path from the start paths to every role they reach (BFS, no hop cap): {role: path}."""
    best, todo = {}, sorted(sts, key=len)
    while todo:
        nxt = []
        for p in todo:
            if p[-1] not in best:
                best[p[-1]] = p
                nxt += [p + [r] for r in holds.get(p[-1], []) if r not in best]
        todo = nxt
    return best


def reached_roles():
    """Roles some user reaches (PUBLIC too when there are users), once per data set."""
    def make():
        todo = list({r for rs in roles_of.values() for r in rs} | ({"PUBLIC"} if users else set()))
        seen = set(todo)
        while todo:
            for r in holds.get(todo.pop(), []):
                if r not in seen:
                    seen.add(r)
                    todo.append(r)
        return seen
    return cached("reached", make)


def what_if(changes, cap=MAX_PATHS, gone=None):
    """The access lost when grants go, simulated on a copy: the loaded lookups are rebuilt without the changes and put
    back after; the rules recheck only the users and roles a change can touch. changes: [dict(op, ...)]:
    revoke_role_from_user (role, user), revoke_role_from_role (role, grantee), revoke_priv (role, privilege, object),
    drop_role (role), empty_public (every grant to PUBLIC). cap: objects / roles listed per user (None: all; counts
    are always exact). Returns dict(changes [dict(change, label, iac, sql)], summary, counts, users [dict(user, status,
    lost (privileges), objects (lost), lost_rows [dict(object, type, privileges, classes, path)], lost_where
    [dict(where, objects, privileges)]: every lost object per place, not capped, kept (privileges
    still reached through another path), kept_rows [... + via (the path left), through (its first role the old path
    did not use)], kept_roles [dict(role, path, via, through)]: roles right under a cut still reached)],
    objects [dict(object, type, sensitive, unreached, ownerless)], roles [dict(role, kind, orphan, unreached)],
    findings [dict(num, title, severity, grantee, kind, detail, path, status fixed | new, changed: the rule still
    fires on that grantee)], iac, sql, csv [rows: section, name, privilege, type, object, cls, status, path, detail])."""
    cut, steps = changes_of(changes, gone)
    pub = list(dict.fromkeys(holds.get("PUBLIC", []))) if cut["public"] else []
    # cut points: (users who reach it, role, the roles right under the cut)
    pts = [({u}, r, {r}) for u, r in cut["user"]] + [(ups(g)[1], r, {r}) for r, g in cut["link"]]
    pts += [(ups(r)[1], r, set(holds.get(r, []))) for r in cut["drop"]]
    below, touched, heads, pcut = {}, {}, {}, {}  # roles under each cut point; per user: what it may lose
    for us, r, hs in pts:
        below.setdefault(r, set(bfs([r])))
        for u in us:
            touched.setdefault(u, set()).update(below[r])
            heads.setdefault(u, set()).update(hs)
    for r, pv, o in cut["priv"]:
        for u in ups(r)[1]:
            pcut.setdefault(u, set()).add((r, pv, o))
    every_t = set()  # empty PUBLIC: every user may lose the roles under PUBLIC and its grants
    for r in pub:
        every_t |= below.setdefault(r, set(bfs([r])))
    every_p = {("PUBLIC", pv, o) for pv, _, o in granted.get("PUBLIC", [])} if cut["public"] else set()
    before = {}  # user -> (shortest paths, roles under a cut it reaches, grants cut that it reaches)
    for u in set(users) if every_t or every_p else set(touched) | set(pcut):
        reach = paths_from(starts(u, True))
        t = (touched.get(u, set()) | every_t) & reach.keys()
        p = [x for x in pcut.get(u, set()) | every_p if x[0] in reach]
        if t or p:
            before[u] = (reach, t, p, (heads.get(u, set()) | set(pub)) & t)
    under = set().union(*below.values())
    tops = {x for r, g in cut["link"] for x in ups(g)[0]} | {x for r in cut["drop"] for x in ups(r)[0]}
    tops |= {x for r, _, _ in cut["priv"] for x in ups(r)[0]} | {"PUBLIC"}
    # what the per-grantee rules recheck: who had a finding below or above a cut, and every role above one for the
    # rules a removed grant can start (GROW)
    fb = cached("findings", findings)
    only = {n: set(tops) if n in GROW else set() for n in SCOPED}
    for f in fb:
        if f["num"] in SCOPED and (f["grantee"] in before or f["grantee"] in tops):
            only[f["num"]].add(f["grantee"])
    fb = [f for f in fb if f["num"] not in SCOPED or f["grantee"] in only[f["num"]]]
    objs = {o for r in under for _, _, o in granted.get(r, [])} | {o for _, _, o in cut["priv"] | every_p}
    b_live = reached_roles()
    b_obj = {o: (any(r in b_live for r, _, _ in on.get(o, [])), any(pv == "OWNERSHIP" for _, pv, _ in on.get(o, [])))
             for o in objs}
    cands = {r for _, r in cut["user"]} | {r for r, _ in cut["link"]} | set(pub)  # may lose their last holder
    cands |= {x for r in cut["drop"] for x in holds.get(r, [])}
    b_role = {r: bool(users_of.get(r) or held_by.get(r)) for r in cands}
    saved, was = state(), dict(built)  # the build below stores the loaded set in built: put built back too
    old = saved["granted"]
    try:
        build(without_cuts(source["data"], cut), builtin=source["builtin"])
        groups, after = {}, {}

        def split(r):  # r's grants (before), grouped by the roles holding the same privilege on the object after
            if r not in groups:
                by = {}
                for pv, k, o in old.get(r, []):
                    by.setdefault(frozenset(h for h, p2, _ in on.get(o, []) if p2 == pv), []).append((pv, k, o))
                groups[r] = list(by.items())
            return groups[r]

        def best(hs, reach):
            return reach[min(hs, key=lambda x: (len(reach[x]), x))]

        for u, (b_reach, t, p, hs) in before.items():
            reach = paths_from(starts(u, True))
            lost, kept = {}, {}  # (privilege, object) -> (type, holder before[, path to a holder after])
            for r in t - reach.keys():
                for hs, items in split(r):
                    left = hs & reach.keys()
                    via = best(left, reach) if left else None
                    for pv, k, o in items:
                        if via:
                            kept.setdefault((pv, o), (k, r, via))
                        else:
                            lost.setdefault((pv, o), (k, r))
            for r, pv, o in p:
                k = next(k for p2, k, x in old[r] if p2 == pv and x == o)
                left = {h for h, p2, _ in on.get(o, []) if p2 == pv} & reach.keys()
                if left:
                    kept.setdefault((pv, o), (k, r, best(left, reach)))
                else:
                    lost.setdefault((pv, o), (k, r))
            after[u] = (lost, kept, {r: reach[r] for r in hs & reach.keys()})
        a_live = reached_roles()
        a_obj = {o: (any(r in a_live for r, _, _ in on.get(o, [])), any(pv == "OWNERSHIP" for _, pv, _ in on.get(o, [])))
                 for o in objs}
        orphan = {r for r, had in b_role.items() if had and r not in cut["drop"] and r != "PUBLIC"
                  and not (users_of.get(r) or held_by.get(r))}
        gone = (b_live & under) - a_live - cut["drop"]
        fa = [f for f in findings(only) if f["num"] not in SCOPED or f["grantee"] in only[f["num"]]]
    finally:
        restore(saved)
        built.clear()
        built.update(was)

    def rows(got, b_reach):  # one row per object, at most cap
        keep = set(sorted({o for _, o in got})[:cap])
        per = {}
        for (pv, o), x in got.items():
            if o in keep:
                per.setdefault(o, []).append((pv,) + x)
        out = []
        for o in sorted(per):
            xs = sorted(per[o], key=lambda x: x[0])
            row = dict(object=o, type=xs[0][1], privileges=[x[0] for x in xs], path=b_reach[xs[0][2]] + [o],
                       classes=sorted({priv_class(x[0], x[1]) for x in xs}, key=CLS_ORDER.index))
            out.append(row | dict(via=xs[0][3] + [o], through=through(row["path"], xs[0][3])) if len(xs[0]) > 3 else row)
        return out

    def places(got):  # every lost object per place (database.schema, the database, or the account), most objects first
        by = {}
        for (pv, o), x in got.items():
            db, sc, _ = split_name(o, x[0])
            y = by.setdefault(f"{db}.{sc}" if sc and x[0] != "SCHEMA" else db or "account", dict(objects=set(), privileges=set()))
            y["objects"].add(o)
            y["privileges"].add(pv)
        return [dict(where=k, objects=len(v["objects"]), privileges=sorted(v["privileges"]))
                for k, v in sorted(by.items(), key=lambda kv: (-len(kv[1]["objects"]), kv[0]))]

    def through(old, new):  # the first role of the path left that the old path did not use
        return next((r for r in new[1:] if r not in old), new[1] if len(new) > 1 else new[0])

    us = []
    for u, (lost, kept, moved) in after.items():  # moved: roles under a cut still reached, another way
        b_reach = before[u][0]
        if lost or kept or moved:
            us.append(dict(user=u, status=status(u), lost=len(lost), objects=len({o for _, o in lost}),
                           lost_rows=rows(lost, b_reach), lost_where=places(lost), kept=len(kept), kept_rows=rows(kept, b_reach),
                           kept_roles=[dict(role=r, path=b_reach[r], via=p, through=through(b_reach[r], p))
                                       for r, p in sorted(moved.items())][:cap]))
    us.sort(key=lambda x: (-x["objects"], -x["lost"], x["user"]))
    key, k3 = (lambda f: (f["num"], f["grantee"], f["user"], f["detail"])), (lambda f: (f["num"], f["grantee"], f["user"]))
    bk, ak = {key(f): f for f in fb}, {key(f): f for f in fa}
    b3, a3 = {k3(f) for f in fb}, {k3(f) for f in fa}
    fnd = [dict(num=f["num"], title=RULES[f["num"]][0], severity=sev_of(f), grantee=f["grantee"],
                kind="user" if f["user"] else role_kind(f["grantee"]), detail=f["detail"], path=f["path"], status=st,
                changed=k3(f) in other)
           for st, mine_, theirs, other in (("fixed", bk, ak, a3), ("new", ak, bk, b3))
           for k, f in sorted(mine_.items(), key=lambda x: (int(x[0][0]), x[0][1])) if k not in theirs]
    ob = [dict(object=o, type=kinds.get(o, ""), sensitive=o in sens, unreached=b[0] and not a_obj[o][0],
               ownerless=b[1] and not a_obj[o][1]) for o, b in sorted(b_obj.items())]
    ob = [x for x in ob if x["unreached"] or x["ownerless"]]
    rs = [dict(role=r, kind=role_kind(r), orphan=r in orphan, unreached=r in gone) for r in sorted(orphan | gone)]
    n = dict(users=sum(bool(x["lost"]) for x in us), objects=len({o for lost, _, _ in after.values() for _, o in lost}),
             kept=sum(bool(x["kept"] or x["kept_roles"]) for x in us), unreached=sum(x["unreached"] for x in ob),
             ownerless=sum(x["ownerless"] for x in ob), orphans=len(orphan), unreached_roles=len(gone),
             fixed=sum(f["status"] == "fixed" and not f["changed"] for f in fnd),
             new=sum(f["status"] == "new" and not f["changed"] for f in fnd),
             changed=len({(f["num"], f["grantee"]) for f in fnd if f["changed"]}))
    via = {}
    for x in us:
        for r in {y["through"] for y in x["kept_rows"] + x["kept_roles"]}:
            via[r] = via.get(r, 0) + 1
    top = max(via, key=lambda r: (via[r], r)) if via else ""
    parts = [f"{plural(n['users'], 'user')} lose{'s' * (n['users'] == 1)} access to {plural(n['objects'], 'object')}"
             if n["users"] else "Nobody loses access"]
    parts += [f"{n['kept']} keep{'s' * (n['kept'] == 1)} access through another path (most via {top})"] * bool(top)
    parts += [f"{plural(n['unreached'], 'object')} nobody reaches any more"] * bool(n["unreached"])
    parts += [f"{plural(n['ownerless'], 'object')} without an owner"] * bool(n["ownerless"])
    parts += [f"{plural(n['orphans'], 'role')} left without users or parent roles"] * bool(n["orphans"])
    parts += [f"{plural(n['fixed'], 'finding')} fixed, {n['new']} new"
              + (f", {n['changed']} changed" if n["changed"] else "")]
    csv = [dict(section="change", name=s["label"], privilege="", type="", object="", cls="", status="", path="",
                detail=s["sql"] or s["iac"]) for s in steps]
    for x in us:
        for st, ys in (("lost", x["lost_rows"]), ("kept", x["kept_rows"])):
            csv += [dict(section="user", name=x["user"], privilege=", ".join(y["privileges"]), type=y["type"],
                         object=y["object"], cls=", ".join(y["classes"]), status=st,
                         path=" > ".join(y.get("via") or y["path"]), detail="") for y in ys]
        csv += [dict(section="user", name=x["user"], privilege="", type="ROLE", object=y["role"], cls="",
                     status="kept role", path=" > ".join(y["via"]), detail="") for y in x["kept_roles"]]
    csv += [dict(section="object", name=x["object"], privilege="", type=x["type"], object=x["object"], cls="",
                 status=", ".join(k for k in ("unreached", "ownerless") if x[k]), path="",
                 detail="sensitive" if x["sensitive"] else "") for x in ob]
    csv += [dict(section="role", name=x["role"], privilege="", type="", object="", cls="",
                 status=", ".join(k for k in ("orphan", "unreached") if x[k]), path="", detail=x["kind"]) for x in rs]
    csv += [dict(section="finding", name=f["grantee"], privilege="", type="", object="", cls="", status=f["status"],
                 path=" > ".join(f["path"]), detail=f"Rule {f['num']} {f['title']}: {f['detail']}") for f in fnd]
    return dict(changes=steps, summary="; ".join(parts), counts=n, users=us, objects=ob, roles=rs, findings=fnd,
                iac="\n".join(s["iac"] for s in steps), sql="\n".join(s["sql"] for s in steps if s["sql"]), csv=csv)


# ---------- granted vs used (ACCESS_HISTORY) ----------

WRITE_PRIVS = {"INSERT", "UPDATE", "DELETE", "TRUNCATE"}
PERIODS = (30, 90, 180)  # Granted vs used: days to look back


def use_state():
    """(ok, reason): whether the loaded data has object usage (ACCESS_HISTORY) to set grants against."""
    if obj_use or (run.get("SOURCES") or {}).get("object_use") == "ACCOUNT_USAGE":
        return True, None
    if (source.get("data") or {}).get("OBJECT_USE") is None:
        return False, ("This data has no object usage: it was read before the app read ACCESS_HISTORY, or the snapshot "
                       "tables predate TBL_ACCESS_OBJECT_USE (run sql/1_setup.sql again, then rebuild the snapshot).")
    return False, (run.get("NOTES") or {}).get("object_use") or "ACCESS_HISTORY has no queries on these objects."


def col_state():
    """(ok, reason): whether the loaded data has column lineage (TBL_ACCESS_LINEAGE / live()'s lineage read)."""
    if (source.get("data") or {}).get("LINEAGE") is None:
        return False, ("The data held was read before column lineage existed, or the snapshot tables predate "
                       "TBL_ACCESS_LINEAGE.")
    if (run.get("SOURCES") or {}).get("lineage") in (None, "ACCOUNT_USAGE"):
        return True, None
    return False, (run.get("NOTES") or {}).get("lineage") or "The column lineage read did not run."


def act_state():
    """(ok, reason): whether the loaded data has table activity (the Activity tabs, rules 24-28)."""
    if acts or (run.get("SOURCES") or {}).get("activity") == "ACCOUNT_USAGE":
        return True, None
    if (source.get("data") or {}).get("ACTIVITY") is None:
        return False, ("This data has no table activity: it was read before the app read it, or the snapshot tables "
                       "predate TBL_ACCESS_ACTIVITY (run sql/1_setup.sql again, then rebuild the snapshot).")
    return False, (run.get("NOTES") or {}).get("activity") or "ACCESS_HISTORY has no queries in this window."


def client_label(c):
    return CLIENTS.get(c, c) if c else "–"


def activity(name, what, user=None, kinds=frozenset()):
    """Activity tab: name's table use over ACTIVITY_DAYS up to the snapshot. what: object | user | role | app (the
    queries a Streamlit app ran for its viewers) | scope (a database or schema: every object in it, and every query an
    app in it ran); user: only that user's use (the object page's "Access for"); kinds: only rows of those access
    kinds (act_kind), empty = all.
    dict(first, last (days), daily [queries per day, oldest first], by {user|role|client|type|object: [dict(key, read,
    write, ddl, last, daily)], most first}, rows [one per user, role, client, object, statement and action: queries, days,
    first_day, last, daily, hours (weekday queries per UTC hour, 24), weekend (queries on Saturday or Sunday),
    weekend_hours (those per UTC hour, 24), dh ([day index, UTC hour, queries]: lets the page move queries to the local
    day and hour of any business time), kind
    (person | service | system | app: a runtime user, is_runtime), interactive (from Snowsight, SnowSQL, ...), ops (DDL
    operations: CREATE, REPLACE, ALTER, REFRESH, DROP, ...), warehouses, run_by ("procedure X" / "task T"), rows_inserted,
    rows_updated, rows_deleted, seconds (QUERY_HISTORY), likely (of an app:
    app_owner_run)], likely [queries of those rows], housekeeping [an app: queries on itself and its version stage,
    left out, app_self], ddl [the DDL rows, newest first]). Counts are queries per action: a MERGE that reads and changes a table
    counts in both."""
    field = dict(object="OBJECT_NAME", user="USER_NAME", role="ROLE_NAME", app="APP", scope=None)[what]
    pre = name + "."
    if what == "scope":
        inside = lambda x: x["OBJECT_NAME"].startswith(pre) or (x.get("APP") or "").startswith(pre)
    else:
        inside = lambda x: x.get(field) == name
    own = app_owners(name) if what == "app" else {}
    end = day(ref_time())
    first = end - timedelta(days=ACTIVITY_DAYS - 1)
    daily, by, rows = [0] * ACTIVITY_DAYS, {k: {} for k in ("user", "role", "client", "type", "object")}, {}
    housekeeping = 0
    for x in acts:
        if user and x["USER_NAME"] != user:
            continue
        likely = not inside(x)
        if likely and not app_owner_run(x, own):
            continue
        if kinds and act_kind(x["ACTION"], x["QUERY_TYPE"]) not in kinds:
            continue
        if what == "app" and app_self(name, x["OBJECT_NAME"]):
            housekeeping += int(x["QUERIES"] or 0)
            continue
        d, q, last, act = day(x["DAY"]), int(x["QUERIES"] or 0), str(x["LAST_USED"] or "")[:16], x["ACTION"].lower()
        hrs = x.get("HOURS") or {}  # older snapshots have none
        if 0 <= (d - first).days < ACTIVITY_DAYS:
            daily[(d - first).days] += q
        keys = dict(user=x["USER_NAME"], role=x["ROLE_NAME"] or "–", client=client_label(x["CLIENT"]),
                    type=x["QUERY_TYPE"] or "–", object=x["OBJECT_NAME"])
        i = (d - first).days
        for k, v in keys.items():
            b = by[k].setdefault(v, dict(key=v, read=0, write=0, ddl=0, last="", daily=[0] * ACTIVITY_DAYS))
            b[act] += q
            b["last"] = max(b["last"], last)
            if 0 <= i < ACTIVITY_DAYS:
                b["daily"][i] += q
        r = rows.setdefault(tuple(keys.values()) + (x["ACTION"], likely),
                            dict(keys, action=x["ACTION"], likely=likely, queries=0, days=set(), last="", daily=[0] * ACTIVITY_DAYS,
                                 hours=[0] * 24, weekend=0, weekend_hours=[0] * 24, dh=[], interactive=x["CLIENT"] in INTERACTIVE,
                                 kind="system" if x["USER_NAME"] == "SYSTEM" else "app" if is_runtime(x["USER_NAME"])
                                 else "service" if is_service(x["USER_NAME"])
                                 else "person", ops=set(), warehouses=set(), run_by=set(), rows_inserted=0, rows_updated=0,
                                 rows_deleted=0, seconds=0.0))
        r["queries"] += q
        r["ops"] |= {x["OPERATION"]} if x.get("OPERATION") else set()
        r["warehouses"] |= {x["WAREHOUSE_NAME"]} if x.get("WAREHOUSE_NAME") else set()
        r["run_by"] |= {f"{x['RUN_KIND']} {x['RUN_BY']}"} if x.get("RUN_BY") else set()
        for c in ("inserted", "updated", "deleted"):
            r["rows_" + c] += int(x.get("ROWS_" + c.upper()) or 0)
        r["seconds"] += float(x.get("SECONDS") or 0)
        for h, n in hrs.items():
            r["weekend_hours" if d.weekday() >= 5 else "hours"][int(h)] += int(n)
            if 0 <= i < ACTIVITY_DAYS:
                r["dh"].append([i, int(h), int(n)])
        if d.weekday() >= 5:
            r["weekend"] += q
        r["days"].add(d)
        r["last"] = max(r["last"], last)
        if 0 <= i < ACTIVITY_DAYS:
            r["daily"][i] += q
    out = [dict(r, days=len(r["days"]), first_day=min(r["days"]).isoformat(), ops=sorted(r["ops"]), warehouses=sorted(r["warehouses"]),
                run_by=sorted(r["run_by"]), seconds=round(r["seconds"], 1))
           for r in sorted(rows.values(), key=lambda r: -r["queries"])]
    return dict(first=first.isoformat(), last=end.isoformat(), daily=daily,
                by={k: sorted(v.values(), key=lambda b: -(b["read"] + b["write"] + b["ddl"])) for k, v in by.items()},
                rows=out, likely=sum(r["queries"] for r in out if r["likely"]), housekeeping=housekeeping, ddl=sorted((r for r in out if r["action"] == "DDL"), key=lambda r: r["last"], reverse=True))


MAX_THRU = 200  # rows of reads through a view sent; the counts cover all
INFER_MAX = 200  # objects one walk up the dependencies (used_through) visits at most


def through(name, what, user=None, kinds=frozenset(), days=ACTIVITY_DAYS):
    """Reads through a view (BASE rows), kept apart from the direct use that activity() and rules 24-28 count. what as
    in activity(), or all (the whole account); user, kinds as there; days: back from the snapshot. dict(queries,
    n (rows), via [dict(key, n)], rows [dict(object, via, user, role, queries, days, last, daily (ACTIVITY_DAYS, oldest
    first))], busiest first, MAX_THRU at most). via: the object the query named (None: it named none, an
    owner's-rights procedure); a query naming several counts under the first by name (activity_sql)."""
    pre = name + "."
    match = dict(object=lambda x: x["OBJECT_NAME"] == name, user=lambda x: x["USER_NAME"] == name,
                 role=lambda x: x["ROLE_NAME"] == name, app=lambda x: x.get("APP") == name,
                 scope=lambda x: x["OBJECT_NAME"].startswith(pre) or (x.get("APP") or "").startswith(pre),
                 all=lambda x: True)[what]
    end = day(ref_time())
    first = end - timedelta(days=ACTIVITY_DAYS - 1)
    rows, via = {}, Counter()
    for x in thru:
        if not match(x) or (user and x["USER_NAME"] != user) or (kinds and act_kind("READ", x["QUERY_TYPE"]) not in kinds):
            continue
        d = day(x["DAY"])
        if not 0 <= (end - d).days < days:
            continue
        q, v, role = int(x["QUERIES"] or 0), x.get("SOURCE") or "", x["ROLE_NAME"] or "–"
        r = rows.setdefault((x["OBJECT_NAME"], v, x["USER_NAME"], role), dict(
            object=x["OBJECT_NAME"], via=v or None, user=x["USER_NAME"], role=role, queries=0, days=set(), last="",
            daily=[0] * ACTIVITY_DAYS))
        r["queries"] += q
        r["days"].add(d)
        r["last"] = max(r["last"], str(x["LAST_USED"] or x["DAY"])[:16])
        if 0 <= (d - first).days < ACTIVITY_DAYS:
            r["daily"][(d - first).days] += q
        via[v] += q
    out = sorted(rows.values(), key=lambda r: (-r["queries"], r["object"], r["via"] or "", r["user"], r["role"]))
    return dict(queries=sum(via.values()), n=len(out), via=[dict(key=k or None, n=n) for k, n in via.most_common()],
                rows=[dict(r, days=len(r["days"])) for r in out[:MAX_THRU]])


UNKNOWN_ROLE = "(unknown role)"  # ROLE_NAME of a query without a QUERY_HISTORY row (activity_sql)


def view_chain(top, base):
    """The views between top (the view a query named) and base (a table it read through it), top side first, by the
    shortest chain of dependencies (dep_of walked up from base, INFER_MAX objects at most); [] when none is known."""
    def make():
        prev, todo = {base: None}, [base]
        for o in todo:
            if o == top:
                break
            for up in sorted(dep_of.get(o, ())):
                if up not in prev and len(prev) < INFER_MAX:
                    prev[up] = o
                    todo.append(up)
        if top not in prev:
            return []
        out, o = [], prev[top]
        while o is not None and o != base:
            out.append(o)
            o = prev[o]
        return out
    return cached(("view_chain", top, base), make)


def readers_of(name, user=None, kinds=frozenset()):
    """Who read the object name in the activity window: directly (READ rows) or through a view (BASE rows), one row
    per user with both marks when both. user, kinds as in activity(). dict(n (users), thru (of them, users with a read
    through a view), head (readers_head), rows [dict(user, kind, roles, direct, through (queries), via [dict(view
    (None: the query named none, an owner's-rights procedure), between [views in the middle, view_chain])], marks
    ("direct", "through VIEW > MIDDLE VIEW"), last, daily, tdaily (queries per day, oldest first))], most queries
    first). Rules 24-28 count the direct use only."""
    end = day(ref_time())
    first = end - timedelta(days=ACTIVITY_DAYS - 1)
    out = {}
    for x in (x for xs in (acts, thru) for x in xs):
        if x["OBJECT_NAME"] != name or x["ACTION"] not in ("READ", "BASE") or (user and x["USER_NAME"] != user) \
                or (kinds and act_kind("READ", x["QUERY_TYPE"]) not in kinds):
            continue
        i, q, u, base = (day(x["DAY"]) - first).days, int(x["QUERIES"] or 0), x["USER_NAME"], x["ACTION"] == "BASE"
        if not 0 <= i < ACTIVITY_DAYS:
            continue
        r = out.setdefault(u, dict(user=u, kind="system" if u == "SYSTEM" else "app" if is_runtime(u) else
                                   "service" if is_service(u) else "person", roles=set(), direct=0, through=0, via={},
                                   last="", daily=[0] * ACTIVITY_DAYS, tdaily=[0] * ACTIVITY_DAYS))
        r["roles"].add(x["ROLE_NAME"] or "–")
        r["through" if base else "direct"] += q
        r["tdaily" if base else "daily"][i] += q
        r["last"] = max(r["last"], str(x["LAST_USED"] or x["DAY"])[:16])
        if base:
            v = x.get("SOURCE") or None
            r["via"].setdefault(v, view_chain(v, name) if v else [])
    rows = sorted(out.values(), key=lambda r: (-(r["direct"] + r["through"]), r["user"]))
    for r in rows:
        r["via"] = [dict(view=v, between=b) for v, b in sorted(r["via"].items(), key=lambda t: t[0] or "")]
        r["roles"] = sorted(r["roles"])
        r["marks"] = ["direct"] * bool(r["direct"]) + [
            f"through {' > '.join([v['view'], *v['between']])}" if v["view"] else "through a procedure or task" for v in r["via"]]
    m = sum(r["through"] > 0 for r in rows)
    return dict(n=len(rows), thru=m, head=readers_head(len(rows), m), rows=rows)


def readers_head(n, m):
    """The readers headline; the Activity tab writes the same for its period."""
    return f"{n} read it ({m} through a view)"


def used_through(name):
    """Inferred use of a view or table in the middle: name has no direct use in the activity window, but objects built
    on it (dep_of, walked up transitively, cycle-safe, INFER_MAX objects at most) were read. Snowflake records the
    object a query named and the base tables, never the views in between, so this is a guess from TBL_ACCESS_DEPENDENCY.
    dict(tops [dict(object, queries, users, last, path [name, ..., object])], busiest first, capped); None when name
    has direct use or nothing above it was read."""
    def make():  # object -> [read queries, users, last read]; every object with any direct use
        reads, seen = {}, set()
        for x in acts:
            seen.add(x["OBJECT_NAME"])
            if x["ACTION"] == "READ":
                r = reads.setdefault(x["OBJECT_NAME"], [0, set(), ""])
                r[0] += int(x["QUERIES"] or 0)
                r[1].add(x["USER_NAME"])
                r[2] = max(r[2], str(x["LAST_USED"] or x["DAY"])[:16])
        return reads, seen
    reads, seen = cached("read_use", make)
    if name in seen or name not in dep_of:
        return None
    prev, todo = {name: None}, [name]
    for o in todo:  # breadth first: the shortest chain to each object above
        for up in sorted(dep_of.get(o, ())):
            if up not in prev and len(prev) < INFER_MAX:
                prev[up] = o
                todo.append(up)
    tops = []
    for o in prev:
        if o != name and o in reads:
            path = [o]
            while prev[path[-1]] is not None:
                path.append(prev[path[-1]])
            q, us, last = reads[o]
            tops.append(dict(object=o, queries=q, users=len(us), last=last, path=path[::-1]))
    if not tops:
        return None
    return dict(tops=sorted(tops, key=lambda x: (-x["queries"], x["object"])),
                capped=len(prev) >= INFER_MAX and any(set(dep_of.get(o, ())) - set(prev) for o in prev))


ACT_DIMS = dict(user="USER_NAME", role="ROLE_NAME", client="CLIENT", object="OBJECT_NAME")
ACT_PERIODS = (7, 30, ACTIVITY_DAYS)  # Activity page: days to look back


def activity_cube(days):
    """The whole account's table use in the last days (Activity page; None: every period, per day (queries, off,
    by hour), and the age of each day): {(user, role, client, object): [queries, reads,
    writes, ddl, off-hours queries (weekends or outside WORK_HOURS, UTC), last]}, one pass for every period, kept per
    loaded data. A query that reads one object and changes it counts in both, as on the Activity tabs."""
    def make():  # one pass fills every period
        end, cubes, seen, when = day(ref_time()), {n: {} for n in ACT_PERIODS}, {}, {}
        for x in acts:
            dd = x["DAY"]
            if dd not in seen:
                d = day(dd)
                seen[dd] = (end - d).days, d.weekday() >= 5
            age, weekend = seen[dd]
            if not 0 <= age < ACT_PERIODS[-1]:
                continue
            k = (x["USER_NAME"], x["ROLE_NAME"] or "–", client_label(x["CLIENT"]), x["OBJECT_NAME"])
            q, act, last = int(x["QUERIES"] or 0), {"READ": 1, "WRITE": 2, "DDL": 3}[x["ACTION"]], str(x["LAST_USED"] or "")[:16]
            hours = x.get("HOURS") or {}
            off = (0 if x.get("RUN_KIND", "direct") != "direct" or is_service(x["USER_NAME"])  # scheduled work: people by hand only
                   else q if weekend else sum(int(n) for h, n in hours.items() if not WORK_HOURS[0] <= int(h) < WORK_HOURS[1]))
            w = when.setdefault(dd, [0, 0, [0] * 24])
            w[0] += q
            w[1] += off
            for h, n in hours.items():
                w[2][int(h)] += int(n)
            for n, cube in cubes.items():
                if age < n:
                    v = cube.setdefault(k, [0, 0, 0, 0, 0, ""])
                    v[0] += q
                    v[act] += q
                    v[4] += off
                    v[5] = max(v[5], last)
        return cubes, when, {d: v[0] for d, v in seen.items()}
    got = cached("activity_cubes", make)
    return got if days is None else got[0][days]


def activity_all(days, r, c, rows=11, cols=7, who=50):
    """Activity page: dict(total, reads, writes, ddl, off, dims {dim: [dict(key, n)], busiest first, 12 at most}, n {dim: how
    many}, cross dict(r, c, rows [names], cols [names], cells [[queries]], off [[off-hours queries]]; the quiet rest is one
    "Other (n)" row / column), who [the busiest (user, role, client, object)], who_total). r, c: two of ACT_DIMS."""
    cube, names = activity_cube(days), list(ACT_DIMS)
    sums = {k: {} for k in names}
    tot = [0] * 5
    for k, v in cube.items():
        for i, dim in enumerate(names):
            sums[dim][k[i]] = sums[dim].get(k[i], 0) + v[0]
        for i in range(5):
            tot[i] += v[i]
    top = {dim: sorted(m.items(), key=lambda kv: (-kv[1], kv[0])) for dim, m in sums.items()}

    def axis(dim, most):
        ks = [k for k, _ in top[dim]]
        if len(ks) <= most + 1:
            return ks, {k: i for i, k in enumerate(ks)}
        return ks[:most] + [f"Other ({len(ks) - most})"], {k: min(i, most) for i, k in enumerate(ks)}
    rn, ri = axis(r, rows)
    cn, ci = axis(c, cols)
    cells, off = [[0] * len(cn) for _ in rn], [[0] * len(cn) for _ in rn]
    ra, ca = names.index(r), names.index(c)
    for k, v in cube.items():
        i, j = ri[k[ra]], ci[k[ca]]
        cells[i][j] += v[0]
        off[i][j] += v[4]
    _, when, age = activity_cube(None)
    back = sorted(d for d in when if age[d] < days)
    hours = [[0] * 24 for _ in range(7)]
    for d in back:
        for h, n in enumerate(when[d][2]):
            hours[day(d).weekday()][h] += n
    best = heapq.nsmallest(who, cube.items(), key=lambda kv: (-kv[1][0], kv[0]))
    return dict(total=tot[0], reads=tot[1], writes=tot[2], ddl=tot[3], off=tot[4], hours=any(x.get("HOURS") for x in acts),
                daily=[dict(day=str(d)[:10], queries=when[d][0], off=when[d][1]) for d in back], by_hour=hours,
                dims={d: [dict(key=k, n=n) for k, n in xs[:12]] for d, xs in top.items()}, n={d: len(xs) for d, xs in top.items()},
                cross=dict(r=r, c=c, rows=rn, cols=cn, cells=cells, off=off), who_total=len(cube),
                who=[dict(zip(names, k), queries=v[0], read=v[1], write=v[2], ddl=v[3], off=v[4], last=v[5],
                          kind="service" if is_service(k[0]) else "person", sensitive=k[3] in sens) for k, v in best])


def query_sql(name, what, first, last):
    """Copy-only SQL that lists every query behind the Activity tab, one by one (query id, time, user, role, statement,
    client; never the query text), to run in Snowflake. The app never runs it."""
    q = quoted(name)
    where = {"object": f"""O.VALUE:"objectName"::STRING = '{q}'""", "user": f"A.USER_NAME = '{q}'",
             "role": f"Q.ROLE_NAME = '{q}'", "app": f"TRY_PARSE_JSON(Q.QUERY_TAG):StreamlitName::STRING = '{q}'",
             "scope": f"""(O.VALUE:"objectName"::STRING LIKE '{q}.%' OR {APP_OF} LIKE '{q}.%')"""}[what]
    return f"""-- Every query behind the Activity tab of {q}, one by one, {first} to {last} (UTC). Read-only.
SELECT DISTINCT A.QUERY_ID, A.QUERY_START_TIME, A.USER_NAME, Q.ROLE_NAME, Q.QUERY_TYPE,
       O.VALUE:"objectName"::STRING AS OBJECT_NAME, S.CLIENT_APPLICATION_ID
FROM {AU}.ACCESS_HISTORY A
JOIN LATERAL FLATTEN(ARRAY_CAT(ARRAY_CAT(A.DIRECT_OBJECTS_ACCESSED, A.OBJECTS_MODIFIED),
                               ARRAY_CONSTRUCT_COMPACT(A.OBJECT_MODIFIED_BY_DDL))) O
JOIN {AU}.QUERY_HISTORY Q ON Q.QUERY_ID = A.QUERY_ID AND Q.START_TIME >= '{first} 00:00:00 +00:00'::TIMESTAMP_TZ
  AND Q.START_TIME < DATEADD(DAY, 1, '{last} 00:00:00 +00:00'::TIMESTAMP_TZ)
LEFT JOIN {AU}.SESSIONS S ON S.SESSION_ID = Q.SESSION_ID   -- a session opens before its queries
  AND S.CREATED_ON < DATEADD(DAY, 1, '{last} 00:00:00 +00:00'::TIMESTAMP_TZ)
WHERE A.QUERY_START_TIME >= '{first} 00:00:00 +00:00'::TIMESTAMP_TZ
  AND A.QUERY_START_TIME < DATEADD(DAY, 1, '{last} 00:00:00 +00:00'::TIMESTAMP_TZ)
  AND {where}
ORDER BY A.QUERY_START_TIME DESC;"""


# ---------- SQL to run yourself: the queries behind each page and Activity section ----------

DAYS_USAGE = 30  # query history read for roles and warehouses used (the snapshot's DAYS)
QUERIES = pathlib.Path(__file__).with_name("access_queries")  # the standalone query files (access_queries/test_queries.py)
NEEDS = ("-- Read-only. Needs SNOWFLAKE.ACCOUNT_USAGE: IMPORTED PRIVILEGES on database SNOWFLAKE, or the database roles\n"
         "-- SNOWFLAKE.SECURITY_VIEWER (grants, users) and SNOWFLAKE.GOVERNANCE_VIEWER (query and access history, tags,\n"
         "-- policies). Without them Snowflake says the view does not exist. ACCOUNT_USAGE lags up to 3 hours.\n")


def one_line(v):
    """v with line breaks and other control characters as spaces: a name from a link can't start a new SQL line."""
    return re.sub(r"[\x00-\x1f\x7f  ]", " ", str(v))


def quoted(v):
    """v for inside a single-quoted Snowflake string: one line, backslashes and quotes escaped."""
    return one_line(v).replace("\\", "\\\\").replace("'", "''")


def lit(v):
    """A SQL literal for a SET line."""
    return "NULL" if v is None else ("TRUE" if v else "FALSE") if isinstance(v, bool) else str(v) if isinstance(v, int) \
        else "'" + quoted(v) + "'"


def query_file(file, title, **sets):
    """One of the access_queries/ files with its SET lines filled in: dict(title, sql); None when the file is not
    there (an old deploy)."""
    f = QUERIES / file
    if not f.is_file():
        return None
    text = f.read_text(encoding="utf-8")
    for k, v in sets.items():
        text = re.sub(rf"^SET {k} = .*;$", lambda _, k=k, v=v: f"SET {k} = {lit(v)};", text, flags=re.M)
    return dict(title=title, sql=text.rstrip() + "\n")


def plain(title, about, sets, body):
    """A query of our own: comment lines, SET lines, then the SELECT (with $NAME for the SET values)."""
    head = "".join(f"-- {one_line(x)}\n" for x in about) + NEEDS
    return dict(title=title, sql=head + "".join(f"SET {k} = {lit(v)};\n" for k, v in sets.items()) + "\n" + body.strip() + "\n")


APP_OF = "COALESCE(TRY_PARSE_JSON(Q.QUERY_TAG):StreamlitName::STRING, REGEXP_SUBSTR(Q.QUERY_TAG, 'streamlitName: ?([^,]+)', 1, 1, 'e'))"
LOOKS = ("DESCRIBE", "SHOW")  # statement types that only look at an object, though ACCESS_HISTORY may log them as DDL

ACT_FILTER = {  # inside X's own WHERE: H. / Q. columns (USER_NAME is in both), not X.
    "object": ("OBJECT_NAME", "H.OBJECT_NAME = $OBJECT_NAME"), "user": ("USER_NAME", "H.USER_NAME = $USER_NAME"),
    "role": ("ROLE_NAME", "Q.ROLE_NAME = $ROLE_NAME"), "app": ("APP_NAME", f"{APP_OF} = $APP_NAME"),
    "scope": ("IN_SCOPE", f"(H.OBJECT_NAME LIKE $IN_SCOPE || '.%' OR {APP_OF} LIKE $IN_SCOPE || '.%')")}
ACT_BASE = """WITH A AS (   -- one row per query in the window (UTC days); L: its time in business time (TZ_HOURS)
    SELECT QUERY_ID, USER_NAME, QUERY_START_TIME AS T, DATEADD(HOUR, $TZ_HOURS, CONVERT_TIMEZONE('UTC', QUERY_START_TIME)) AS L,
           DIRECT_OBJECTS_ACCESSED, OBJECTS_MODIFIED, OBJECT_MODIFIED_BY_DDL
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY
    WHERE QUERY_START_TIME >= ($FROM_DAY || ' 00:00:00 +00:00')::TIMESTAMP_TZ   -- UTC days, whatever the session's time zone
      AND QUERY_START_TIME < DATEADD(DAY, 1, ($TO_DAY || ' 00:00:00 +00:00')::TIMESTAMP_TZ)),
H AS (   -- each object a query read (READ), changed (WRITE) or created, altered or dropped (DDL)
    SELECT A.QUERY_ID, A.USER_NAME, A.T, A.L, O.VALUE:"objectName"::STRING AS OBJECT_NAME, 'READ' AS ACTION
    FROM A, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) O
    UNION ALL
    SELECT A.QUERY_ID, A.USER_NAME, A.T, A.L, O.VALUE:"objectName"::STRING, 'WRITE' FROM A, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O
    UNION ALL
    SELECT QUERY_ID, USER_NAME, T, L, OBJECT_MODIFIED_BY_DDL:"objectName"::STRING, 'DDL' FROM A WHERE OBJECT_MODIFIED_BY_DDL IS NOT NULL),
X AS (   -- with the role, statement type, Streamlit app (query tag) and client of each query; a DESCRIBE or SHOW
          -- that ACCESS_HISTORY logs as DDL only looks at the object: READ
    SELECT H.QUERY_ID, H.USER_NAME, H.T, H.L, H.OBJECT_NAME,
           IFF(H.ACTION = 'DDL' AND (Q.QUERY_TYPE LIKE 'DESCRIBE%' OR Q.QUERY_TYPE LIKE 'SHOW%'), 'READ', H.ACTION) AS ACTION,
           Q.ROLE_NAME, Q.QUERY_TYPE, {app_of} AS APP,
           REGEXP_REPLACE(S.CLIENT_APPLICATION_ID, ' [0-9][0-9.]*$', '') AS CLIENT
    FROM H JOIN SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY Q ON Q.QUERY_ID = H.QUERY_ID AND Q.START_TIME >= ($FROM_DAY || ' 00:00:00 +00:00')::TIMESTAMP_TZ
      AND Q.START_TIME < DATEADD(DAY, 1, ($TO_DAY || ' 00:00:00 +00:00')::TIMESTAMP_TZ)
    LEFT JOIN SNOWFLAKE.ACCOUNT_USAGE.SESSIONS S ON S.SESSION_ID = Q.SESSION_ID   -- a session opens before its queries
      AND S.CREATED_ON < DATEADD(DAY, 1, ($TO_DAY || ' 00:00:00 +00:00')::TIMESTAMP_TZ)
    WHERE H.OBJECT_NAME IS NOT NULL AND COALESCE(Q.QUERY_TAG, '') <> '{tag}' AND COALESCE(Q.QUERY_TAG, '') NOT LIKE '%.{app}%'
      AND NOT STARTSWITH(SPLIT_PART(H.OBJECT_NAME, '.', 3), 'TBL_ACCESS_') AND {where})   -- not the app's own queries or tables
"""
OFF = "(DAYOFWEEKISO(L) > 5 OR HOUR(L) < $WORK_START OR HOUR(L) >= $WORK_END)"  # L is already in business time
ACT_SECTIONS = {  # key: (title, what it shows, the final SELECT on X)
    "tiles": ("Reads, writes, DDL and clients", "Queries per action, with users, roles and clients",
              "SELECT ACTION, COUNT(DISTINCT QUERY_ID) AS QUERIES, COUNT(DISTINCT USER_NAME) AS USERS,\n"
              "       COUNT(DISTINCT ROLE_NAME) AS ROLES, ARRAY_AGG(DISTINCT CLIENT) AS CLIENTS\nFROM X GROUP BY 1 ORDER BY 2 DESC;"),
    "client": ("Queries by client", "Queries per client and action; put ROLE_NAME or USER_NAME in place of CLIENT for the other views",
               "SELECT CLIENT, ACTION, COUNT(DISTINCT QUERY_ID) AS QUERIES, COUNT(DISTINCT OBJECT_NAME) AS OBJECTS,\n"
               "       COUNT(DISTINCT USER_NAME) AS USERS, ARRAY_AGG(DISTINCT ROLE_NAME) AS ROLES\nFROM X GROUP BY 1, 2 ORDER BY 3 DESC;"),
    "kinds": ("Statement kinds", "Queries per statement type, on how many objects and user / role / client rows",
              "SELECT QUERY_TYPE, ACTION, COUNT(DISTINCT QUERY_ID) AS QUERIES, COUNT(DISTINCT OBJECT_NAME) AS OBJECTS,\n"
              "       COUNT(DISTINCT USER_NAME || '|' || ROLE_NAME || '|' || COALESCE(CLIENT, '')) AS COMBOS\nFROM X GROUP BY 1, 2 ORDER BY 3 DESC;"),
    "matrix": ("Role × client", "Queries per role and client (one row per cell); put QUERY_TYPE or ACTION in place of CLIENT for other columns",
               "SELECT ROLE_NAME, CLIENT, COUNT(DISTINCT QUERY_ID) AS QUERIES\nFROM X GROUP BY 1, 2 ORDER BY 1, 3 DESC;"),
    "type_day": ("Queries by statement type, per day", "Queries per UTC day and action (DML = WRITE)",
                 "SELECT L::DATE AS DAY, ACTION, COUNT(DISTINCT QUERY_ID) AS QUERIES\nFROM X GROUP BY 1, 2 ORDER BY 1, 2;"),
    "by_day": ("Queries per day, by user", "Queries per UTC day and user; put ROLE_NAME, CLIENT, QUERY_TYPE or ACTION in place of USER_NAME",
               "SELECT L::DATE AS DAY, USER_NAME, COUNT(DISTINCT QUERY_ID) AS QUERIES\nFROM X GROUP BY 1, 2 ORDER BY 1, 3 DESC;"),
    "hours": ("Hours of use", "Queries per user and hour of day in your business time; OFF_HOURS = weekend or outside the working hours",
              f"SELECT USER_NAME, HOUR(L) AS LOCAL_HOUR, {OFF} AS OFF_HOURS,\n"
              "       COUNT(DISTINCT QUERY_ID) AS QUERIES\nFROM X GROUP BY 1, 2, 3 ORDER BY 1, 2;"),
    "off": ("Off-hours use by people", "Off-hours queries per user and object, with the statements, roles and clients",
            "SELECT USER_NAME, OBJECT_NAME, COUNT(DISTINCT QUERY_ID) AS OFF_HOURS_QUERIES, ARRAY_AGG(DISTINCT QUERY_TYPE) AS STATEMENTS,\n"
            f"       ARRAY_AGG(DISTINCT ROLE_NAME) AS ROLES, ARRAY_AGG(DISTINCT CLIENT) AS CLIENTS, MAX(T) AS LAST_USED\nFROM X WHERE {OFF}\n"
            "GROUP BY 1, 2 ORDER BY 3 DESC;"),
    "touched": ("Who touched what", "Queries per user and object (one row per cell); add WHERE <off-hours test> for off-hours only",
                "SELECT USER_NAME, OBJECT_NAME, COUNT(DISTINCT QUERY_ID) AS QUERIES\nFROM X GROUP BY 1, 2 ORDER BY 3 DESC;"),
    "objects": ("Objects, busiest first", "Reads, writes and DDL per object, with users and the last use",
                "SELECT OBJECT_NAME, COUNT(DISTINCT IFF(ACTION = 'READ', QUERY_ID, NULL)) AS READS,\n"
                "       COUNT(DISTINCT IFF(ACTION = 'WRITE', QUERY_ID, NULL)) AS WRITES, COUNT(DISTINCT IFF(ACTION = 'DDL', QUERY_ID, NULL)) AS DDL,\n"
                "       COUNT(DISTINCT USER_NAME) AS USERS, MAX(T) AS LAST_USED\nFROM X GROUP BY 1 ORDER BY READS + WRITES + DDL DESC;"),
    "who": ("Who used it", "One row per user, role and client: statements, queries per action, active days, first and last use",
            "SELECT USER_NAME, ROLE_NAME, CLIENT, ARRAY_AGG(DISTINCT QUERY_TYPE) AS STATEMENTS,\n"
            "       COUNT(DISTINCT IFF(ACTION = 'WRITE', QUERY_ID, NULL)) AS DML, COUNT(DISTINCT IFF(ACTION = 'READ', QUERY_ID, NULL)) AS READS,\n"
            "       COUNT(DISTINCT IFF(ACTION = 'DDL', QUERY_ID, NULL)) AS DDL, COUNT(DISTINCT L::DATE) AS ACTIVE_DAYS,\n"
            "       MIN(T) AS FIRST_USED, MAX(T) AS LAST_USED\nFROM X GROUP BY 1, 2, 3 ORDER BY DML + READS + DDL DESC;"),
    "ddl": ("DDL changes", "Every CREATE, ALTER or DROP: query id, time, user, role, statement (no query text)",
            "SELECT QUERY_ID, T AS STARTED, USER_NAME, ROLE_NAME, CLIENT, QUERY_TYPE, OBJECT_NAME\nFROM X WHERE ACTION = 'DDL' ORDER BY T DESC;"),
}


def activity_section_sql(name, what, first, last, key, work=WORK_HOURS):
    """The SQL behind one Activity section, for name (what: object | user | role | app | scope): dict(title, sql)."""
    title, about, select = ACT_SECTIONS[key]
    var, where = ACT_FILTER[what]
    sets = {var: name, "FROM_DAY": first, "TO_DAY": last, "TZ_HOURS": 0}
    if key in ("hours", "off"):
        sets |= {"WORK_START": work[0], "WORK_END": work[1]}
    return plain(f"{title}: {name}", [f"{title} for {name} ({what}), {first} to {last} (UTC days). {about}.",
                                      "Change the SET lines for another one or another window. TZ_HOURS shifts UTC to your business",
                                      "time (e.g. 2 for UTC+2): days and hours below are in that time."],
                 sets, ACT_BASE.format(where=where, tag=quoted(QUERY_TAG), app=quoted(APP_ST), app_of=APP_OF) + select)


def activity_once_sql(name, what, first, last, keys, work=WORK_HOURS):
    """The SQL behind every Activity section in keys from one read: the base (ACT_BASE) runs once, its query id is
    pinned right after it, and each section reads X from RESULT_SCAN of that id instead of reading ACCESS_HISTORY,
    QUERY_HISTORY and SESSIONS again. activity_section_sql() keeps each section standalone: dict(title, sql)."""
    var, where = ACT_FILTER[what]
    sets = {var: name, "FROM_DAY": first, "TO_DAY": last, "TZ_HOURS": 0, "WORK_START": work[0], "WORK_END": work[1]}
    base = ACT_BASE.format(where=where, tag=quoted(QUERY_TAG), app=quoted(APP_ST), app_of=APP_OF) + "SELECT * FROM X;\n"
    pin = "SET BASE_ID = LAST_QUERY_ID();   -- right after the base: the id of its result, read by every section below\n"
    return plain(f"Every section from one read: {name}",
                 [f"Every Activity section for {name} ({what}), {first} to {last} (UTC days), reading the history views once.",
                  "Run it all in one worksheet session: the base first, then any section; a result stays readable 24 hours.",
                  "Change the SET lines and run the base again for another one. TZ_HOURS as in the single sections."], sets,
                 base + pin + "".join(f"\n-- {ACT_SECTIONS[k][0]}: {ACT_SECTIONS[k][1]}\n"
                                      f"WITH X AS (SELECT * FROM TABLE(RESULT_SCAN($BASE_ID)))\n{ACT_SECTIONS[k][2]}\n"
                                      for k in keys))


def page_sql(page, p, first=None, last=None):
    """The SQL to run yourself behind a page, for every user, role and object it shows, whatever the parameter is
    called (user=, role=, name=, obj=, a= / b= on Compare, for_role=, ...; up to 2 of each): [dict(title, sql)], the
    most useful first. Grants come from the access_queries/ files; activity from activity_section_sql()."""
    vals = list(dict.fromkeys(v for k, v in p.items() if k not in ("page", "view", "show", "part", "by", "sev", "days") and v))
    rs = set(roles)
    users_ = [v for v in vals if v in profile or v in roles_of or v == p.get("user")]
    roles_ = [v for v in vals if v not in users_ and (v in rs or v == p.get("role"))]
    objs_ = [v for v in vals if v not in users_ and v not in roles_ and v in kinds]
    user, role, obj = (users_ or [""])[0], (roles_ or [""])[0], (objs_ or [""])[0]
    end = day(ref_time())
    first, last = first or (end - timedelta(days=ACTIVITY_DAYS - 1)).isoformat(), last or end.isoformat()
    out = []
    if page == "activity":
        return [plain("Who used what, with which role and client", [
            "Queries per user, role, client and object over the last DAYS days (ACCESS_HISTORY with QUERY_HISTORY and SESSIONS),",
            "a query that reads and changes an object counted once (the page counts it as a read and a write). No query text."], {"DAYS": 30}, """
SELECT A.USER_NAME, Q.ROLE_NAME, S.CLIENT_APPLICATION_ID, O.VALUE:"objectName"::STRING AS OBJECT_NAME,
       COUNT(DISTINCT A.QUERY_ID) AS QUERIES, MAX(A.QUERY_START_TIME) AS LAST_USED
FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY A
JOIN LATERAL FLATTEN(ARRAY_CAT(ARRAY_CAT(A.DIRECT_OBJECTS_ACCESSED, A.OBJECTS_MODIFIED),
                               ARRAY_CONSTRUCT_COMPACT(A.OBJECT_MODIFIED_BY_DDL))) O
JOIN SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY Q ON Q.QUERY_ID = A.QUERY_ID
  AND Q.START_TIME >= DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP())
LEFT JOIN SNOWFLAKE.ACCOUNT_USAGE.SESSIONS S ON S.SESSION_ID = Q.SESSION_ID
WHERE A.QUERY_START_TIME >= DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP())
GROUP BY 1, 2, 3, 4 ORDER BY QUERIES DESC LIMIT 1000;""")]
    if p.get("show") == "activity" and kinds.get(obj) == "WAREHOUSE":
        return [plain(f"Who ran queries on {obj}", [f"Queries per user and role on warehouse {obj}, last {DAYS_USAGE} days (QUERY_HISTORY)."],
                      {"WAREHOUSE_NAME": obj, "DAYS": DAYS_USAGE}, """
SELECT USER_NAME, ROLE_NAME, COUNT(*) AS QUERIES, SUM(CREDITS_USED_CLOUD_SERVICES) AS CLOUD_CREDITS,
       MIN(START_TIME) AS FIRST_USED, MAX(START_TIME) AS LAST_USED
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE WAREHOUSE_NAME = $WAREHOUSE_NAME AND START_TIME >= DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP())
GROUP BY 1, 2 ORDER BY 3 DESC;"""), query_file("5_object_users.sql", f"Who can use {obj}", OBJECT_NAME=obj)]
    if p.get("show") == "activity" and (user or role or obj):
        what = "user" if user else "role" if role else {"STREAMLIT": "app", "DATABASE": "scope", "SCHEMA": "scope"}.get(kinds.get(obj), "object")
        name = user or role or obj
        keys = (["tiles", "client", "kinds", "matrix", "type_day", "by_day", "who", "ddl"] if what in ("object", "app")
                else ["tiles", "off", "touched", "hours", "objects", "client", "kinds", "matrix", "type_day", "by_day", "who", "ddl"])
        return [activity_once_sql(name, what, first, last, keys)] + [
            activity_section_sql(name, what, first, last, k) for k in keys] + [dict(title=f"Every query, one by one: {name}",
                                                                                         sql=query_sql(name, what, first, last) + "\n")]
    for user in users_[:2]:
        out += [query_file("2_user_access.sql", f"Everything {user} can reach, through which roles", USER_NAME=user),
                query_file("1_user_roles.sql", f"Every role {user} holds", USER_NAME=user)]
    for role in roles_[:2]:
        out += [query_file("3_role_access.sql", f"Everything {role} reaches", ROLE_NAME=role),
                query_file("4_role_holders.sql", f"Who holds {role}, and through which roles", ROLE_NAME=role)]
    for obj in objs_[:2]:
        out += audit_sql(obj) if page == "object" else []
        out += [query_file("5_object_users.sql", f"Who can reach {obj}", OBJECT_NAME=obj),
                plain(f"Tags and policies on {obj}", [f"Tags on {obj}, its columns, its schema and its database (those apply to it too),",
                                                    "and the masking / row access policies on it; a policy attached to a tag applies to every",
                                                    "column carrying that tag."], {"OBJECT_NAME": obj}, """
WITH T AS (
    SELECT CASE DOMAIN WHEN 'DATABASE' THEN OBJECT_NAME WHEN 'SCHEMA' THEN OBJECT_DATABASE || '.' || OBJECT_NAME
                ELSE OBJECT_DATABASE || '.' || OBJECT_SCHEMA || '.' || OBJECT_NAME END AS OBJ,
           DOMAIN, IFF(DOMAIN = 'COLUMN', COLUMN_NAME, NULL) AS COLUMN_NAME,
           TAG_DATABASE || '.' || TAG_SCHEMA || '.' || TAG_NAME AS TAG_NAME, TAG_VALUE, APPLY_METHOD
    FROM SNOWFLAKE.ACCOUNT_USAGE.TAG_REFERENCES
    WHERE OBJECT_DELETED IS NULL AND DOMAIN IN ('DATABASE', 'SCHEMA', 'TABLE', 'COLUMN'))
SELECT 'TAG' AS KIND, OBJ, DOMAIN, COLUMN_NAME, TAG_NAME AS NAME, TAG_VALUE AS VALUE, APPLY_METHOD AS HOW
FROM T
WHERE OBJ IN ($OBJECT_NAME, SPLIT_PART($OBJECT_NAME, '.', 1), SPLIT_PART($OBJECT_NAME, '.', 1) || '.' || SPLIT_PART($OBJECT_NAME, '.', 2))
UNION ALL
SELECT POLICY_KIND, REF_DATABASE_NAME || '.' || REF_SCHEMA_NAME || '.' || REF_ENTITY_NAME, REF_ENTITY_DOMAIN, REF_COLUMN_NAME,
       POLICY_DB || '.' || POLICY_SCHEMA || '.' || POLICY_NAME, POLICY_STATUS, NULL
FROM SNOWFLAKE.ACCOUNT_USAGE.POLICY_REFERENCES
WHERE POLICY_KIND IN ('MASKING_POLICY', 'ROW_ACCESS_POLICY')
  AND REF_DATABASE_NAME || '.' || REF_SCHEMA_NAME || '.' || REF_ENTITY_NAME = $OBJECT_NAME
ORDER BY 1, 3, 4;""")]
    if page == "usage" and (user or role):
        q = use_sql("0").replace("'0'::TIMESTAMP_LTZ", "DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP())")  # the last $DAYS days
        out.insert(0, plain(f"Objects used by {user or role}", ["Tables and views read or changed per ISO week (ACCESS_HISTORY; "
                                                              "Enterprise edition), the 'used' side of Granted vs used."],
                            {"USER_NAME": user or None, "ROLE_NAME": role or None, "DAYS": USE_DAYS}, q.replace(
                                "FROM B WHERE OBJECT_NAME IS NOT NULL", "FROM B WHERE OBJECT_NAME IS NOT NULL AND USER_NAME = $USER_NAME") + ";"
                            if user else "-- A role's use is the use of the users who hold it: run this per user (4_role_holders.sql lists them).\n"
                            + q + ";"))
    if page in ("sensitive", "flow", "review") or (page == "home" and not out):
        out.append(plain("Sensitive tags", ["Every tag on databases, schemas, tables and columns; the app counts these as "
                                            f"sensitive: {SENSITIVE_TAGS}."], {}, """
SELECT CASE DOMAIN WHEN 'DATABASE' THEN OBJECT_NAME WHEN 'SCHEMA' THEN OBJECT_DATABASE || '.' || OBJECT_NAME
            ELSE OBJECT_DATABASE || '.' || OBJECT_SCHEMA || '.' || OBJECT_NAME END AS OBJ,
       DOMAIN, IFF(DOMAIN = 'COLUMN', COLUMN_NAME, NULL) AS COLUMN_NAME,
       TAG_DATABASE || '.' || TAG_SCHEMA || '.' || TAG_NAME AS TAG_NAME, TAG_VALUE, APPLY_METHOD
FROM SNOWFLAKE.ACCOUNT_USAGE.TAG_REFERENCES
WHERE OBJECT_DELETED IS NULL AND DOMAIN IN ('DATABASE', 'SCHEMA', 'TABLE', 'COLUMN')
ORDER BY 1, 3;"""))
    if page in ("rules", "home", "whatif", "review") or not out:
        out += [plain("Grants to PUBLIC", ["Privileges every user gets through PUBLIC (rule 9)."], {}, """
SELECT PRIVILEGE, GRANTED_ON, TABLE_CATALOG, TABLE_SCHEMA, NAME, GRANTED_BY, CREATED_ON
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES
WHERE DELETED_ON IS NULL AND GRANTED_TO = 'ROLE' AND GRANTEE_NAME = 'PUBLIC'
ORDER BY 2, 3, 4, 5;"""),
                plain("Admin roles held by users", ["Users holding an admin role directly (rule 5; through other roles: "
                                                    "4_role_holders.sql per admin role)."], {}, f"""
SELECT GRANTEE_NAME AS USER_NAME, ROLE, GRANTED_BY, CREATED_ON
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_USERS
WHERE DELETED_ON IS NULL AND ROLE IN ({", ".join(lit(r) for r in sorted(ADMIN))})
ORDER BY 2, 1;"""),
                plain("Dormant and disabled users with roles", [f"Users with no login for {DORMANT_DAYS} days (or never), "
                                                                "or disabled, who still hold roles (rules 8, 16)."], {"DAYS": DORMANT_DAYS}, """
SELECT U.NAME AS USER_NAME, U.TYPE, U.DISABLED, U.LAST_SUCCESS_LOGIN, COUNT(G.ROLE) AS ROLES
FROM SNOWFLAKE.ACCOUNT_USAGE.USERS U
JOIN SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_USERS G ON G.GRANTEE_NAME = U.NAME AND G.DELETED_ON IS NULL
WHERE U.DELETED_ON IS NULL
  AND (U.DISABLED = TRUE OR U.LAST_SUCCESS_LOGIN IS NULL OR U.LAST_SUCCESS_LOGIN < DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP()))
GROUP BY 1, 2, 3, 4 ORDER BY 4 NULLS FIRST;""")]
    return [x for x in out if x]

def used_path(u, r, o, action):
    """The grant path behind one use: u (None for a role page) -> ... -> r, the role used -> ... -> the holder of a
    privilege on o that fits the action (READ: a read privilege, else a write or OWNERSHIP) -> o, shortest first.
    (path, privilege) or None when that role reaches no such grant now (an admin role, or the grant is gone)."""
    if u is None:
        head = [r]
    else:
        ups_ = [data_use(s)[0].get(r) for s in roles_of.get(u, []) + ["PUBLIC"]]
        ups_ = [x for x in ups_ if x]
        if not ups_:
            return None
        head = [u] + min(ups_, key=len)
    best = data_use(r)[0]
    fit = READ_PRIVS if action == "READ" else WRITE_PRIVS | {"OWNERSHIP"}
    hits = [(len(best[h]), best[h], pv) for h, pv, _ in on.get(o, []) if h in best and pv in fit]
    if not hits:
        return None
    _, p, pv = min(hits, key=lambda t: (t[0], t[2]))
    return head + p[1:] + [o], pv


def activity_graph(name, what, rows):
    """Paths diagram of the Activity tab: activity() rows as grant paths (used_path), at most MAX_OBJECTS objects
    (most queries first) on a person or role page. ((lanes, edges, notes) or None, [rows with no grant path now])."""
    objs = list(dict.fromkeys(r["object"] for r in rows))[:MAX_OBJECTS]
    shown, gone, seen = {}, [], set()
    for r in rows:
        k = (r["user"], r["role"], r["object"], r["action"])
        if r["object"] not in objs or r["role"] in ("–", UNKNOWN_ROLE) or k in seen:
            continue
        seen.add(k)
        hit = used_path(None if what == "role" else r["user"], r["role"], r["object"], r["action"])
        if not hit:
            gone.append(dict(user=r["user"], role=r["role"], object=r["object"], action=r["action"]))
            continue
        x = shown.setdefault((r["object"], hit[1]), dict(object=r["object"], privilege=hit[1], type=kinds.get(r["object"], ""),
                                                         kind="user", paths=[]))
        if hit[0] not in x["paths"]:
            x["paths"].append(hit[0])
    rs = list(shown.values())
    if not rs:
        return None, gone
    if what == "object":
        users = sorted({p[0] for x in rs for p in x["paths"]})
        return object_graph(name, kinds.get(name, ""), rs, users), gone
    return down_graph(name, rs, user=what == "user"), gone


def user_sens(u):
    """Sensitive objects user u reads through any role they hold (PUBLIC too)."""
    s = sens_roles()
    return cached(("user_sens", u), lambda: set().union(*(s.get(r, ()) for r in roles_of.get(u, []) + ["PUBLIC"])))


def app_exposure(app):
    """A Streamlit app runs with its owner's rights: whoever can open it sees what the owner role reads. dict(owner
    [roles holding OWNERSHIP], sensitive {object: sensitive columns ([] = whole object)} the owner reads, holders
    {role holding USAGE on the app itself: [users reaching it]}, exposed {user: [sensitive objects they cannot read
    themselves]}, runs: app_runs() or None); None when the app has no owner in this data."""
    owner = sorted(r for r, pv, _ in on.get(app, []) if pv == "OWNERSHIP")
    if not owner:
        return None
    seen = {o: sensitive_cols(o) for r in owner for o in sens_roles().get(r, ())}
    holders = {r: sorted(x for (x, u) in up_rows(r) if u) for r, pv, _ in on.get(app, []) if pv == "USAGE"}
    exposed = {u: sorted(seen.keys() - user_sens(u)) for us in holders.values() for u in us}
    return dict(owner=owner, sensitive=dict(sorted(seen.items())), holders=holders,
                exposed={u: v for u, v in sorted(exposed.items()) if v}, runs=app_run(app, owner))


def app_run(app, owner):
    """Where the app runs (app_info): dict(warehouse, pool, runtime, source, main_file, missing [its warehouse or pool
    the owner roles can't use: the app then fails to start or to query]); None when DESCRIBE was not read. Every
    role holds PUBLIC; Snowflake's own compute pools are PUBLIC's, also when built-ins are hidden."""
    r = app_runs.get(app)
    if not r:
        return None
    reach = {y for o in owner + ["PUBLIC"] for y in admin_below(o)}
    usable = {o for y in reach for pv, _, o in granted.get(y, []) if pv in ("USAGE", "OWNERSHIP")}
    return dict(warehouse=r["QUERY_WAREHOUSE"], pool=r["COMPUTE_POOL"], runtime=r["RUNTIME_NAME"],
                source=r["SOURCE_LOCATION"], main_file=r["MAIN_FILE"],
                missing=[x for x in (r["QUERY_WAREHOUSE"], r["COMPUTE_POOL"]) if x and x not in usable and not is_builtin(x)])


LINEAGE_MAX = int(os.environ.get("LINEAGE_MAX", "1000"))  # objects in one lineage tree (each way); the rest are counted


def dep_state():
    """(ok, reason): whether the loaded data has OBJECT_DEPENDENCIES (lineage, rule 30)."""
    if deps or (run.get("SOURCES") or {}).get("dependencies") == "ACCOUNT_USAGE":
        return True, None
    if (source.get("data") or {}).get("DEPENDENCY") is None:
        return False, ("This data has no object dependencies: it was read before the app read them, or the snapshot "
                       "tables predate TBL_ACCESS_DEPENDENCY (run sql/1_setup.sql again, then rebuild the snapshot).")
    return False, (run.get("NOTES") or {}).get("dependencies") or "OBJECT_DEPENDENCIES lists nothing for these objects."


def lineage_tree(obj, up=True):
    """obj and what it is built from (up) or what is built on it, every level: defined hops (OBJECT_DEPENDENCIES: a
    view, dynamic table or stream reads it) and copied hops (ACTIVITY MOVE rows: a write copied it, from a stage too).
    Node: dict(name, type, known (in this data), sensitive, defined, copy (dict(queries, last, types, roles, joined (only
    joined or filtered on, no column copied)) or None),
    cycle (back to an object on its own chain), seen (drawn above already: no children again), children, more
    (children past LINEAGE_MAX))."""
    links, moves, done, left = deps if up else dep_of, moved_from if up else moved_to, set(), [LINEAGE_MAX]

    def node(x, t, chain, defined=False, copy=None):
        n = dict(name=x, type=kinds.get(x) or t, known=x in kinds, sensitive=x in sens, defined=defined,
                 copy=copy and {k: v for k, v in copy.items() if k != "days"} | dict(types=sorted(copy["types"]), roles=sorted(copy["roles"]),
                                                                                       freq=how_often(copy), age=age_of(copy["last"])), cycle=x in chain,
                 seen=x in done and x not in chain, children=[], more=0)
        if n["cycle"] or n["seen"]:
            return n
        done.add(x)
        for y in sorted(links.get(x, {}).keys() | moves.get(x, {}).keys()):
            if left[0] <= 0:
                n["more"] += 1
                continue
            left[0] -= 1
            n["children"].append(node(y, links.get(x, {}).get(y), chain | {x}, y in links.get(x, {}), moves.get(x, {}).get(y)))
        return n
    return node(obj, kinds.get(obj), frozenset())


def bases(obj):
    """Every object obj is built from, at any depth: {object: the shortest chain obj->...->object}."""
    def make():
        out, todo = {}, [[obj]]
        for p in todo:
            for y in sorted(deps.get(p[-1], {})):
                if y != obj and y not in out:
                    out[y] = p + [y]
                    todo.append(p + [y])
        return out
    return cached(("bases", obj), make)


def bare_cols(obj):
    """The sensitive data of obj a masking policy leaves in clear: its unmasked sensitive columns, [] for an object
    tagged as a whole; None when every sensitive column is masked (masks apply through a view too)."""
    cols = sensitive_cols(obj)
    if not cols:
        return []
    left = [c for c in cols if c not in policies_of(obj)["columns"]]
    return left or None


def lineage_sql(obj):
    """Worksheet SQL behind An object > Lineage for obj: what it is built from (every level) and what is built on it
    (OBJECT_DEPENDENCIES), the copies into or out of it and its column lineage (ACCESS_HISTORY, LINEAGE_DAYS). Read-only; the
    app shows it and never runs it."""
    o = quoted(obj)
    name = lambda p: f"{p}_DATABASE || '.' || {p}_SCHEMA || '.' || {p}_OBJECT_NAME"
    return f"""-- Lineage of one object. Read-only; needs SNOWFLAKE.ACCOUNT_USAGE (copies: Enterprise edition).
SET OBJ = '{o}';
SET DAYS = {LINEAGE_DAYS};

-- 1. Built from, every level: a view on a view on a table (OBJECT_DEPENDENCIES, up to 3 hours behind)
WITH RECURSIVE D AS (
    SELECT DISTINCT {name("REFERENCING")} AS OBJECT_NAME, {name("REFERENCED")} AS BUILT_FROM,
           REFERENCED_OBJECT_DOMAIN AS BUILT_FROM_TYPE
    FROM SNOWFLAKE.ACCOUNT_USAGE.OBJECT_DEPENDENCIES),
UP (LVL, OBJECT_NAME, BUILT_FROM, BUILT_FROM_TYPE) AS (
    SELECT 1, OBJECT_NAME, BUILT_FROM, BUILT_FROM_TYPE FROM D WHERE OBJECT_NAME = $OBJ
    UNION ALL
    SELECT UP.LVL + 1, D.OBJECT_NAME, D.BUILT_FROM, D.BUILT_FROM_TYPE FROM D JOIN UP ON D.OBJECT_NAME = UP.BUILT_FROM
    WHERE UP.LVL < 20)
SELECT DISTINCT LVL, OBJECT_NAME, BUILT_FROM, BUILT_FROM_TYPE FROM UP ORDER BY LVL, OBJECT_NAME;

-- 2. Built on it, one level (swap the names in 1 for every level)
SELECT DISTINCT {name("REFERENCING")} AS OBJECT_NAME, REFERENCING_OBJECT_DOMAIN AS OBJECT_TYPE
FROM SNOWFLAKE.ACCOUNT_USAGE.OBJECT_DEPENDENCIES WHERE {name("REFERENCED")} = $OBJ;

-- 3. Copies into or out of it: writes (COPY INTO, CREATE TABLE AS, INSERT, MERGE, UPDATE) that read one object and wrote another
WITH M AS (
    -- HOW: COPIED when a written column came from it (or the write names no column source), JOINED when only joined or filtered on
    SELECT H.QUERY_ID, H.QUERY_START_TIME, S.VALUE:"objectName"::STRING AS COPIED_FROM, T.VALUE:"objectName"::STRING AS COPIED_TO,
           IFF(NOT CONTAINS(COALESCE(TO_VARCHAR(T.VALUE:"columns"), ''), 'directSources')
               OR CONTAINS(TO_VARCHAR(T.VALUE:"columns"), '"objectName":"' || S.VALUE:"objectName"::STRING || '"'), 'COPIED', 'JOINED') AS HOW
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY H, LATERAL FLATTEN(H.OBJECTS_MODIFIED) T, LATERAL FLATTEN(H.DIRECT_OBJECTS_ACCESSED) S
    WHERE H.QUERY_START_TIME >= DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP())
      AND S.VALUE:"objectName"::STRING <> T.VALUE:"objectName"::STRING)
SELECT M.COPIED_FROM, M.COPIED_TO, M.HOW, Q.QUERY_TYPE, Q.ROLE_NAME, COUNT(DISTINCT M.QUERY_ID) AS QUERIES,
       MAX(M.QUERY_START_TIME) AS LAST_RUN
FROM M JOIN SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY Q ON Q.QUERY_ID = M.QUERY_ID
     AND Q.START_TIME >= DATEADD(DAY, -$DAYS, CURRENT_TIMESTAMP())
WHERE $OBJ IN (M.COPIED_FROM, M.COPIED_TO)
GROUP BY 1, 2, 3, 4, 5 ORDER BY LAST_RUN DESC;

-- 4. Columns: which column came from which (HOW = COPY: a write filled it; READ: a query read the base column through it)
SELECT * FROM ({lineage_cols_sql((date.today() - timedelta(days=LINEAGE_DAYS)).isoformat())})
WHERE $OBJ IN (OBJECT_NAME, SOURCE_NAME) ORDER BY LAST_USED DESC;

{get_lineage_sql(obj)}"""


def lineage_columns():
    """Every column with a hop in the column lineage, "DB.SCHEMA.OBJECT.COLUMN" -> (hops in, hops out), plus the
    columns tagged sensitive and every column of TBL_ACCESS_COLUMN (0, 0): what the Column lineage page's search finds."""
    def make():
        out = {}
        for xs in lin_in.values():
            for x in xs:
                if x["COLUMN_NAME"]:
                    k = f"{x['OBJECT_NAME']}.{x['COLUMN_NAME']}"
                    out[k] = (out.get(k, (0, 0))[0] + 1, out.get(k, (0, 0))[1])
                k = f"{x['SOURCE_NAME']}.{x['SOURCE_COLUMN']}"
                out[k] = (out.get(k, (0, 0))[0], out.get(k, (0, 0))[1] + 1)
        for o in sens:
            for c in sensitive_cols(o):
                out.setdefault(f"{o}.{c}", (0, 0))
        for o, cs in cols_of.items():  # every column the account lists (TBL_ACCESS_COLUMN), no hop: (0, 0)
            for c in cs:
                out.setdefault(f"{o}.{c}", (0, 0))
        return out
    return cached("lineage_columns", make)


def query_log_sql(objs, cols=()):
    """Text: every query in the last LINEAGE_DAYS that read or wrote objs (or only cols, "DB.SCHEMA.OBJECT.COLUMN"),
    per object, column, user and read / write, with the count, first and last time and one query id to open in
    Snowsight. Read-only; the app never runs it."""
    q = quoted
    if cols:
        vals = ", ".join(f"('{q(c.rsplit('.', 1)[0])}', '{q(c.rsplit('.', 1)[1])}')" for c in cols)
        picked, on = f"SELECT column1 AS OBJ, column2 AS COL FROM VALUES {vals}", "P.OBJ = U.OBJ AND P.COL = U.COL"
    else:
        vals = ", ".join(f"('{q(o)}')" for o in objs or ["<DB>.<SCHEMA>.<TABLE>"])
        picked, on = f"SELECT column1 AS OBJ FROM VALUES {vals}", "P.OBJ = U.OBJ"
    return f"""-- Query log for the {'ticked columns' if cols else 'picked tables'}: every query in the last {LINEAGE_DAYS} days that read or
-- wrote them, per object, column, user and kind. Read-only. EXAMPLE_QUERY_ID: open it in Snowsight (Monitoring >
-- Query history) to see the SQL text. Change the days, add names, or drop USER_NAME to count per column only.
WITH PICKED AS ({picked}),
U AS (
    SELECT H.QUERY_ID, H.QUERY_START_TIME AS T, H.USER_NAME, 'read' AS KIND, O.VALUE:"objectName"::STRING AS OBJ,
           C.VALUE:"columnName"::STRING AS COL
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY H, LATERAL FLATTEN(H.BASE_OBJECTS_ACCESSED) O,
         LATERAL FLATTEN(O.VALUE:"columns", OUTER => TRUE) C
    WHERE H.QUERY_START_TIME >= DATEADD(DAY, -{LINEAGE_DAYS}, CURRENT_TIMESTAMP())
    UNION ALL
    SELECT H.QUERY_ID, H.QUERY_START_TIME, H.USER_NAME, 'write', O.VALUE:"objectName"::STRING, C.VALUE:"columnName"::STRING
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY H, LATERAL FLATTEN(H.OBJECTS_MODIFIED) O,
         LATERAL FLATTEN(O.VALUE:"columns", OUTER => TRUE) C
    WHERE H.QUERY_START_TIME >= DATEADD(DAY, -{LINEAGE_DAYS}, CURRENT_TIMESTAMP()))
SELECT U.OBJ, U.COL, U.USER_NAME, U.KIND, COUNT(DISTINCT U.QUERY_ID) AS QUERIES, MIN(U.T) AS FIRST_SEEN,
       MAX(U.T) AS LAST_SEEN, ANY_VALUE(U.QUERY_ID) AS EXAMPLE_QUERY_ID
FROM U JOIN PICKED P ON {on}
GROUP BY 1, 2, 3, 4
ORDER BY LAST_SEEN DESC;
"""


def drop_check_sql(objs):
    """Text to run before dropping or changing objs: Snowflake's own lineage (GET_LINEAGE, up to 5 levels) of each,
    one query per object and way, then all of them in one query; run it with a role that sees every object, since
    GET_LINEAGE leaves out (***) what the role can't see. Text only."""
    q = quoted
    dom = lambda o: "STAGE" if kinds.get(o) == "STAGE" else "TABLE"  # noqa: E731
    cols = ("DISTANCE, SOURCE_OBJECT_DATABASE || '.' || SOURCE_OBJECT_SCHEMA || '.' || SOURCE_OBJECT_NAME AS SOURCE, "
            "SOURCE_OBJECT_DOMAIN, TARGET_OBJECT_DATABASE || '.' || TARGET_OBJECT_SCHEMA || '.' || TARGET_OBJECT_NAME AS TARGET, "
            "TARGET_OBJECT_DOMAIN")
    one = lambda o, way: f"SELECT '{q(o)}' AS CHECKED, '{way}' AS WAY, {cols}\nFROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE('{q(o)}', '{dom(o)}', '{way}', 5))"  # noqa: E731
    if not objs:
        objs = ["<DB>.<SCHEMA>.<TABLE>"]
    out = ["-- Before you drop or change: check Snowflake's own lineage (GET_LINEAGE, Enterprise edition, up to 5 levels).",
           "-- Run it with a role that can see every object: what the role can't see comes back as ***.",
           "-- DOWNSTREAM: what would break. UPSTREAM: what it is built from. No row: nothing Snowflake knows of.", ""]
    for o in objs:
        out += [f"-- {o}", one(o, "DOWNSTREAM") + ";", one(o, "UPSTREAM") + ";", ""]
    if len(objs) > 1:
        out += ["-- All of them in one query: what depends on any of them", "\nUNION ALL\n".join(one(o, "DOWNSTREAM") for o in objs)
                + "\nORDER BY CHECKED, DISTANCE;"]
    return "\n".join(out) + "\n"


def get_lineage_sql(obj):
    """Section 5 of lineage_sql: Snowflake's own lineage (SNOWFLAKE.CORE.GET_LINEAGE) of obj and of its columns
    (sensitive and maybe sensitive first, then those in its column lineage), up and down. Text only."""
    q = quoted
    call = lambda n, dom, way: f"SELECT * FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE('{q(n)}', '{dom}', '{way}', 5));"  # noqa: E731
    dom = "STAGE" if kinds.get(obj) == "STAGE" else "TABLE"
    maybe = {c for (o, c) in maybe_sens() if o == obj}
    seen = {x["COLUMN_NAME"] for x in lin_in.get(obj, [])} | {x["SOURCE_COLUMN"] for x in lin_out.get(obj, [])}
    cols = sorted(set(sensitive_cols(obj)) | maybe | (seen - {None}), key=lambda c: (not sens_col(obj, c), c not in maybe, c))
    out = ["-- 5. Snowflake's own lineage, up to 5 levels each way (GET_LINEAGE, Enterprise edition; objects the role",
           "--    can't see are left out). Run the lines you need.",
           f"--    The object, then {'its columns' if cols else 'a column: put its name in'} (UPSTREAM: where it comes from, DOWNSTREAM: where it goes).",
           call(obj, dom, "UPSTREAM"), call(obj, dom, "DOWNSTREAM")]
    for c in cols or ["<COLUMN>"]:
        mark = " -- sensitive" if sens_col(obj, c) else " -- maybe sensitive" if c in maybe else ""
        out += [call(f"{obj}.{c}", "COLUMN", "UPSTREAM") + mark, call(f"{obj}.{c}", "COLUMN", "DOWNSTREAM")]
    return "\n".join(out) + "\n"


def lineage(obj):
    """An object's lineage: dict(ok, reason (dep_state: defined hops), copies (act_state: copied hops read), days,
    up (lineage_tree), down, exposed [dict(object (sensitive,
    at any depth below obj), columns (bare_cols), chain, users (count reading obj, not the object), names (the first 5),
    roles (consumer roles reading obj, not the object: rule 30's grantees))])."""
    ok, why = dep_state()
    exposed = []
    if ok and HIERARCHY_ON:
        mine = None
        for b, chain in bases(obj).items():
            if b not in sens or (cols := bare_cols(b)) is None:
                continue
            mine = (readers(obj), read_roles(obj)) if mine is None else mine
            gap, theirs = sorted(mine[0] - readers(b)), read_roles(b)
            rs = sorted(r for r in mine[1] - theirs if role_kind(r) in ("functional", "group") and not is_build(r))
            exposed.append(dict(object=b, columns=cols, chain=chain, users=len(gap), names=gap[:5], roles=rs))
    return dict(ok=ok, reason=why, copies=act_state()[0] or bool(moved_from), days=LINEAGE_DAYS, act_days=ACTIVITY_DAYS,
                col_reason=col_state()[1], up=lineage_tree(obj),
                down=lineage_tree(obj, False), exposed=exposed, columns=column_lineage(obj),
                maybe=[dict(v, name=c) for (o, c), v in maybe_sens().items() if o == obj],
                origins={f"{o}.{c}": v for (o, c), v in maybe_sens().items()})


FRESH = ((1, "current"), (7, "recent"), (30, "stale"))  # days since the last load -> age; more: "old"


def last_loads():
    """{object: last load "YYYY-MM-DD HH:MM"}: the latest write into it, from the copies (LINEAGE_DAYS) and the
    object activity's last write; a view, dynamic table or stream without one: the latest of what it is built on.
    A load ACCESS_HISTORY does not see (Snowpipe, an outside writer) is missing."""
    def make():
        out = {}
        for o, src in moved_from.items():
            for e in src.values():
                out[o] = max(out.get(o, ""), e["last"])
        for r in object_activity()["rows"]:
            if r[3]:
                out[r[0]] = max(out.get(r[0], ""), str(r[3])[:16])
        for v, bases in deps.items():
            ls = [out[b] for b in bases if b in out]
            if ls and v not in out:
                out[v] = max(ls)
        return {o: v for o, v in out.items() if v}
    return cached("last_loads", make)


def age_of(last):
    """current | recent | stale | old (FRESH) for a time "YYYY-MM-DD ...", none without one; from the data's read time."""
    if not last:
        return "none"
    n = max(0, (ref_time().date() - day(last)).days)
    return next((w for d, w in FRESH if n <= d), "old")


def how_often(copy):
    """How often a copy hop runs, a guess from its activity rows (ACTIVITY_DAYS): several an hour, hourly, daily,
    weekly, rarely or once; "older" when it was seen only before the activity window (no rows)."""
    days = sorted(copy.get("days") or ())
    if not days:
        return "older"
    if len(days) == 1:
        return "once"
    per_day, gap = copy["queries"] / len(days), (day(days[-1]) - day(days[0])).days / (len(days) - 1)
    return ("several an hour" if per_day >= 48 else "hourly" if per_day >= 12 else "daily" if gap <= 1.5
            else "weekly" if gap <= 8 else "rarely")


def freshness(obj):
    """dict(age (current | recent | stale | old | none | files), last, days): how long ago obj was last loaded
    (last_loads), counted from the data's read time; files: an external table or stage, which reads files in place."""
    if kinds.get(obj) in ("EXTERNAL TABLE", "STAGE"):  # reads its files where they lie: nothing is loaded into it
        return dict(age="files", last=None, days=None)
    last = last_loads().get(obj)
    if not last:
        return dict(age="none", last=None, days=None)
    n = max(0, (ref_time().date() - day(last)).days)
    return dict(age=next((w for d, w in FRESH if n <= d), "old"), last=last, days=n)


def late(src, dst):
    """Whether src was loaded on a later day than dst, which copies from it: dst may have missed a refresh."""
    if (moved_from.get(dst, {}).get(src) or {}).get("joined"):
        return False
    a, b = last_loads().get(src), last_loads().get(dst)
    return bool(a and b) and day(a) > day(b)


# ---------- stage and pipe links, files, patterns, who ran the writes ----------

LINK_WORDS = dict(STAGE_LOCATION="{d} reads the files on stage {s}", PIPE_SOURCE="pipe {d} loads the files that land on {s}",
                  PIPE_TARGET="pipe {s} loads into {d}")
FILE_BAD = ("FAILED", "LOAD_FAILED")  # TBL_ACCESS_FILES actions of files that did not arrive
RECENT = 7  # days, up to yesterday, file_patterns flags (the strip shows the whole window)
USAGE_LAG = 3  # hours ACCOUNT_USAGE (ACCESS_HISTORY, COPY_HISTORY, PIPE_USAGE_HISTORY) can lag behind
PATTERN_DAYS = max(ACTIVITY_DAYS, 4 * RECENT)  # days file_patterns learns from (FILES_DAYS keeps more)


def link_tip(src, dst):
    """The words for a stage or pipe link (file_link) of a lineage line, None for another line."""
    k = file_link.get((src, dst))
    return LINK_WORDS[k].format(s=src, d=dst) if k else None


def last_reads():
    """{object: last read "YYYY-MM-DD HH:MM"}: object use (READ, USE_DAYS), the activity's reads and reads through a
    view, copies out of it and loads from a stage (Files COPY)."""
    def make():
        out = {}

        def put(o, v):
            v = str(v or "")[:16]
            if o and v > out.get(o, ""):
                out[o] = v
        for xs in obj_use.values():
            for x in xs:
                if x["ACTION"] == "READ":
                    put(x["OBJECT_NAME"], x.get("LAST_USED") or x["WEEK"])
        for x in acts + thru:
            if x["ACTION"] in ("READ", "BASE"):
                put(x["OBJECT_NAME"], x.get("LAST_USED") or x["DAY"])
        for o, ts in moved_to.items():
            for e in ts.values():
                put(o, e["last"])
        for x in file_rows:
            if x["SOURCE"] == "COPY" and x["ACTION"] not in FILE_BAD:
                put(x["OBJECT_NAME"], x.get("LAST_AT") or x["DAY"])
        return out
    return cached("last_reads", make)


def sens_reads():
    """{user: dict(last "YYYY-MM-DD HH:MM", objects)}: when each user last read a sensitive object, and how many they
    read (activity reads, reads through a view, object use reads): who did read, next to who can."""
    def make():
        sens, out = cached("sens", sensitive), {}
        rows = [x for x in acts + thru if x["ACTION"] in ("READ", "BASE")]
        rows += [x for xs in obj_use.values() for x in xs if x["ACTION"] in ("READ", "BASE")]
        for x in rows:
            if x["OBJECT_NAME"] in sens and x.get("USER_NAME"):
                r = out.setdefault(x["USER_NAME"], dict(last="", objects=set()))
                r["last"] = max(r["last"], str(x.get("LAST_USED") or x.get("DAY") or x.get("WEEK") or "")[:16])
                r["objects"].add(x["OBJECT_NAME"])
        return {u: dict(last=r["last"], objects=len(r["objects"])) for u, r in out.items()}
    return cached("sens_reads", make)


def used_objects():
    """Objects whose data someone uses, once per data set: read by anyone (people, procedures, tasks; object use,
    activity, through a view), or upstream of such an object (a view built on it, column lineage or a copy out of it,
    a stream on it). What is not in it was read by nobody in the windows read: the Waste and savings page."""
    def make():
        out = {x["OBJECT_NAME"] for xs in obj_use.values() for x in xs if x["ACTION"] == "READ"}
        out |= {x["OBJECT_NAME"] for x in acts if x["ACTION"] == "READ"} | {o for x in thru for o in (x["OBJECT_NAME"], x.get("SOURCE"))}
        todo = list(out)
        while todo:
            o = todo.pop()
            for u in (*deps.get(o, ()), *(x["SOURCE_NAME"] for x in lin_in.get(o, ())), *moved_from.get(o, ()), streams.get(o)):
                if u and u not in out:
                    out.add(u)
                    todo.append(u)
        out.discard(None)
        return out
    return cached("used_objects", make)


WRITE_KIND = {"EXTERNAL_TABLE_REFRESH": "refresh", "COPY": "load", "CREATE_TABLE_AS_SELECT": "create", "CREATE": "create",
              "CREATE_TABLE": "create", "INSERT": "write", "MERGE": "write", "UPDATE": "write", "DELETE": "write",
              "TRUNCATE_TABLE": "write"}  # statement type -> the Waste page's kind of work; other WRITE rows "other"
TOP = 5  # top warehouses, runs and sources per waste card


def waste():
    """Work spent on objects nobody uses (used_objects), from what is already read: no credits, so warehouse seconds
    of the writes (ACTIVITY SECONDS: a statement writing N objects counts N times) and bytes of the loads. Once per
    data set. dict(writes, copies, loads, apps); writes: objects (written, unread, gone: no longer in the inventory),
    seconds (all, unread, gone), kinds {kind: unread seconds}, warehouses / runs [(name, unread seconds)] top TOP, people
    (unread objects people wrote by hand), rows (each unread object: object, kind, seconds, queries, last, runs, gone),
    most seconds first."""
    def make():
        used, per, tot, written = used_objects(), {}, 0.0, 0
        wh, runs, kinds_ = Counter(), Counter(), Counter()
        for o, xs in writes_index().items():
            xs = [x for x in xs if x["ACTION"] == "WRITE" or x.get("QUERY_TYPE") in WRITE_KIND]  # data written, no DDL
            if not xs:
                continue
            s, written = sum(float(x.get("SECONDS") or 0) for x in xs), written + 1
            tot += s
            if o in used:
                continue
            r = per[o] = dict(object=o, type=kinds.get(o), gone=o not in kinds, seconds=s, last="", runs=set(), people=set(),
                              queries=sum(int(x["QUERIES"] or 0) for x in xs))
            for x in xs:
                sec = float(x.get("SECONDS") or 0)
                k = x.get("RUN_KIND") or "direct"
                run_ = x["USER_NAME"] if k == "direct" else x.get("RUN_BY") or k
                r["runs"].add(run_)
                if k == "direct" and not is_service(x["USER_NAME"]):
                    r["people"].add(x["USER_NAME"])
                r["last"] = max(r["last"], str(x.get("LAST_USED") or x["DAY"])[:16])
                wh[x.get("WAREHOUSE_NAME") or "?"] += sec
                runs[run_] += sec
                kinds_[WRITE_KIND.get(x.get("QUERY_TYPE"), "other")] += sec
        rows = sorted(per.values(), key=lambda r: (-r["seconds"], r["object"]))
        targets = set(moved_from)
        cold = sorted(t for t in targets if t not in used)
        fan = Counter(s for t in cold for s in moved_from[t])
        loads, cold_bytes, into = 0, 0, Counter()
        for x in file_rows:
            t = x.get("TARGET_NAME")
            if t and x["ACTION"] not in FILE_BAD:
                b = int(x.get("BYTES") or 0)
                loads += b
                if t not in used:
                    cold_bytes += b
                    into[t] += b
        opened = {x.get("APP") for x in acts if x.get("APP")}
        return dict(
            writes=dict(written=written, unread=len(rows), gone=sum(r["gone"] for r in rows), seconds=tot,
                        unread_seconds=sum(r["seconds"] for r in rows), gone_seconds=sum(r["seconds"] for r in rows if r["gone"]),
                        kinds=dict(kinds_),
                        warehouses=wh.most_common(TOP), warehouses_total=len(wh), runs=runs.most_common(TOP), runs_total=len(runs),
                        people=sum(bool(r["people"]) for r in rows),
                        rows=[r | dict(runs=sorted(r["runs"]), people=sorted(r["people"])) for r in rows]),
            copies=dict(targets=len(targets), unread=len(cold), sources=len(fan), fan=sum(n >= 3 for n in fan.values()),
                        rows=[dict(object=t, type=kinds.get(t), gone=t not in kinds, sources=sorted(moved_from[t]),
                                   last=max((e["last"] for e in moved_from[t].values()), default=""),
                                   queries=sum(e["queries"] for e in moved_from[t].values())) for t in cold]),
            loads=dict(bytes=loads, unread_bytes=cold_bytes, targets=len(into),
                       rows=[dict(object=t, bytes=b, type=kinds.get(t)) for t, b in into.most_common()]),
            apps=dict(total=len(app_runs), unused=sorted(set(app_runs) - opened)))
    return cached("waste", make)


def active(obj):
    """Whether obj was read in the last USE_DAYS days (last_reads): dict(state (active | inactive | unknown: no use
    read), last, text) for the lineage pill, column and filter."""
    last, months = last_reads().get(obj), round(USE_DAYS / 30)
    if last and (day(ref_time()) - day(last)).days <= USE_DAYS:
        return dict(state="active", last=last, text=f"active - last read {last[:10]}")
    if not last and not (use_state()[0] or act_state()[0]):
        return dict(state="unknown", last=None, text="use not read")
    return dict(state="inactive", last=last, text=f"not read in {months} months")


def files_index(recent=False):
    """{object: Files rows naming it}: its own (stage, external table, pipe), the loads into it (TARGET_NAME), a pipe's
    (VIA). recent: only the rows of the last PATTERN_DAYS days (file_patterns), indexed in the same pass."""
    def make():
        out, new, first = {}, {}, (day(ref_time()) - timedelta(days=PATTERN_DAYS)).isoformat()
        for x in file_rows:
            o, t, v = x["OBJECT_NAME"], x.get("TARGET_NAME"), x.get("VIA")
            fresh = str(x["DAY"])[:10] >= first
            for k in (o, t if t != o else None, v if v not in (o, t) else None):
                if k:
                    out.setdefault(k, []).append(x)
                    if fresh:
                        new.setdefault(k, []).append(x)
        return out, new
    return cached("files_index", make)[recent]


def writes_index():
    """{object: its ACTIVITY WRITE and DDL rows}."""
    def make():
        out = {}
        for x in acts:
            if x["ACTION"] in ("WRITE", "DDL"):
                out.setdefault(x["OBJECT_NAME"], []).append(x)
        return out
    return cached("writes_index", make)


def files_of(obj):
    """obj's Files rows (files_index), newest first: dict(day, object, kind, source, action, target, via, files, bytes,
    rows, last, hours {UTC hour: files}, danger (files that failed to arrive))."""
    def make():
        return [dict(day=str(x["DAY"])[:10], object=x["OBJECT_NAME"], kind=x.get("KIND"), source=x["SOURCE"],
                     action=x["ACTION"], target=x.get("TARGET_NAME"), via=x.get("VIA"), files=int(x.get("FILES") or 0),
                     bytes=int(x.get("BYTES") or 0), rows=None if x.get("ROWS_LOADED") is None else int(x["ROWS_LOADED"]),
                     last=str(x.get("LAST_AT") or "")[:16] or None,
                     hours={int(h): int(n) for h, n in (x.get("HOURS") or {}).items()}, danger=x["ACTION"] in FILE_BAD)
                for x in sorted(files_index().get(obj, []), key=lambda x: (str(x["DAY"])[:10], x["SOURCE"], x["ACTION"]),
                                reverse=True)]
    return cached(("files_of", obj), make)


def learn(days, label, unit):
    """The usual pattern of a daily series (days: {date: dict(n, bad, rows, hours (UTC hours with any))}), judged up to yesterday:
    cadence (hourly | daily | weekdays | irregular), the usual UTC hours and first hour, the usual count and rows a day;
    a strip of the last ACTIVITY_DAYS days (ok | off | missed | late | shifted | volume | failed) and the flags of the
    last RECENT days (missed, late, shifted, unusual volume, failures started / on). None under 3 days of data."""
    end = day(ref_time() - timedelta(hours=USAGE_LAG))  # a run soon after midnight: yesterday's last loads not in yet
    seen = sorted(d for d, v in days.items() if v["n"] and d < end)
    if len(seen) < 3:
        return None
    span = [seen[0] + timedelta(days=i) for i in range((end - seen[0]).days)]
    wk = all(d.weekday() < 5 for d in seen) and sum(d.weekday() >= 5 for d in span) >= 2
    cover = len(seen) / max(1, sum(not wk or d.weekday() < 5 for d in span))
    cadence = ("hourly" if statistics.median(len(days[d]["hours"]) for d in seen) >= 12 else "weekdays" if wk else "daily") \
        if cover >= 0.7 else "irregular"
    count = Counter(h for d in seen for h in days[d]["hours"])
    hours = sorted(h for h, n in count.items() if n >= len(seen) / 2)
    start = Counter(min(days[d]["hours"]) for d in seen if days[d]["hours"]).most_common(1)
    start = start[0][0] if start and start[0][1] >= len(seen) * 0.6 else None  # no steady first hour: lateness not judged
    n0 = statistics.median(days[d]["n"] for d in seen)
    r0 = statistics.median([days[d]["rows"] for d in seen if days[d]["rows"]] or [0])
    strip = []
    for d in span[-ACTIVITY_DAYS:]:
        v = days.get(d) or dict(n=0, bad=0, rows=0, hours={})
        lag = (min(v["hours"]) - start) % 24 if v["hours"] and start is not None and cadence != "hourly" else 0
        expected = cadence != "irregular" and (cadence != "weekdays" or d.weekday() < 5)
        st = ("failed" if v["bad"] else ("missed" if expected else "off") if not v["n"] else "late" if 2 <= lag <= 12
              else "shifted" if lag > 12 else "volume" if n0 >= 2 and not n0 / 2 <= v["n"] <= n0 * 2 else "ok")
        strip.append(dict(day=d.isoformat(), state=st, n=v["n"], bad=v["bad"], rows=v["rows"] or None,
                          first=min(v["hours"]) if v["hours"] else None))
    c = Counter(x["state"] for x in strip[-RECENT:])
    words = dict(missed="missed {} day", late="late {} day", shifted="earlier than usual {} day", volume="unusual volume {} day")
    flags = [dict(kind=k, n=c[k], text=w.format(c[k]) + "s" * (c[k] > 1)) for k, w in words.items() if c[k]]
    if c["failed"]:
        new = not any(x["state"] == "failed" for x in strip[:-RECENT])
        flags.append(dict(kind="failed", n=c["failed"],
                          text=f"failures {'started' if new else 'on'} {c['failed']} day" + "s" * (c["failed"] > 1)))
    when = cadence + (f" ~{start:02}:00 UTC" if start is not None and cadence in ("daily", "weekdays") else "")
    text = f"{when} · {n0:g} {unit}/day" + "".join(f" · {f['text']}" for f in flags)
    return dict(label=label, unit=unit, cadence=cadence, hours=hours, first_hour=start, per_day=n0, rows=r0 or None,
                days=len(seen), flags=flags, strip=strip, state="bad" if c["failed"] else "warn" if flags else "ok", text=text)


def file_patterns(obj):
    """The usual pattern (learn) of obj's files and loads: one per Files source naming it (files written to a stage,
    registered by an external table, loaded from a stage or into a table, piped), and for a table its writes (runs per
    day, ACTIVITY WRITE rows). A page signal, not a rule. Learnt over the last PATTERN_DAYS days."""
    def make():
        groups = {}
        for x in files_index(True).get(obj, []):  # the recent days only: a box costs the same with a year of Files rows
            side = "own" if x["OBJECT_NAME"] == obj else "into" if x.get("TARGET_NAME") == obj else "via"
            s = groups.setdefault((x["SOURCE"], side), {}).setdefault(str(x["DAY"])[:10], dict(n=0, bad=0, rows=0, hours=set()))
            ok = x["ACTION"] not in FILE_BAD
            s["n" if ok else "bad"] += int(x.get("FILES") or 0)
            if ok:
                s["rows"] += int(x.get("ROWS_LOADED") or 0)
                s["hours"].update(map(int, x.get("HOURS") or ()))  # learn reads only which hours had files
        names = dict(DIRECTORY="files written", REGISTRATION="files registered", COPY="files loaded", PIPE="files piped")
        out = [learn({date.fromisoformat(d): v for d, v in s.items()},
                     names.get(src, src.lower()) + dict(own="", into=" into it", via=" by the pipe")[side], "files")
               for (src, side), s in groups.items()]
        runs = {}
        for x in (x for x in writes_index().get(obj, []) if x["ACTION"] == "WRITE"):
            s = runs.setdefault(day(x["DAY"]), dict(n=0, bad=0, rows=0, hours=set()))
            s["n"] += int(x["QUERIES"] or 0)
            s["rows"] += int(x.get("ROWS_INSERTED") or 0) + int(x.get("ROWS_UPDATED") or 0)
            s["hours"].update(map(int, x.get("HOURS") or ()))
        out.append(learn(runs, "writes", "runs") if runs else None)
        return [x for x in out if x]
    return cached(("file_patterns", obj), make)


def pattern_pill(obj):
    """The worst of obj's file_patterns, for a pill on its lineage box: dict(state, text, label) or None."""
    ps = file_patterns(obj)
    if not ps:
        return None
    w = max(ps, key=lambda x: ("ok", "warn", "bad").index(x["state"]))
    return dict(state=w["state"], text=f"{w['label']}: {w['text']}", label=w["label"])


def load_alerts():
    """Loads and writes off their usual pattern in the last RECENT days (file_patterns flags), one row per object still
    in the inventory, its worst pattern: [dict(object, kind, state, label, text, flags {kind: days}, last)], failures
    first, then missed days, then the most days flagged. Home's "Loads to look at" and the Activity log's tab."""
    def make():
        order = ("failed", "missed", "late", "shifted", "volume")
        out = []
        fx, wx = files_index(True), writes_index()
        for o in {o for o in {*fx, *wx} & set(kinds) if is_data(kinds[o]) or kinds[o] in ("PIPE", "STAGE")}:
            if len({str(x["DAY"])[:10] for x in (*fx.get(o, ()), *wx.get(o, ()))}) < 3:  # learn needs 3 days: skip the walk
                continue
            ps = [p for p in file_patterns(o) if p["flags"]]
            if not ps:
                continue
            w = max(ps, key=lambda p: (p["state"] == "bad", sum(f["n"] for f in p["flags"])))
            out.append(dict(object=o, kind=kinds[o], state=w["state"], label=w["label"], text=w["text"],
                            flags={f["kind"]: f["n"] for f in w["flags"]},  # its own rows: last_loads builds every object's
                            last=max((str(x.get("LAST_AT") or x.get("LAST_USED") or x["DAY"])[:16] for x in (*fx.get(o, ()), *wx.get(o, ()))
                                      if x.get("ACTION") not in FILE_BAD), default=None)))
        return sorted(out, key=lambda r: (min(order.index(k) for k in r["flags"]), -sum(r["flags"].values()), r["object"]))
    return cached("load_alerts", make)


def session_sql(sid, last):
    """The read-only worksheet SQL listing one session's statements (a run's steps are not kept in the snapshot): sid,
    the newest LAST_SESSION_ID of a writer; last, its last run, the day before and after kept in the time filter.
    Only the name of a procedure a CALL ran is cut from the statement inside Snowflake; no query text comes back."""
    if not sid:
        return None
    d = day(last)
    return (f"-- The statements of session {int(sid)}, the newest run seen ({str(last)[:16]} UTC). Read-only;\n"
            "-- QUERY_HISTORY lags up to 45 minutes. procedure_called: the name a CALL ran, cut inside Snowflake.\n"
            "SELECT start_time, query_type, execution_status, query_id,\n"
            "       REGEXP_SUBSTR(query_text, 'call[[:space:]]+([^([:space:]]+)', 1, 1, 'ie', 1) AS procedure_called\n"
            "FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY\n"
            f"WHERE session_id = {int(sid)}\n"
            f"  AND start_time >= '{d - timedelta(days=1)} 00:00:00 +00:00'::TIMESTAMP_TZ\n"
            f"  AND start_time < '{d + timedelta(days=2)} 00:00:00 +00:00'::TIMESTAMP_TZ\n"
            "ORDER BY start_time;\n")


def changed_by(obj):
    """Activity > Changed by: who wrote or changed obj over ACTIVITY_DAYS, one entry per run-by (ACTIVITY RUN_KIND,
    RUN_BY: a procedure, a task, or direct), most queries first: dict(kind, name, task (the task that ran it), types
    [[statement, queries]], ops [[DDL operation, queries]], hours (usual UTC hours), queries, days, per_day, last, rows
    (inserted, updated, deleted), seconds, roles, warehouses, users (who called it), session (the newest
    LAST_SESSION_ID), session_sql). From ACCESS_HISTORY's OBJECTS_MODIFIED, never from text: a procedure only naming obj
    is no writer."""
    def make():
        by = {}
        for x in writes_index().get(obj, []):
            k = (x.get("RUN_KIND") or "direct", x.get("RUN_BY"))
            b = by.setdefault(k, dict(kind=k[0], name=k[1], task=x.get("RUN_TASK"), types=Counter(), ops=Counter(),
                                      hours=set(), days=set(), queries=0, rows=dict(inserted=0, updated=0, deleted=0),
                                      seconds=0.0, roles=set(), warehouses=set(), users=set(), last="", session=None))
            q, last = int(x["QUERIES"] or 0), str(x.get("LAST_USED") or x["DAY"])[:16]
            b["types"][x["QUERY_TYPE"] or "?"] += q
            if x.get("OPERATION"):
                b["ops"][x["OPERATION"]] += q
            b["hours"].update((str(x["DAY"])[:10], int(h)) for h in (x.get("HOURS") or {}))  # (day, hour): a day counts once
            b["days"].add(str(x["DAY"])[:10])
            b["queries"] += q
            for c in ("inserted", "updated", "deleted"):
                b["rows"][c] += int(x.get(f"ROWS_{c.upper()}") or 0)
            b["seconds"] += float(x.get("SECONDS") or 0)
            b["roles"].add(x["ROLE_NAME"] or "?")
            if x.get("WAREHOUSE_NAME"):
                b["warehouses"].add(x["WAREHOUSE_NAME"])
            b["users"].add(x["USER_NAME"])
            if last >= b["last"]:
                b["last"], b["session"] = last, x.get("LAST_SESSION_ID") or b["session"]
        out = []
        for b in sorted(by.values(), key=lambda b: (-b["queries"], b["kind"], b["name"] or "")):
            n = len(b["days"])
            out.append(b | dict(types=b["types"].most_common(), ops=b["ops"].most_common(), days=n,
                                hours=sorted(h for h, c in Counter(h for _, h in b["hours"]).items() if c >= n / 2), per_day=round(b["queries"] / n, 1),
                                seconds=round(b["seconds"], 1), roles=sorted(b["roles"]), warehouses=sorted(b["warehouses"]),
                                users=sorted(b["users"]), session_sql=session_sql(b["session"], b["last"])))
        return out
    return cached(("changed_by", obj), make)


def via_of(src, dst):
    """Who ran the copies src -> dst (copy_via): [dict(kind (procedure | task | direct), name, task, queries, days,
    per_day, last, rows (inserted and updated in dst by that run-by: changed_by))], procedures and tasks first."""
    if (src, dst) not in copy_via:
        return []
    rows = {}  # changed_by's inserted + updated per run-by, without building the whole card for every line
    for x in writes_index().get(dst, []):
        k = (x.get("RUN_KIND") or "direct", x.get("RUN_BY"))
        rows[k] = rows.get(k, 0) + int(x.get("ROWS_INSERTED") or 0) + int(x.get("ROWS_UPDATED") or 0)
    out = []
    for (k, n, t), v in (copy_via.get((src, dst)) or {}).items():
        out.append(dict(kind=k, name=n, task=t, queries=v["queries"], days=len(v["days"]),
                        per_day=round(v["queries"] / max(1, len(v["days"])), 1), last=v["last"], rows=rows.get((k, n))))
    return sorted(out, key=lambda x: (x["kind"] == "direct", x["name"] or ""))


def run_objects(name):
    """What a procedure or task ran on over ACTIVITY_DAYS (ACTIVITY rows whose RUN_BY or RUN_TASK is name, and the
    sources of its copies): [dict(object, action (READ | WRITE | DDL), types, queries, days, last)], writes first."""
    return cached(("run_objects", name), lambda: run_rows(name))


def run_rows(name):
    out = {}

    def put(o, act, t, q, d, last):
        r = out.setdefault((o, act), dict(object=o, action=act, types=set(), queries=0, days=set(), last=""))
        r["types"].add(t or "?")
        r["queries"] += q
        r["days"] |= d
        r["last"] = max(r["last"], last)
    for x in acts:
        if name in (x.get("RUN_BY"), x.get("RUN_TASK")):
            put(x["OBJECT_NAME"], x["ACTION"], x["QUERY_TYPE"], int(x["QUERIES"] or 0), {str(x["DAY"])[:10]},
                str(x.get("LAST_USED") or x["DAY"])[:16])
    for (s_, d_), vs in copy_via.items():
        for (k, n, t), v in vs.items():
            if name in (n, t):
                put(s_, "READ", "COPY", v["queries"], v["days"], v["last"])
    return sorted((r | dict(types=sorted(r["types"]), days=len(r["days"])) for r in out.values()),
                  key=lambda r: (r["action"] == "READ", r["object"]))


def file_commands(obj):
    """Activity > File commands on a stage (ACTIVITY FILE rows, QUERY_HISTORY): [dict(command (LIST, REMOVE, PUT, GET,
    UNLOAD), queries, days, last, users, roles, daily (ACTIVITY_DAYS, oldest first), danger (REMOVE deletes real
    files))], most queries first."""
    first, out = day(ref_time()) - timedelta(days=ACTIVITY_DAYS - 1), {}
    for x in file_cmds:
        if x["OBJECT_NAME"] != obj:
            continue
        c = str(x["QUERY_TYPE"] or "?").upper().removesuffix("_FILES")
        r = out.setdefault(c, dict(command=c, queries=0, days=set(), last="", users=set(), roles=set(),
                                   daily=[0] * ACTIVITY_DAYS, danger=c == "REMOVE"))
        q, i = int(x["QUERIES"] or 0), (day(x["DAY"]) - first).days
        r["queries"] += q
        r["days"].add(str(x["DAY"])[:10])
        r["last"] = max(r["last"], str(x.get("LAST_USED") or x["DAY"])[:16])
        r["users"].add(x["USER_NAME"])
        r["roles"].add(x["ROLE_NAME"] or "?")
        if 0 <= i < ACTIVITY_DAYS:
            r["daily"][i] += q
    return sorted((r | dict(days=len(r["days"]), users=sorted(r["users"]), roles=sorted(r["roles"])) for r in out.values()),
                  key=lambda r: -r["queries"])


AUDIT_DAYS = 30  # the audit SQL's window
FILE_TYPES = "'LIST_FILES', 'REMOVE_FILES', 'PUT_FILES', 'GET_FILES', 'UNLOAD'"


def audit_sql(obj, days=AUDIT_DAYS):
    """An object's audit SQL for a worksheet (An object > </>), for tables, external tables and stages: 0. what this
    role can see of the views the timeline reads; 1. the timeline, one row per UTC day and activity with first and last
    run, statement type, role, warehouse, rows and the last QUERY_ID: reads, writes and DDL (ACCESS_HISTORY, successful
    only), failed statements naming it (QUERY_HISTORY EXECUTION_STATUS, found with ILIKE on its name: the text is
    matched, never returned), file commands on a stage, loads (COPY_HISTORY) and an external table's file
    registrations; 2. the statements of the newest writer's session (session_sql). Read-only, no user names; the app
    never runs it."""
    k = kinds.get(obj) or ""
    if not (k.endswith("TABLE") or k == "STAGE"):
        return []
    db, _, nm = split_name(obj, k)
    stage, ext = k == "STAGE", k == "EXTERNAL TABLE"
    fcmd = ("""
    UNION ALL  -- file commands on the stage that succeeded (LIST, REMOVE: deletes files, PUT, GET, unload)
    SELECT Q.QUERY_ID, Q.START_TIME, 'FILE ' || Q.QUERY_TYPE
    FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY Q, P
    WHERE Q.START_TIME >= P.SINCE AND Q.QUERY_TYPE IN (""" + FILE_TYPES + """)
      AND UPPER(Q.EXECUTION_STATUS) = 'SUCCESS' AND Q.QUERY_TEXT ILIKE '%@%' || P.NAME || '%'""") if stage else ""
    where = ("C.STAGE_LOCATION ILIKE '%' || P.NAME || '%'" if stage
             else "C.TABLE_CATALOG_NAME || '.' || C.TABLE_SCHEMA_NAME || '.' || C.TABLE_NAME = P.OBJ")
    tail = (f"""
UNION ALL  -- file registrations (Snowflake keeps 30 days; nothing before the first refresh)
SELECT CONVERT_TIMEZONE('UTC', R.JOB_CREATED_TIME)::DATE, 'FILES ' || R.OPERATION_STATUS, NULL, NULL, NULL, COUNT(1),
       MIN(R.JOB_CREATED_TIME), MAX(R.JOB_CREATED_TIME), NULL, NULL, NULL, NULL
FROM TABLE({ident(db)}.INFORMATION_SCHEMA.EXTERNAL_TABLE_FILE_REGISTRATION_HISTORY(TABLE_NAME => '{quoted(obj)}',
     START_TIME => DATEADD(DAY, -{min(days, 30)}, CURRENT_TIMESTAMP()))) R
GROUP BY 1, 2""" if ext else f"""
UNION ALL  -- loads (COPY INTO and Snowpipe, failed ones too; COPY_HISTORY has no QUERY_ID; QUERIES counts files)
SELECT CONVERT_TIMEZONE('UTC', C.LAST_LOAD_TIME)::DATE, 'LOAD ' || UPPER(C.STATUS),
       IFF(C.PIPE_NAME IS NULL, 'COPY', 'PIPE ' || C.PIPE_NAME), NULL, NULL, COUNT(1), MIN(C.LAST_LOAD_TIME),
       MAX(C.LAST_LOAD_TIME), NULL, SUM(C.ROW_COUNT), NULL, NULL
FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY C, P
WHERE C.LAST_LOAD_TIME >= P.SINCE AND {where}
GROUP BY 1, 2, 3""")
    probe = """-- 0. What this role can see: rows of the last day in each view the timeline reads (an error or 0: not visible).
SELECT 'ACCESS_HISTORY' AS VIEW_NAME, COUNT(1) AS ROWS_LAST_DAY
FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY WHERE QUERY_START_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP())
UNION ALL
SELECT 'QUERY_HISTORY', COUNT(1) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY WHERE START_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP())
UNION ALL
SELECT 'COPY_HISTORY', COUNT(1) FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY WHERE LAST_LOAD_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP());
"""
    body = f"""-- 1. Timeline of {one_line(obj)}, the last {days} days: one row per UTC day and activity.
WITH P AS (SELECT '{quoted(obj)}' AS OBJ, '{quoted(nm or obj)}' AS NAME, DATEADD(DAY, -{days}, CURRENT_TIMESTAMP()) AS SINCE),
H AS (  -- reads, writes and DDL that succeeded (ACCESS_HISTORY lists no failed query)
    SELECT A.QUERY_ID, A.QUERY_START_TIME AS T, 'READ' AS ACTIVITY
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY A, P, LATERAL FLATTEN(A.DIRECT_OBJECTS_ACCESSED) O
    WHERE A.QUERY_START_TIME >= P.SINCE AND O.VALUE:"objectName"::STRING = P.OBJ
    UNION ALL
    SELECT A.QUERY_ID, A.QUERY_START_TIME, 'WRITE'
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY A, P, LATERAL FLATTEN(A.OBJECTS_MODIFIED) O
    WHERE A.QUERY_START_TIME >= P.SINCE AND O.VALUE:"objectName"::STRING = P.OBJ
    UNION ALL
    SELECT A.QUERY_ID, A.QUERY_START_TIME, 'DDL ' || COALESCE(A.OBJECT_MODIFIED_BY_DDL:"operationType"::STRING, '')
    FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY A, P
    WHERE A.QUERY_START_TIME >= P.SINCE AND A.OBJECT_MODIFIED_BY_DDL:"objectName"::STRING = P.OBJ{fcmd}),
F AS (  -- statements that failed and name it, found by its name in the text (a guess: the text is never returned)
    SELECT Q.QUERY_ID, Q.START_TIME AS T, 'FAILED' AS ACTIVITY
    FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY Q, P
    WHERE Q.START_TIME >= P.SINCE AND UPPER(Q.EXECUTION_STATUS) <> 'SUCCESS' AND Q.QUERY_TEXT ILIKE '%' || P.NAME || '%'),
X AS (SELECT QUERY_ID, T, ACTIVITY FROM H UNION ALL SELECT QUERY_ID, T, ACTIVITY FROM F)
SELECT CONVERT_TIMEZONE('UTC', X.T)::DATE AS DAY, X.ACTIVITY, Q.QUERY_TYPE, Q.ROLE_NAME, Q.WAREHOUSE_NAME,
       COUNT(DISTINCT X.QUERY_ID) AS QUERIES, MIN(X.T) AS FIRST_RUN, MAX(X.T) AS LAST_RUN, MAX_BY(X.QUERY_ID, X.T) AS LAST_QUERY_ID,
       SUM(Q.ROWS_INSERTED) AS ROWS_INSERTED, SUM(Q.ROWS_UPDATED) AS ROWS_UPDATED, SUM(Q.ROWS_DELETED) AS ROWS_DELETED
FROM X LEFT JOIN SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY Q
  ON Q.QUERY_ID = X.QUERY_ID AND Q.START_TIME >= DATEADD(DAY, -1, (SELECT SINCE FROM P))
GROUP BY 1, 2, 3, 4, 5{tail}
ORDER BY 1 DESC, 2;
"""
    out = [dict(title=f"Audit timeline of {obj}", sql=NEEDS + "\n" + probe + "\n" + body)]
    s = next((b for b in changed_by(obj) if b["session_sql"]), None)
    if s:
        who = f"{s['kind']} {s['name']}" if s["name"] else "a direct writer"
        out.append(dict(title=f"Statements of the newest session that changed {obj} ({who})", sql=s["session_sql"]))
    return out


def maybe_sens():
    """Untagged columns copied, at any step, from a sensitive column or into one (column lineage copies, each way
    walked on its own): {(object, column): dict(way (from | into), column (the sensitive DB.SCHEMA.OBJECT.COLUMN))}.
    No rule counts them; a tag makes them sensitive."""
    def fill():
        tagged = {(x["SOURCE_NAME"], x["SOURCE_COLUMN"]) for xs in lin_out.values() for x in xs
                  if sens_col(x["SOURCE_NAME"], x["SOURCE_COLUMN"])} | {
                 (x["OBJECT_NAME"], x["COLUMN_NAME"]) for xs in lin_in.values() for x in xs
                  if sens_col(x["OBJECT_NAME"], x["COLUMN_NAME"])}
        out = {}
        for way, hops, mine, them in (("from", lin_out, "SOURCE", "OBJECT"), ("into", lin_in, "OBJECT", "SOURCE")):
            origin, todo = {k: f"{k[0]}.{k[1]}" for k in tagged}, sorted(tagged)
            while todo:
                o, c = todo.pop()
                for x in hops.get(o, []):
                    k = (x[them + "_NAME"], x[them + "_COLUMN" if them == "SOURCE" else "COLUMN_NAME"])
                    if x[mine + "_COLUMN" if mine == "SOURCE" else "COLUMN_NAME"] == c and k[1] and k not in origin:
                        origin[k] = origin[(o, c)]  # origin: tagged or already reached (cycles)
                        out.setdefault(k, dict(way=way, column=origin[k]))
                        todo.append(k)
        return {k: v for k, v in sorted(out.items()) if not sens_col(*k)}
    return cached("maybe_sens", fill)


def sens_mark(obj, col):
    """"sensitive" (tagged), "maybe" (maybe_sens) or None for column col of obj."""
    return "sensitive" if sens_col(obj, col) else "maybe" if (obj, col) in maybe_sens() else None


def sens_col(obj, col):
    """Whether column col of obj is sensitive (a whole sensitive object: every column); col None: never."""
    return bool(col) and obj in sens and (not sensitive_cols(obj) or col in sensitive_cols(obj))


def column_lineage(obj):
    """obj's column lineage (LINEAGE rows), followed hop by hop to both ends: [dict(way (in: the column comes from the
    other, out: the other's comes from it), level (1: obj's own hop, 2: the next one, ...), start (obj's column the
    chain hangs off; None: read through obj), at (the object holding column), column (None: read through at), other,
    other_column, how (COPY | READ), last, sensitive (a column on either side is), marks (start, column, other:
    sens_mark), path (obj's column ... this hop's far end, in data-flow order))], into obj first, each chain in order.
    None when the data has no column lineage."""
    if (source.get("data") or {}).get("LINEAGE") is None:
        return None
    return cached(("column_lineage", obj), lambda: col_walk(obj))


def col_hops():
    """{(way, object): {column: its hops, latest first}, plus ALL: every hop of the object}: the LINEAGE rows indexed
    once per data set, so a walk reads one column's hops instead of sorting the object's every hop at each step."""
    def make():
        idx = {}
        for way, by in (("in", lin_in), ("out", lin_out)):
            for at, xs in by.items():
                d = idx[(way, at)] = {ALL: sorted(xs, key=lambda x: str(x["LAST_USED"] or ""), reverse=True)}
                for x in d[ALL]:
                    d.setdefault(x["COLUMN_NAME"] if way == "in" else x["SOURCE_COLUMN"], []).append(x)
        return idx
    return cached("col_hops", make)


ALL = object()  # col_hops' key for every hop of an object


def col_walk(obj):
    """column_lineage's walk (no cache)."""
    out, seen, idx = [], set(), col_hops()

    def walk(way, at, col, start, level, chain=()):  # col None: every hop of at (level 1), else only that column's hops
        hops = idx.get((way, at), {}).get(ALL if col is None else col, [])
        for x in hops:
            mine, them = ((x["COLUMN_NAME"], x["SOURCE_COLUMN"]) if way == "in" else (x["SOURCE_COLUMN"], x["COLUMN_NAME"]))
            other = x["SOURCE_NAME"] if way == "in" else x["OBJECT_NAME"]
            if (way, at, mine, other, them) in seen:  # seen: cycles, shared hops
                continue
            seen.add((way, at, mine, other, them))
            s = mine if level == 1 else start
            hop = (chain or (f"{at}.{mine}" if mine else at,)) + (f"{other}.{them}" if them else other,)
            out.append(dict(way=way, level=level, start=s, at=at, column=mine, other=other,
                            path=list(reversed(hop)) if way == "in" else list(hop),  # in data-flow order
                            other_column=them, how=x["HOW"], last=str(x["LAST_USED"] or "")[:16],
                            sensitive=sens_col(x["SOURCE_NAME"], x["SOURCE_COLUMN"]) or sens_col(x["OBJECT_NAME"], x["COLUMN_NAME"]),
                            marks=dict(start=sens_mark(obj, s), column=sens_mark(at, mine), other=sens_mark(other, them))))
            if them is not None:  # a read through a view names no view column to follow
                walk(way, other, them, mine if level == 1 else start, level + 1, hop)
    walk("in", obj, None, None, 1)
    walk("out", obj, None, None, 1)
    return out


def access_words(kind, held):
    """What the privileges held on an object of this type allow, in plain words ("" when none is held)."""
    by = {}
    for pv in sorted(held):
        by.setdefault(priv_class(pv, kind), []).append(pv)
    if not held:
        return ""
    if "OWNERSHIP" in held:
        return "Full control: owns it, so can use, change, drop and grant it"
    if kind == "STREAMLIT":
        return "View only: can open and run the app, not edit it" if "USAGE" in held else \
            f"Cannot open it: holds only {', '.join(sorted(held))}"
    does = f" ({', '.join(by['write'])})" if by.get("write") else ""
    if is_data(kind) and kind not in ("DATABASE", "SCHEMA") and (by.get("read") or does):
        text = "Read only" if not does else f"Read and change{does}" if by.get("read") else f"Change without reading{does}"
    elif kind in ("DATABASE", "SCHEMA"):
        new = [pv for pv in sorted(held) if pv.startswith("CREATE ")]
        text = "Can enter it" if "USAGE" in held else "Cannot enter it"
        if new:
            text += f", holds {', '.join(new[:3])}{' and more' if len(new) > 3 else ''}"
        text += "; what is inside needs its own grants"
        by["manage"] = [pv for pv in by.get("manage", []) if pv not in new]
    else:
        text = f"Can read it{f' and change it{does}' if does else ''}" if by.get("read") else f"Can change it{does}" if does \
            else "Can use it" if by.get("use") else "Cannot use it"
    return text + (f"; can manage it ({', '.join(by['manage'])})" if by.get("manage") else "")


def can_share(name, user, obj):
    """{privilege: role} name may grant on to others (WITH GRANT OPTION); ownership, which always may, left out."""
    rows = cached(("grant_option", obj), lambda: [
        (g["PRIVILEGE"], g["GRANTEE_ROLE"]) for g in source["data"]["GRANT"] if g["OBJECT_NAME"] == obj and g.get("GRANT_OPTION")
        and g["PRIVILEGE"] != "OWNERSHIP" and not g["IS_FUTURE"] and g["GRANTED_ON"] == kinds.get(obj)
        and (source["builtin"] or not builtin_grant(g))])
    mine = set(best_paths(name, user)) | (set() if user else {name})
    return {pv: r for pv, r in rows if r in mine}


def app_rights(app):
    """What viewers of a Streamlit app work with: dict(owner [roles], reads, changes [data objects the owner roles can
    read / change], used {READ|WRITE|DDL: queries naming the app}, users); None without an owner in this data."""
    owner = sorted(r for r, pv, _ in on.get(app, []) if pv == "OWNERSHIP")
    if not owner:
        return None

    def make():
        reads, changes, used, people = set(), set(), {}, set()
        for r in owner:
            for x in access_objects(grants(r, False)):
                if x["category"] == "data" and is_data(x["type"]) and x["level"] in LEVELS[1:]:
                    reads.add(x["object"])
                    if x["level"] in LEVELS[2:]:
                        changes.add(x["object"])
            if r in ADMIN:
                more = {o for o in admin_objects(r) if is_data(kinds.get(o, ""))}
                reads |= more
                changes |= more
        for x in acts:
            if x.get("APP") == app:
                used[x["ACTION"]] = used.get(x["ACTION"], 0) + int(x["QUERIES"] or 0)
                people.add(x["USER_NAME"])
        sens_ = sorted(o for o in reads if o in sens)  # the sensitive ones first: they are what viewers see
        return dict(owner=owner, reads=len(reads), changes=len(changes), used=used, users=len(people),
                    shows=sens_[:3] or sorted(reads)[:3], shows_sensitive=len(sens_))
    return cached(("app_rights", app), make)


def app_use(app, rows, first=None):
    """A Streamlit app's viewers: can (users who can open it, with the role holding USAGE), opened (people with
    activity() rows for it: queries, last, likely: no query names the app, see app_owner_run), never (can open it, did not in the window), saw (opened it and can't read
    some sensitive data its owner reads: those objects), runtime (the app's own runtime users, is_runtime: queries,
    last, roles, people: those who opened the app in the same UTC hour; first: the activity window's first day,
    which dh counts from)."""
    x = app_exposure(app) or dict(holders={}, exposed={})
    can = {u: r for r, us in x["holders"].items() for u in us}
    opened, runtime, at = {}, {}, {}  # at: user -> the (day, UTC hour)s of their rows for the app
    for r in rows:
        if first:
            at.setdefault(r["user"], set()).update((first + timedelta(days=i), h) for i, h, _ in r["dh"])
        if is_runtime(r["user"]):
            o = runtime.setdefault(r["user"], dict(queries=0, last="", roles=set(), people=set()))
            o["roles"].add(r["role"])
        else:
            o = opened.setdefault(r["user"], dict(queries=0, last="", likely=True))
            o["likely"] = o["likely"] and r["likely"]
        o["queries"] += r["queries"]
        o["last"] = max(o["last"], r["last"])
    for u in opened:  # who opened the app while its runtime ran: what else they ran does not count
        for ru in runtime:
            if at.get(u, set()) & at.get(ru, set()):
                runtime[ru]["people"].add(u)
    return dict(can=can, opened=opened, never=sorted(set(can) - set(opened)),
                saw={u: x["exposed"][u] for u in opened if u in x["exposed"]},
                runtime={u: dict(queries=o["queries"], last=o["last"], roles=sorted(o["roles"]), people=sorted(o["people"]))
                         for u, o in runtime.items()})


def role_people(r):
    """Users who reach role r, through the real links of an admin role too, once per data set."""
    return cached(("role_people", r), lambda: ups(r)[1] | {u for u, xs in admin_users().items()
                                                           if any(r in admin_below(x) for x in xs)})


def app_owners(app):
    """{owner role of a Streamlit app: the users who reach it}; empty for any other object."""
    return {r: role_people(r) for r, pv, _ in on.get(app, []) if pv == "OWNERSHIP"} if kinds.get(app) == "STREAMLIT" else {}


def app_owner_run(x, own):
    """Whether ACTIVITY row x is likely a query of the app with owner roles own (app_owners): it names no app and ran as
    an owner role its user does not reach. An owner's-rights procedure or another app of that role looks the same."""
    return x["ROLE_NAME"] in own and not x.get("APP") and x["USER_NAME"] not in own[x["ROLE_NAME"]]


def acts_of():
    """ACTIVITY rows by (True, user) and (False, role), once per data set: one person's use without a scan of all."""
    def make():
        out = {}
        for x in acts:
            out.setdefault((True, x["USER_NAME"]), []).append(x)
            if x["ROLE_NAME"]:
                out.setdefault((False, x["ROLE_NAME"]), []).append(x)
        return out
    return cached("acts_of", make)


def acts_in_db():
    """ACTIVITY rows by the database of their object or app (first name part), once per data set: who used an object
    without a scan of every row."""
    def make():
        out = {}
        for x in acts:
            for db in {(x["OBJECT_NAME"] or "").split(".")[0], (x.get("APP") or "").split(".")[0]} - {""}:
                out.setdefault(db, []).append(x)
        return out
    return cached("acts_in_db", make)


def used_rows(rows, obj, priv=None):
    """The ACTIVITY rows that used obj (a table, an app, or a database or schema: anything in it) in a way that needs
    priv (None = any): a read is no use of DELETE, an INSERT neither; a privilege no row can show gives none."""
    k = kinds.get(obj)
    seen = priv in (None, "USAGE")  # opening an app is USAGE on it, nothing more
    pre = obj + "." if k in ("DATABASE", "SCHEMA") else None
    own = app_owners(obj) if seen else {}
    want = {"READ", "WRITE", "DDL"} if seen else {"WRITE"} if priv in WRITE_PRIVS else \
        {"DDL"} if priv == "OWNERSHIP" or priv.startswith("CREATE ") else {"READ"} if priv in READ_PRIVS else set()
    skip = (WRITE_PRIVS | {"TRUNCATE_TABLE"}) - {priv, f"{priv}_TABLE"} if want == {"WRITE"} else ()
    for x in rows if want else ():
        o, app = x["OBJECT_NAME"], x.get("APP")
        hit = o == obj or (pre and o.startswith(pre)) or (seen and app and (app == obj or (pre and app.startswith(pre)))) \
            or (own and app_owner_run(x, own))
        if hit and x["ACTION"] in want and x["QUERY_TYPE"] not in skip:
            yield x


def used_anyway(name, user, obj, priv=None):
    """What name (a user or a role) did on obj, or in it, in the activity window, next to a No from the grants:
    [dict(app, role, how, queries, last, objects)], most first. how: app (the query names the Streamlit app) | role (a
    role name reaches now) | owner (a role it does not reach now: likely an app or owner's-rights code, or a role it
    held then)."""
    out = {}
    for x in used_rows(acts_of().get((user, name), []), obj, priv):
        use_add(out, (x.get("APP"), x["ROLE_NAME"]), x, not user)
    return use_list(out)


def used_by(obj, people):
    """Users not in people (those a grant reaches) who used obj, or something in it, in the activity window: used_anyway
    rows with user, one per user, app and role, most first. SYSTEM (tasks) is no user."""
    out = {}
    rows = acts if kinds.get(obj) == "STREAMLIT" else acts_in_db().get(obj.split(".")[0], [])  # an app's owner runs name other objects
    for x in used_rows((x for x in rows if x["USER_NAME"] not in people and x["USER_NAME"] != "SYSTEM"), obj):
        use_add(out, (x["USER_NAME"], x.get("APP"), x["ROLE_NAME"]), x)
    return use_list(out)


def use_add(out, key, x, held=False):
    """Add ACTIVITY row x to out[key]. held: the use is a role's own, so it holds the role."""
    app, r = x.get("APP"), x["ROLE_NAME"]
    g = out.get(key)
    if not g:
        how = "app" if app else "role" if held or (r and x["USER_NAME"] in role_people(r)) else "owner"
        g = out[key] = dict(user=x["USER_NAME"], app=app, role=r, how=how, queries=0, last="", objects=set())
    g["queries"] += int(x["QUERIES"] or 0)
    g["last"] = max(g["last"], str(x["LAST_USED"] or x["DAY"])[:16])
    g["objects"].add(x["OBJECT_NAME"])


def use_list(out):
    return [g | dict(objects=len(g["objects"])) for g in sorted(out.values(), key=lambda g: -g["queries"])]


def warehouse_use(wh):
    """Who ran queries on a warehouse (QUERY_HISTORY, as the snapshot read it: USAGE rows) and who can use it but did
    not: dict(used [dict(user, queries, last)], unused [users reaching USAGE or OPERATE on it])."""
    use = sorted((dict(user=u, queries=int(x["QUERIES"] or 0), last=str(x["LAST_USED"] or "")[:16]) for u, xs in used.items()
                  for x in xs if x["KIND"] == "WAREHOUSE" and x["NAME"] == wh), key=lambda r: -r["queries"])
    can = {x for r, pv, _ in on.get(wh, []) if pv in ("USAGE", "OPERATE", "OWNERSHIP") for (x, u) in up_rows(r) if u}
    return dict(used=use, unused=sorted(can - {r["user"] for r in use}))


def rule29():
    """Rule 29: a role holding USAGE on a Streamlit app lets people open it who cannot read the sensitive data its owner
    role reads (the app runs with the owner's rights). One finding per app and role holding the grant."""
    out = []
    for app in sorted(o for o, k in kinds.items() if k == "STREAMLIT"):
        x = app_exposure(app)
        if not x or not x["sensitive"]:
            continue
        for h, us in sorted(x["holders"].items()):
            hit = [u for u in us if u in x["exposed"]]
            if hit:
                objs = sorted({o for u in hit for o in x["exposed"][u]})
                out.append(find("29", h, f"opens {app}; its owner {', '.join(x['owner'])} reads sensitive "
                                + ", ".join(objs) + f"; {plural(len(hit), 'user')} can't read it themselves: "
                                + ", ".join(hit[:5]) + (" ..." if len(hit) > 5 else ""), [h, app], [holder_edge(h, "USAGE", app)]))
    return out


def mark_sensitive(obj):
    """Text to tag obj as sensitive yourself (the app never runs it): sql, tf, ticket. The tag is the first
    SENSITIVE_TAGS rule other than Snowflake's own categories, as tagged in this account (else <DB>.<SCHEMA>.NAME)."""
    rules = [(t, v) for t, v in tag_rules().items() if t not in ("PRIVACY_CATEGORY", "SEMANTIC_CATEGORY")]
    t, vals = rules[0] if rules else ("SENSITIVITY", {"CONFIDENTIAL"})
    value = sorted(vals)[0] if vals else "SENSITIVE"
    tag = next((x["TAG_NAME"] for x in tags if x["TAG_NAME"].split(".")[-1].upper() == t), f"<DB>.<SCHEMA>.{t}")
    k = kinds.get(obj, "TABLE")
    what = k if k in ("VIEW", "MATERIALIZED VIEW", "DYNAMIC TABLE", "EXTERNAL TABLE") else "TABLE"
    hcl = lambda n: ".".join(r'\"' + x + r'\"' for x in n.split("."))  # noqa: E731  "DB"."S"."T" in an HCL string
    sql = (f"-- Mark {obj} as sensitive: the app counts {t} = '{value}' as sensitive (SENSITIVE_TAGS)\n"
           f"ALTER {what} {obj} SET TAG {tag} = '{value}';\n\n"
           "-- Or let Snowflake classify its columns and set SEMANTIC_CATEGORY / PRIVACY_CATEGORY on them\n"
           "-- (needs the role that owns the schema):\n"
           f"-- CALL SYSTEM$CLASSIFY('{obj}', {{'auto_tag': true}});\n")
    tf = (f'resource "snowflake_tag_association" "sensitive_{re.sub(r"[^a-z0-9]+", "_", obj.lower())}" {{\n'
          f'  object_identifiers = ["{hcl(obj)}"]\n'
          f'  object_type        = "{what}"\n'
          f'  tag_id             = "{hcl(tag)}"\n'
          f'  tag_value          = "{value}"\n}}\n')
    ticket = (f"Request: mark {obj} as sensitive\nTag: {tag} = '{value}' on the {what.lower()}\n"
              "Reason: (fill in, e.g. holds personal or confidential data)\n")
    return dict(sql=sql, tf=tf, ticket=ticket, tag=tag, value=value)


def activity_sensitive(name, what, rows):
    """Sensitive data in the Activity tab. Per object used: sensitive (tags), sensitive columns, masked columns, row
    policies; per user and role used on it: the sensitive columns that role sees in clear and the rows it sees
    (data_view of the role used, from the policy text). Objects with nothing sensitive and no policy are left out."""
    out, views = [], {}
    for o in dict.fromkeys(r["object"] for r in rows):
        if o not in kinds or not is_data(kinds[o]):
            continue
        ps, sc = policies_of(o), sensitive_cols(o)
        if o not in sens and not ps["columns"] and not ps["rows"]:
            continue
        people = []
        for r in rows:
            if r["object"] != o or r["role"] == "–" or any(x["user"] == r["user"] and x["role"] == r["role"] for x in people):
                continue
            v = views.get((r["role"], o)) or views.setdefault((r["role"], o), data_view(r["role"], o, False))
            people.append(dict(user=r["user"], role=r["role"], read=v["can_read"],
                               clear=[c["column"] for c in v["columns"] if c["sensitive"] and c["state"] == "clear"],
                               masked=[c["column"] for c in v["columns"] if c["state"] == "masked"],
                               rows=v["rows"]["state"]))
        out.append(dict(object=o, sensitive=o in sens, columns=sc, whole=o in sens and not sc,
                        masking={c: [x["name"] for x in v] for c, v in ps["columns"].items()},
                        row_policies=[x["name"] for x in ps["rows"]], people=people))
    return out


def weeks_of(days):
    return -(-days // 7)


def used_on(names, days):
    """Object usage of these users in the last days: {object: dict(read, write, base (queries; base: read only through
    a view or a procedure), weeks (queries per week, oldest first), last, users)}. Whole ISO weeks, counted back from
    the snapshot's week."""
    n, w0, out = weeks_of(days), monday(ref_time()), {}
    for u in names:
        for x in obj_use.get(u, []):
            i = (w0 - monday(x["WEEK"])).days // 7
            if not 0 <= i < n:
                continue
            o = out.setdefault(x["OBJECT_NAME"], dict(read=0, write=0, base=0, weeks=[0] * n, last=None, users=set()))
            q = int(x["QUERIES"] or 0)
            o[{"WRITE": "write", "BASE": "base"}.get(x["ACTION"], "read")] += q
            o["weeks"][n - 1 - i] += q
            o["last"] = max(filter(None, (o["last"], when(x["LAST_USED"]))), default=None)
            o["users"].add(u)
    return out


def base_read():
    """Whether the object use read has BASE rows (tables read through a view or procedure); a snapshot made before
    that read has none, so its use is direct only."""
    return cached("base_read", lambda: any(x["ACTION"] == "BASE" for v in obj_use.values() for x in v))


def granted_used(name, user=True, days=90):
    """Screen 13: every table and view name reaches, at its granted step next to the step used in the last days (by
    name; for a role, by anyone who reaches it), weekly queries, last use and a suggestion: keep, trim (write or
    ownership never used), drop (not used at all) or check (the activity shows use these reads do not). changes: what_if() revokes of the unused privileges where they are
    granted (OWNERSHIP is transferred, not revoked: left out), so the change plan shows who else loses them."""
    rows, hold = grants(name, user), {}
    for r in rows:
        hold.setdefault((r["object"], r["privilege"]), set()).update(r["holders"])
    who = {name} if user else ups(name)[1]
    use, n, out, acted = used_on(who, days), weeks_of(days), [], {}
    for r in acts:
        if r["USER_NAME"] in who and r["ACTION"] != "DDL" and (day(ref_time()) - day(r["DAY"])).days <= days:
            v = acted.setdefault(r["OBJECT_NAME"], [0, 0, ""])
            v[r["ACTION"] == "WRITE"] += int(r["QUERIES"] or 0)
            v[2] = max(v[2], str(r["DAY"]))
    for x in access_objects(rows, user):
        if x["category"] != "data" or not x["level"] or not is_data(x["type"]):
            continue
        u = use.get(x["object"])
        # a role's people may write through another role: used "change" only where this grant lets them
        used = ("change" if u["write"] and LEVELS.index(x["level"]) >= LEVELS.index("change") else "read") if u else None
        through = bool(u) and not (u["read"] or u["write"])  # read only through a view or procedure: never trimmed
        unused = [p for p in x["privileges"] if level_of(p, x["type"]) and (
            used is None or p == "OWNERSHIP" or (p in WRITE_PRIVS and used == "read"))]
        cut = [p for p in unused if p != "OWNERSHIP"]
        if not who:  # an orphan role: no one to have used it, so no use says it can go (rule 13 covers it)
            kind, text, unused, cut = "none", "Nobody holds it", [], []
        elif through:
            kind, text, unused, cut = "keep", "Keep · used through a view or procedure", [], []
        elif used is None:
            kind, text = "drop", f"Remove all · not used in {days} days"
        elif cut:
            kind, text = "trim", f"Remove {', '.join(cut)} · never used" + " · ownership unused" * ("OWNERSHIP" in unused)
        elif unused:
            kind, text = "trim", f"Keep {'read' if used == 'read' else 'read + change'} · ownership unused"
        else:
            kind, text = "keep", "Keep"
        seen = acted.get(x["object"])  # the activity says otherwise: two sources disagree, so nothing is suggested
        if seen and cut and (used is None or (seen[1] and any(p in WRITE_PRIVS for p in cut))):
            q = seen[0] + seen[1] if used is None else seen[1]
            kind, unused, cut = "check", [], []
            text = f"Do not remove yet: Activity shows {q:,} {'query' if q == 1 else 'queries'}, the last on {seen[2][:10]}"
        out.append(dict(object=x["object"], type=x["type"], database=x["database"], schema=x["schema"],
                        sensitive=x["object"] in sens, level=x["level"], used=used, privileges=x["privileges"],
                        unused=unused, weeks=u["weeks"] if u else [0] * n, reads=u["read"] if u else 0,
                        writes=u["write"] if u else 0, last=str(u["last"])[:16] if u and u["last"] else seen[2][:16] if kind == "check" else None,
                        people=sorted(u["users"]) if u else [], holder=x["holder"], suggest=kind, text=text, through=through,
                        changes=[dict(op="revoke_priv", role=h, privilege=p, object=x["object"])
                                 for p in cut for h in sorted(hold.get((x["object"], p), ()))]))
    out.sort(key=lambda r: (("check", "drop", "trim", "keep", "none").index(r["suggest"]), not r["sensitive"], r["object"]))
    w0 = monday(ref_time())
    changes = [c for r in out for c in r["changes"]]
    counts = dict(objects=len(out), used=sum(bool(r["used"]) for r in out), drop=sum(r["suggest"] == "drop" for r in out),
                  trim=sum(r["suggest"] == "trim" for r in out), check=sum(r["suggest"] == "check" for r in out), keep=sum(r["suggest"] == "keep" for r in out),
                  write_unused=sum(r["used"] == "read" and any(p in WRITE_PRIVS for p in r["unused"]) for r in out),
                  changes=len(changes))
    return dict(days=days, weeks=[(w0 - timedelta(weeks=n - 1 - i)).isoformat() for i in range(n)], rows=out,
                counts=counts, changes=changes, people=len(who), base_read=base_read(),
                sql="\n".join(s["sql"] for s in changes_of(changes)[1] if s["sql"]))  # as What if writes it


# ---------- object activity (every object: last read and write) ----------

BUCKETS = ("30", "90", "180", "none", "nodata")  # last use: within 30 days, 31-90, 91-USE_DAYS, not in its history, no data
NO_USE = ("PROCEDURE", "FUNCTION", "TASK")  # no use of these in the snapshot: "no activity data", never "not used"
NO_USE_ROW = (0, 0, 0, 0)


def bucket(d):
    return "none" if d is None else "30" if d <= 30 else "90" if d <= 90 else "180" if d <= USE_DAYS else "none"


def object_activity():
    """Object activity page and Home card, once per data set, one pass over obj_use, acts and used: per table / view
    (any flavour), warehouse, Streamlit app and procedure / function / task (as "no activity data") a row tuple
    (object, type, last_read, last_write, days_since, bucket, new, use, history), use = per PERIODS window
    (read queries, write queries, readers, writers), history = days of use the type has (0: none readable).
    BASE counts as read (read through a view); a warehouse's use is its queries (QUERY_HISTORY, DAYS_USAGE days), an
    app's the queries it ran for its viewers (ACTIVITY_DAYS days): not used in that history is "nodata" (older use
    unknown), not "none". Windows count by LAST_USED days, like days_since and the bucket, so a row never contradicts
    itself. new: DDL on it in ACTIVITY_DAYS, so a fresh object does not pass for a dead one. Also counts per type and
    bucket, per window and pattern (tables only: a view is never written), and notes for what is not readable."""
    def make():
        today, w0, nw = day(ref_time()), monday(ref_time()), len(PERIODS)
        objs = {o: k for o, k in kinds.items() if is_data(k) or k in ("WAREHOUSE", "STREAMLIT") or k in NO_USE}
        ok_use, why_use = use_state()
        ok_act, why_act = act_state()
        ok_wh = (run.get("SOURCES") or {}).get("usage") != "UNAVAILABLE"
        win = lambda age: next((i for i, p in enumerate(PERIODS) if age <= p), nw)  # noqa: E731  first window holding a use that old
        acc, weeks = {o: [None, None] for o in objs}, {}  # object -> [read, write], each None or [newest week, last used, queries per window, user -> first window]

        def week(wk):  # (weeks back, window of every use in that week, or None when the week straddles a window's cut)
            m = monday(wk)
            a0, a1 = (today - m).days, (today - m).days - 6  # oldest and newest age a use in that week can have
            i, j = win(a0), win(max(a1, 0))
            return (w0 - m).days // 7, i if i == j else None

        def put(o, w, u, n, lu, c, q):
            r = acc[o]
            if r[w] is None:
                r[w] = [10 ** 9, None, [0] * nw, {}]
            s, lu = r[w], str(lu)[:16]
            if n < s[0] or n == s[0] and lu and (s[1] is None or lu > s[1]):
                s[0], s[1] = n, lu
            if c < nw:
                s[2][c] += q
                if s[3].get(u, nw) > c:
                    s[3][u] = c
        for u, xs in obj_use.items():
            for x in xs:  # put() inlined: this loop runs once per user, object, week and action (millions on a big account)
                r = acc.get(x["OBJECT_NAME"])
                if r is None:
                    continue
                wk = x["WEEK"]
                k = weeks.get(wk)
                if k is None:
                    k = weeks[wk] = week(wk)
                n, c, lu = k[0], k[1], x["LAST_USED"]
                if c is None:
                    c = win((today - day(lu or wk)).days)
                w = x["ACTION"] == "WRITE"
                s = r[w]
                if s is None:
                    s = r[w] = [10 ** 9, None, [0] * nw, {}]
                if n < s[0] or n == s[0] and lu and (s[1] is None or lu > s[1]):
                    s[0], s[1] = n, lu
                if c < nw:
                    s[2][c] += x["QUERIES"] or 0
                    m = s[3]
                    if m.get(u, nw) > c:
                        m[u] = c
        for u, xs in used.items():
            for x in xs:
                if x["KIND"] == "WAREHOUSE" and x["NAME"] in objs and x["LAST_USED"]:
                    t = day(x["LAST_USED"])
                    put(x["NAME"], 0, u, (w0 - monday(t)).days // 7, x["LAST_USED"], win((today - t).days), int(x["QUERIES"] or 0))
        new = set()
        for x in acts:
            if x["ACTION"] == "DDL":
                new.add(x["OBJECT_NAME"])
            if x.get("APP") in objs:
                t = day(x["DAY"])
                put(x["APP"], 0, x["USER_NAME"], (w0 - monday(t)).days // 7, x["LAST_USED"] or x["DAY"], win((today - t).days), int(x["QUERIES"] or 0))
        rows, idle = [], 0
        pats = {p: dict(read_only=0, write_only=0, both=0, none=0) for p in PERIODS}

        def cum(s):  # (queries, distinct users) per window, each window holding the shorter ones
            if not s:
                return ((0, 0),) * nw
            n = [0] * (nw + 1)
            for v in s[3].values():
                n[v] += 1
            return tuple(zip(itertools.accumulate(s[2]), itertools.accumulate(n[:nw])))
        none = (NO_USE_ROW,) * nw
        last = lambda s: str(s[1] or w0 - timedelta(weeks=s[0]))[:16] if s else ""  # noqa: E731
        hist = {"WAREHOUSE": DAYS_USAGE if ok_wh else 0, "STREAMLIT": ACTIVITY_DAYS if ok_act else 0} | dict.fromkeys(NO_USE, 0)
        per = {k: (hist.get(k, USE_DAYS if ok_use else 0), writable(k), dict.fromkeys(BUCKETS, 0)) for k in set(objs.values())}
        for o, k in objs.items():
            h, wr, t = per[k]
            r = acc[o]
            if r == [None, None]:  # most objects of a big account: no use at all
                b = "none" if h >= USE_DAYS else "nodata"
                rows.append((o, k, "", "", None, b, o in new, none, h))
                t[b] += 1
                idle += h > 0 and wr
                continue
            lr, lw = last(r[0]), last(r[1])
            d = (today - day(max(lr, lw))).days
            b = bucket(d) if h else "nodata"
            use = tuple((rq, wq, rs, ws) for (rq, rs), (wq, ws) in zip(cum(r[0]), cum(r[1])))
            rows.append((o, k, lr, lw, d, b, o in new, use, h))
            t[b] += 1
            if h and wr:
                for p, s in zip(PERIODS, use):
                    pats[p][pattern(s)] += 1
        types = {k: v[2] for k, v in per.items()}
        for p in PERIODS:
            pats[p]["none"] += idle
        notes = [x for x in (None if ok_use else why_use, None if ok_act else why_act,
                             None if ok_wh else (run.get("NOTES") or {}).get("usage") or "Query history is not readable.") if x]
        return dict(rows=rows, types=dict(sorted(types.items(), key=lambda t: -sum(t[1].values()))), patterns=pats,
                    new=len(new & set(objs)), notes=notes, base_read=base_read())
    return cached("object_activity", make)



def writable(k):
    """A table kind DML writes: views and external tables never are (no read / write pattern)."""
    return is_data(k) and "VIEW" not in k and "EXTERNAL" not in k


def pattern(s):
    """read_only | write_only | both | none of one window's (read queries, write queries, readers, writers)."""
    return ("both" if s[1] else "read_only") if s[0] else "write_only" if s[1] else "none"


# ---------- what changed (two snapshots) ----------

def state():
    """A copy of every lookup build() fills, for restore()."""
    g = globals()
    return {n: g[n] if n in REBOUND else g[n].copy() for n in STATE}


def restore(saved):
    g = globals()
    for n, v in saved.items():
        if n in REBOUND:
            g[n] = v
        else:
            g[n].clear()
            if isinstance(v, list):
                g[n].extend(v)
            else:
                g[n].update(v)


@contextmanager
def loaded(d, key=None):
    """The lookups of data set d inside the block; the loaded ones, with their cached results, are put back after.
    key: d's build key, so a set still kept built (the one a refresh replaced) is not built and checked again."""
    saved, was = state(), dict(built)  # the build below stores the loaded set in built: put built back too
    try:
        build(d, key, source.get("builtin", False))
        yield
    finally:
        restore(saved)
        built.clear()
        built.update(was)


def facts():
    """What a diff compares, once per data set: of {user: granted roles (PUBLIC too)}, kids {role: roles it holds},
    own {role: own_tables()} (a user's reach is its roles' reach: no (user, object) pair is built per user;
    fact_level() gives one), grants {(grantee, privilege, granted on, object): granted_by} (role links to admin
    roles left out, as build() does), user_roles {(role, user): granted_by}, findings {key: finding}, status {user:
    status}, sensitive objects, run, memo (side_below, side_on, side_tables results)."""
    def make():
        d = source["data"]
        gs = {(g["GRANTEE_ROLE"], g["PRIVILEGE"], g["GRANTED_ON"], g["OBJECT_NAME"]): g.get("GRANTED_BY") for g in d["GRANT"]
              if (source["builtin"] or not builtin_grant(g)) and not (g["GRANTED_ON"] in ROLE_ON and g["GRANTEE_ROLE"] in ADMIN)}
        return dict(of={u: tuple(sorted({s[-1] for s in starts(u, True)})) for u in users},
                    kids={r: tuple(xs) for r, xs in holds.items()}, own={h: t for h in granted if (t := own_tables(h))},
                    grants=gs, user_roles={(x["ROLE_NAME"], x["USER_NAME"]): x.get("GRANTED_BY") for x in d["USER_ROLE"]},
                    findings={(f["num"], f["grantee"], f["user"], f["detail"]): f for f in cached("findings", findings)},
                    status={u: status(u) for u in users}, sens=set(sens), run=dict(run), memo={})
    return cached("facts", make)


def side_reach(side, r):
    """table_reach(r) from facts() side (its lookups need not be loaded), once per side and role."""
    m = side["memo"]
    if r not in m:
        got = {}
        for h in side_below(side, (r,)):
            for o, (pk, adm) in side["own"].get(h, {}).items():
                e = got.get(o)
                got[o] = (pk, adm) if e is None else (pk_union(e[0], pk), e[1] or adm)
        m[r] = got
    return m[r]


def side_tables(side, r):
    """Tables and views role r reaches in facts() side (its lookups need not be loaded), once per side and role."""
    m = side["memo"]
    if ("tables", r) not in m:
        m[("tables", r)] = set().union(*(side["own"].get(h, {}).keys() for h in side_below(side, (r,))))
    return m[("tables", r)]


def side_on(side):
    """{table or view: roles holding a grant on it} of facts() side, once per side."""
    m = side["memo"]
    if ("on",) not in m:
        on_ = m[("on",)] = {}
        for h, objs in side["own"].items():
            for x in objs:
                on_.setdefault(x, []).append(h)
    return m[("on",)]


def side_below(side, rs):
    """Roles rs hold in facts() side, rs included, once per side and role tuple (users share them)."""
    m = side["memo"]
    if ("below", rs) not in m:
        seen = set(rs)
        todo = list(seen)
        while todo:
            todo = [x for h in todo for x in side["kids"].get(h, ()) if x not in seen and not seen.add(x)]
        m[("below", rs)] = seen
    return m[("below", rs)]


def fact_level(side, rs, o):
    """(level, privileges) on table or view o of a user holding roles rs (a tuple) in facts() side, as access_objects()
    gives them; level None when no data grant. Over o's few holders, not every table rs reaches: a diff asks this for
    millions of (user, object) pairs."""
    pk, adm, got = frozenset(), False, side_below(side, rs)
    for h in side_on(side).get(o, ()):
        if h in got:
            e = side["own"][h][o]
            pk, adm = pk_union(pk, e[0]), adm or e[1]
    return table_level(pk, adm)


def moved(a_, b_):
    """(user, object) pairs a_ gives a higher level than b_ (or b_ none), users in a_'s order, objects sorted."""
    return [(u, o) for u, objs, _ in moved_blocks(a_, b_) for o in objs]


def moved_blocks(a_, b_):
    """moved() without one pair per (user, object): [(user, objects, levels)], objects sorted and levels their a_
    level (LEVELS index, bytes), one list shared by the users with the same granted roles on both sides. Only roles
    whose own grants or held roles differ (dirty) change what the roles above them reach, and only on the objects they
    differ on: a user's shared roles are compared on those objects of the dirty roles they hold. A role only b_ grants
    cannot raise a_'s level (a level only grows with privileges); a_'s extra roles are compared on all they reach.
    Comparing more objects than that changes nothing: the levels decide."""
    rank = LEVELS.index
    dirty = {r for k in ("own", "kids") for r in a_[k].keys() | b_[k].keys() if a_[k].get(r) != b_[k].get(r)}
    delta, memo, objs_of, out = {}, {}, {}, []
    for d in dirty:  # the objects d reaches differently through its own grants or a role it holds on one side only
        x, y = a_["own"].get(d, {}), b_["own"].get(d, {})
        kx, ky = set(a_["kids"].get(d, ())), set(b_["kids"].get(d, ()))
        delta[d] = set().union({o for o in x.keys() | y.keys() if x.get(o) != y.get(o)},
                               *(side_tables(a_, k) for k in kx - ky), *(side_tables(b_, k) for k in ky - kx))
    for u, rs in a_["of"].items():
        k = (rs, b_["of"].get(u, ()))
        if k not in memo:
            had = set(k[1])
            both = tuple(r for r in rs if r in had)
            if both not in objs_of:
                ds = (side_below(a_, both) | side_below(b_, both)) & dirty
                objs_of[both] = set().union(*(delta[d] for d in ds))
            got = []
            for o in sorted(objs_of[both].union(*(side_tables(a_, r) for r in rs if r not in had))):
                lv = fact_level(a_, rs, o)[0]
                if lv and (not (was := fact_level(b_, k[1], o)[0]) or rank(lv) > rank(was)):
                    got.append((o, rank(lv)))
            memo[k] = ([o for o, _ in got], bytes(v for _, v in got)) if got else None
        if memo[k]:
            out.append((u, *memo[k]))
    return out


def table_reach(r):
    """Tables and views r reaches, once per data set: {object: (frozenset((privilege, type)), held by an admin role)}."""
    def make():
        got = {}
        for h in bfs([r]):
            c = own_tables(h)
            both = [(o, got[o]) for o in got.keys() & c.keys()]
            got.update(c)
            for o, (pk, adm) in both:
                got[o] = (pk_union(pk, c[o][0]), adm or c[o][1])
        return got
    return cached(("tables", r), make)


def own_tables(h):
    """h's own grants on tables and views: {object: (frozenset((privilege, type)), h is an admin role)}."""
    def make():
        out = {}
        for pv, k, o in granted.get(h, []):
            if is_data(k):
                out.setdefault(o, set()).add((pv, k))
        return {o: (pk_union(frozenset(pk)), h in ADMIN) for o, pk in out.items()}
    return cached(("own_tables", h), make)


@functools.cache  # one object per distinct privilege set: hashed once, merged once
def pk_union(pk, other=frozenset()):
    return pk | other


@functools.cache  # pure: a few distinct privilege sets on a whole account
def table_level(pk, admin):
    """(level, privileges) of a user's grants pk on a table or view, as access_objects() gives them; level None when
    no data grant (category data) is in pk. Shared between users: do not change the privilege list."""
    if not any(category(pv, k) == "data" for pv, k in pk):
        return None, []
    top, order = ladder_of(pk, "data", min(pk)[1], admin)
    return top, list(order)


VERB = {"names": "see", "read": "read", "change": "change", "own": "own", "admin": "reach as admin"}


def names_text(xs):
    xs = sorted(xs)
    return ", ".join(xs) if len(xs) <= 2 else f"{xs[0]}, {xs[1]} and {plural(len(xs) - 2, 'other')}"


def impact_text(us, objs, top, gain, sensitive):
    """'ANALYST_01, ANALYST_02 can now read SALES.MART.VW_CUSTOMER', from the users and objects whose access changed."""
    if not us:
        return ("Nobody gains new access: everyone it reaches had it another way" if gain else
                "Nobody loses access: they keep it another way")
    k = sum(o in sensitive for o in objs)
    what = next(iter(objs)) if len(objs) == 1 else f"{len(objs)} objects" + f" ({k} sensitive)" * bool(k)
    return f"{names_text(us)} {'can now' if gain else 'can no longer'} {VERB[top]} {what}"


def grant_events(keys, links, gain, blocks, fs, by):
    """One event per grant added (gain) or removed, on the lookups of the data set that has it: the users and objects
    whose access changed through it (of moved_blocks() blocks), the highest level among them (top) and the findings it
    started (gain) or ended (fs). links: keys are (role, user). blocks and fs are indexed once: a big change has
    thousands of events and millions of (user, object) pairs."""
    mine, fx_of, below_, out = {u: (objs, lvs) for u, objs, lvs in blocks}, {}, {}, []
    for i, f in enumerate(fs):
        for e in {f["edge"]} | {(e["grantee"], e["to"], e["priv"]) for e in f["edges"]}:
            fx_of.setdefault(e, []).append(i)

    def reach(role):  # every object granted to role or a role it holds
        if role not in below_:
            below_[role] = {x for r in bfs([role]) for _, _, x in granted.get(r, [])}
        return below_[role]

    def hits(us, objs):  # users, objects and highest level of the changed pairs of a user in us and an object in objs
        who, what, top = [], set(), -1
        for u in (us if len(us) < len(mine) else [u for u in mine if u in us]):
            if u not in mine:
                continue
            os_, lvs = mine[u]
            if len(objs) < len(os_):
                ix = [i for o in objs if (i := bisect.bisect_left(os_, o)) < len(os_) and os_[i] == o]
            else:
                ix = [i for i, o in enumerate(os_) if o in objs]
            if ix:
                who.append(u)
                what.update(os_[i] for i in ix)
                top = max(top, max(lvs[i] for i in ix))
        return who, what, LEVELS[top] if top >= 0 else "read"
    for key in keys:
        if links:
            role, u = key
            us, objs = {u}, reach(role)
            text = f"{u} was granted role {role}" if gain else f"Role {role} was revoked from {u}"
            edge, subj, who = (u, role, None), [role], [u]
            ends = ("user", role_kind(role))
        else:
            r, pv, on_, o = key
            link = on_ in ROLE_ON and pv == "USAGE"
            us = ups(r)[1]
            objs = reach(o) if link else {o}
            text = (f"{r} was granted role {o}" if link else f"{r} was granted {pv} on {o}") if gain else \
                (f"Role {o} was revoked from {r}" if link else f"{pv} on {o} was revoked from {r}")
            edge, subj, who = (r, o, None if link else pv), [r, o, *heapq.nsmallest(EVENT_NAMES, ups(r)[0])], []
            ends = (role_kind(r), role_kind(o) if link else "object")
        people, objects, top = hits(us, objs)
        out.append(dict(edge=edge, ends=ends, people=sorted(people), objects=objects, top=top, subjects=subj, users=who,
                        by=by.get(key), findings=[fs[i] for i in fx_of.get(edge, ())], text=text))
    return out


def event_counts(events):
    """Events per filter of What changed: all, gain, lose, risk (a new finding on it), sensitive."""
    return dict(all=len(events), gain=sum(e["kind"] == "gain" for e in events), lose=sum(e["kind"] == "lose" for e in events),
                risk=sum(any(not f["fixed"] for f in e["findings"]) for e in events),
                sensitive=sum(e["sensitive"] for e in events))


SENS_RULES = {"6", "7", "10", "11", "15", "22", "30"}  # rules about sensitive data
EVENT_NAMES = 200  # people and objects a What changed event lists: one grant on a big account reaches every user


def side_objects(side):
    """Objects of side's grants; a table or view reached is one too (table_reach() reads grants)."""
    return {k[3] for k in side["grants"] if k[2] not in ROLE_ON}


def diff(prev, kept=None, key=None, pairs=True):
    """Screen 14: what changed from data set prev to the loaded one. events [dict(id, kind gain | lose | user | risk |
    fixed, text, impact, by (GRANTED_BY, when known), edge (gain / lose: the grant as source, target, their kinds,
    privilege None for a role link, added), sensitive, findings [dict(num, severity, title, fixed)], link
    (page, params), subjects (every node it is about: uid() for users, so a user and a same-named role never match),
    people, objects)], counts per filter, new / fixed / high
    findings, severity (new and fixed findings per severity), gained and lost (user, object) pairs, people who gained a sensitive object, and the two run times. kept: prev's findings, when kept from its own load; key: prev's build key (see loaded);
    pairs=False: gained and lost None (millions on a big change). An event names its first EVENT_NAMES people and
    objects; its impact counts them all."""
    now = facts()
    with loaded(prev, key):
        if kept is not None:  # prev's findings from when it was the loaded data set: not checked again
            memo.setdefault("findings", kept)
        old = facts()
        gained, lost = moved_blocks(now, old), moved_blocks(old, now)
        n3, o3 = {k[:3] for k in now["findings"]}, {k[:3] for k in old["findings"]}  # same rule, grantee: same finding
        fixed = [f for k, f in old["findings"].items() if k not in now["findings"] and k[:3] not in n3]
        new = [f for k, f in now["findings"].items() if k not in old["findings"] and k[:3] not in o3]
        removed = grant_events([k for k in old["grants"] if k not in now["grants"]], False, False, lost, fixed, old["grants"])
        removed += grant_events([k for k in old["user_roles"] if k not in now["user_roles"]], True, False, lost, fixed,
                                old["user_roles"])
    added = grant_events([k for k in now["grants"] if k not in old["grants"]], False, True, gained, new, now["grants"])
    added += grant_events([k for k in now["user_roles"] if k not in old["user_roles"]], True, True, gained, new,
                          now["user_roles"])

    def chip(f, gain):
        return dict(num=f["num"], severity=sev_of(f), title=RULES[f["num"]][0], fixed=not gain)

    events, told = [], set()
    for gain, xs in ((True, added), (False, removed)):
        side = now if gain else old
        objs_of = side_objects(side) if xs else set()  # once per side, not per event
        for x in xs:
            told.update(id(f) for f in x["findings"])
            target, ppl = x["edge"][1], x["people"][:EVENT_NAMES]
            objs = sorted(x["objects"]) if len(x["objects"]) <= EVENT_NAMES else heapq.nsmallest(EVENT_NAMES, x["objects"])
            (src, tgt, pv), (sk, tk) = x["edge"], x["ends"]
            events.append(dict(kind="gain" if gain else "lose", text=x["text"], by=x["by"],
                               edge=dict(source=src, source_kind=sk, target=tgt, target_kind=tk, privilege=pv, added=gain),
                               impact=impact_text(x["people"], x["objects"], x["top"], gain, side["sens"]),
                               sensitive=target in side["sens"] or not side["sens"].isdisjoint(x["objects"]),
                               findings=list({f["num"]: chip(f, gain) for f in x["findings"]}.values()),
                               link=dict(page="object", params=dict(name=target)) if target in objs_of else
                               dict(page="access", params=dict(role=target)),
                               subjects=sorted(set(x["subjects"]) | {uid(u, True) for u in x["users"] + ppl} | set(objs)),
                               people=ppl, objects=objs, capped=len(x["people"]) > EVENT_NAMES or len(x["objects"]) > EVENT_NAMES))
    for u in sorted(set(now["status"]) | set(old["status"])):
        was, st = old["status"].get(u), now["status"].get(u)
        if was == st:
            continue
        rs = now["of"].get(u, ())
        reads = sorted(o for o in now["sens"] if fact_level(now, rs, o)[0])
        text = (f"New user {u}" if was is None else f"User {u} is gone" if st is None else
                f"{u} became dormant (no login for {DORMANT_DAYS} days)" if st == "dormant" else
                f"{u} was disabled" if st == "disabled" else f"{u} is {st} now (was {was})")
        events.append(dict(kind="user", text=text, by=None, sensitive=bool(reads), findings=[], people=[u], objects=reads,
                           impact=f"Still reads {plural(len(reads), 'sensitive object')}" if reads and st != "active" else "",
                           link=dict(page="access", params=dict(user=u)), subjects=[uid(u, True)] + reads))
    for gain, fs in ((True, new), (False, fixed)):
        side = now if gain else old
        for f in fs:
            if id(f) in told:
                continue
            ps = [p for p in f.get("paths") or [f["path"]] if p]
            objs = sorted({n for p in ps for n in p if n in side["sens"]})
            events.append(dict(kind="risk" if gain else "fixed", by=None, sensitive=bool(objs) or f["num"] in SENS_RULES,
                               impact=f["detail"],
                               text=f"{'New' if gain else 'Fixed'} {sev_of(f).lower()} finding · "
                                    f"#{f['num']} {RULES[f['num']][0]}: {f['grantee']}",
                               findings=[chip(f, gain)], people=[f["grantee"]] if f["user"] else [], objects=objs,
                               link=dict(page="rules", params=dict(rule=f["num"])),
                               subjects=sorted({uid(f["grantee"], f["user"])}
                                               | {n for p in ps for n in (p[1:] if f["user"] and p[0] == f["grantee"] else p)})))
    order = ("risk", "gain", "lose", "user", "fixed")
    events.sort(key=lambda e: (order.index(e["kind"]), not e["findings"], -len(e["people"]), e["text"]))
    for i, e in enumerate(events):
        e["id"] = str(i)
    sev = lambda fs: {v: sum(sev_of(f) == v for f in fs) for v in SEV_ORDER}
    now["memo"].clear()  # the walks of every role and object looked at: not kept with the loaded data set
    return dict(events=events, counts=event_counts(events), new=len(new), fixed=len(fixed),
                severity=dict(new=sev(new), fixed=sev(fixed)),
                high=sum(sev_of(f) in ("Critical", "High") for f in new),
                gained=[(u, o) for u, objs, _ in gained for o in objs] if pairs else None,
                lost=[(u, o) for u, objs, _ in lost for o in objs] if pairs else None,
                sens_gained=sorted({u for u, objs, _ in gained if not now["sens"].isdisjoint(objs)}),
                runs=dict(before=str(old["run"].get("FINISHED_AT"))[:16], now=str(now["run"].get("FINISHED_AT"))[:16]))


# ---------- rules ----------

def plural(n, word):
    return f"{n} {word}{'s' * (n != 1)}"


def fix_changes(edges):
    """what_if() changes that remove these grant edges (a finding's fix, for the change plan), each once."""
    out = []
    for e in edges:
        c = (dict(op="revoke_priv", role=e["grantee"], privilege=e["priv"], object=e["to"]) if e["priv"] else
             dict(op="revoke_role_from_user", role=e["to"], user=e["grantee"]) if e["user"] else
             dict(op="revoke_role_from_role", role=e["to"], grantee=e["grantee"]))
        if c not in out:
            out.append(c)
    return out


def finding_objects(f):
    """Objects a rule_rows() finding is about: what its fix revokes on, the object itself, or where its paths end."""
    xs = [e["to"] for e in f["edges"] if e["priv"]] + [f["grantee"]] * (f["kind"] == "object")
    return list(dict.fromkeys(xs + [p[-1] for p in f["paths"] if p and p[-1] in kinds]))


def rule_rows():
    """Rule checks page. Row: rule ("1 ..."), num, title, why, severity (SEVERITY), grantee, kind, detail, path,
    paths, iac, sql (fix texts, "" when no SQL fits), affects (users who lose something when the fix is applied, net of
    their other paths; None when the fix revokes nothing), losers (those users), impact (affects as text: "3 users lose it", "5 readers
    exposed", "—"), same_fix (rule label of an earlier finding with the same fix), edges (grant edges the fix removes),
    edge ((from, to, privilege) the finding applies to, privilege None for a role link; None for an object finding)."""
    out, seen = [], {}
    fs = cached("findings", findings)
    if HIERARCHY_ON:
        lose_all([e for f in fs for e in f["edges"]])
    for f in fs:
        iac, sql = f.get("fix") or fix_text(f["edges"])
        n, t = f["num"], RULES[f["num"]][0]
        affects, impact, who = f.get("affects"), f.get("impact"), []
        if f["edges"] and HIERARCHY_ON:  # who loses access: a walk per user (HIERARCHY=0: not counted)
            who = sorted(set().union(*(lose(e) for e in f["edges"])))
            affects = len(who)
            impact = plural(affects, "user") + " lose" + "s" * (affects == 1) + " access"
        out.append(dict(rule=f"{n} {t}", num=n, title=t, why=RULES[n][1], severity=sev_of(f), edge=f["edge"],
                        grantee=f["grantee"], kind="user" if f["user"] else role_kind(f["grantee"]), detail=f["detail"], path=f["path"],
                        paths=f.get("paths", [f["path"]]), edges=f["edges"], iac=iac, sql=sql, affects=affects, losers=who,
                        impact=impact or "—", same_fix=seen.get(sql, "") if sql else ""))
        if sql:
            seen.setdefault(sql, f"Rule {n}")
    return out


def checks():
    """Rules broken by the grants: rows (num, title, grantee, detail, path)."""
    return [(f["num"], RULES[f["num"]][0], f["grantee"], f["detail"], f["path"]) for f in findings()]


def find(num, grantee, detail, path, edges=(), edge=None, user=False, critical=False, low=False, **kw):
    """A finding; user: the grantee is a user (not a role of the same name); edge (from, to, privilege or None for a
    role link): the graph edge it applies to, by default the first grant edge of the fix, else the last link of path
    when that is a role link (an edge into an object needs its privilege); critical: Critical, low: Low, not the
    rule's severity (CRITICAL_WHEN, LOW_WHEN)."""
    uniq = [dict(t) for t in dict.fromkeys(tuple(e.items()) for e in edges)]
    if edge is None and uniq:
        edge = (uniq[0]["grantee"], uniq[0]["to"], uniq[0]["priv"])
    elif edge is None and len(path) > 1 and role_kind(path[-1]) != "object":
        edge = (path[-2], path[-1], None)
    return dict(num=num, grantee=grantee, detail=detail, path=path, edges=uniq, edge=edge, user=user,
                severity="Critical" if critical else "Low" if low else SEVERITY.get(num, "Low"), **kw)


def is_build(r):
    return any(fnmatch.fnmatch(r, b) for b in BUILD)


def own_use(x):
    """x's own grants on data objects: {object: {read, write, own}}, once per data set."""
    def make():
        out = {}
        for pv, k, o in granted.get(x, []):
            c = priv_class(pv, k)
            if c in ("read", "write", "own") and is_data(k):
                out.setdefault(o, set()).add(c)
        return out
    return cached(("own", x), make)


def data_use(r):
    """What r reaches: ({role: shortest path r->...->role}, {data object: {read, write, own}})."""
    def make():
        best, cls = bfs([r]), {}
        for x in best:
            for o, c in own_use(x).items():
                cls.setdefault(o, set()).update(c)
        return best, cls
    return cached(("use", r), make)


def effective(r):
    """r's privileges, inherited included: [(privilege, type, object, path r->...->holder)]."""
    return [(pv, k, o, p) for x, p in data_use(r)[0].items() for pv, k, o in granted.get(x, [])]


def readonly_writes(role=None, only=None):
    """Rule 17, read-only roles that can write (role=None: every role but admin and BUILD roles).
    name heuristic: READ_ROLE_PATTERNS -> any write/own privilege; _EXECUTE -> write/own; _WRITE -> OWNERSHIP.
    behaviour heuristic: share of data objects it can only read >= READ_SHARE over >= READ_MIN_OBJECTS objects,
    but it writes/owns some. Row per (role, object): role, object, privileges, holder, path (role->...->holder->object),
    via {privilege: path role->...->holder}, inherited (holder is another role), how (name | behaviour | both),
    read_only, objects (counts for behaviour)."""
    out, shares = [], read_shares() if role is None and only is None else None  # what_if: a few roles, no DuckDB
    for r in [role] if role else roles:
        if r in ADMIN or r == "PUBLIC" or is_build(r) or not inside(only, r, "17"):
            continue
        bad = {"own"} if r.upper().endswith("_WRITE") else \
            {"write", "own"} if READ_ROLE_PATTERNS.search(r) or r.upper().endswith("_EXECUTE") else set()
        n, ro_n, st, ow, _ = (shares or {}).get(r, (0, 0, 0, 0, 0))
        hit = (ow if bad == {"own"} else st) if bad else 0  # objects the name heuristic can flag
        if shares is not None and not hit and not (n >= READ_MIN_OBJECTS and st and ro_n / n >= READ_SHARE):
            continue  # neither heuristic can flag it: no walk
        cls = data_use(r)[1]
        ro = [o for o, c in cls.items() if c == {"read"}]
        stray = {o for o, c in cls.items() if c & {"write", "own"}}
        beh = len(cls) >= READ_MIN_OBJECTS and stray and len(ro) / len(cls) >= READ_SHARE
        if not (bad or beh):
            continue
        eff = effective(r)
        by_name = {(pv, o): p for pv, k, o, p in eff if priv_class(pv, k) in bad}
        by_beh = {(pv, o): p for pv, k, o, p in eff if beh and o in stray and priv_class(pv, k) in ("write", "own")}
        per = {}
        for (pv, o), p in (by_name | by_beh).items():
            per.setdefault(o, []).append((pv, p))
        for o, v in sorted(per.items()):
            p = min((p for _, p in v), key=len)
            n, b = any((pv, o) in by_name for pv, _ in v), any((pv, o) in by_beh for pv, _ in v)
            out.append(dict(role=r, object=o, privileges=sorted({pv for pv, _ in v}), holder=p[-1], path=p + [o],
                            via=dict(sorted(v)), inherited=p[-1] != r, how="both" if n and b else "name" if n else
                            "behaviour", read_only=len(ro), objects=len(cls)))
    return out


SCOPED = {"3", "5", "7", "10", "11", "14", "17", "23"}  # rules whose findings(only) check only the names in only
GROW = {"14", "17", "23"}  # of those, the ones a removed grant can start (a longer shortest chain, a higher read share)


def inside(only, name, num):
    """findings(only): rule num checks name (only=None: everyone)."""
    return only is None or name in only.get(num, ())


def rules_model(only=None):
    """Rules 1-4, 13, 14: the layered role model."""
    out = []
    for role, user in user_grants:
        if role_kind(role) == "technical":
            out.append(find("1", user, role, [user, role], [role_edge(user, role, True)], user=True))
    for child, parent in role_grants:  # kinds, not prefixes: a database role DB.ROLE may start like one
        if role_kind(child) == "technical" and role_kind(parent) == "group":
            out.append(find("1", parent, child, [parent, child], [role_edge(parent, child)]))
    for r, pv, k, o in privs:
        if role_kind(r) == "functional":
            out.append(find("2", r, f"{pv} on ACCOUNT" if k == "ACCOUNT" else f"{pv} on {k} {o}", [r, o],
                            [priv_edge(r, pv, k, o)]))
    # rule 3 without parsing DB/schema from names: a consumer holds a technical ..._READ role directly and also through
    # another role it holds (READ inside WRITE); technical-to-technical links are the model's own, so not checked
    consumers = [(g, h, True) for g, h in roles_of.items()] + [(g, h, False) for g, h in holds.items()
                                                               if role_kind(g) != "technical"]
    # one finding per (consumer, held role, READ role), shortest path
    for g, direct, u in consumers if HIERARCHY_ON else ():
        for d in direct if inside(only, g, "3") else ():
            best = below(d)
            for t in dict.fromkeys(direct):
                p = best.get(t)
                if t != d and p and role_kind(t) == "technical" and t.endswith("_READ"):
                    out.append(find("3", g, t, [g] + p, [role_edge(g, t, u)], paths=[[g, t], [g] + p], user=u))
    for r in roles:
        if role_kind(r) == "technical" and r.endswith("_OWNER"):
            for g in users_of.get(r, []):
                out.append(find("4", g, r, [g, r], [role_edge(g, r, True)], user=True))
            for g in held_by.get(r, []):
                if role_kind(g) != "technical" and not is_build(g):
                    out.append(find("4", g, r, [g, r], [role_edge(g, r)]))
    for r in roles:  # 13; technical roles without holders are the model's unused capability roles, by design
        if (role_kind(r) in ("functional", "group") and r != "PUBLIC" and not is_builtin(r) and not users_of.get(r)
                and not held_by.get(r)):
            kids = sorted(holds.get(r, []))
            out.append(find("13", r, f"holds {plural(len(kids), 'role')}" + (f": {', '.join(kids)}" if kids else "")
                            + f"; {plural(len(granted.get(r, [])), 'privilege')} of its own", [r],
                            fix=(f"Remove in the infrastructure-as-code repo: role {r}", f"DROP ROLE {sql_name(r)};")))
    # 14: per role granted to users, the deepest grant
    for r in sorted(x for x in users_of if HIERARCHY_ON and inside(only, x, "14")):
        deep = None  # the first grant of the longest chain, a data object first; shorter chains can't win
        for x, p in sorted(below(r).items(), key=lambda t: -len(t[1])):
            if deep and len(p) < deep[0]:
                break
            for pv, k, o in granted.get(x, []):
                if deep is None or (len(p), is_data(k)) > (deep[0], deep[4]):
                    deep = (len(p), pv, o, p, is_data(k))
        if deep and deep[0] > MAX_DEPTH_RULE:
            out.append(find("14", r, f"{deep[0]} roles deep to {deep[1]} on {deep[2]}; held by "
                                     f"{len(users_of[r])} users", deep[3] + [deep[2]], edge=(deep[3][-1], deep[2], deep[1]),
                            fix=("Shorten the chain in the infrastructure-as-code repo", "")))
    return out


def rules_admin(only=None):
    """Rules 5, 9, 12: admin roles, PUBLIC, admin default roles."""
    out = []
    # reach only: skips the path walk for everyone else
    near = set().union(*(ups(r)[1] for r in ADMIN if r in roles)) if HIERARCHY_ON else set()
    for u in users:  # 5: one finding per (person, admin role), shortest path; one below another admin role is not
        if u in near and not is_service(u) and inside(only, u, "5"):
            for r, ps in group((p[-1], p) for p in admin_paths(u, user=True)).items():
                p = ps[0]
                if not ADMIN & set(p[1:-1]):
                    out.append(find("5", u, r, p, [role_edge(p[-2], p[-1], len(p) == 2)], paths=ps, user=True,
                                    critical=is_disabled(u) or is_dormant(u)))
    for r, pv, k, o in privs:
        if r == "PUBLIC" and not (k == "ACCOUNT" and pv in DEFAULT_PUBLIC) and not is_builtin(o):
            out.append(find("9", r, f"{pv} on {k} {o}", [r, o], [priv_edge(r, pv, k, o)],
                            critical=k == "ACCOUNT" and pv in ADMIN_LEVEL))
    for child, parent in role_grants:
        if parent == "PUBLIC" and not is_builtin(child) and child != "SNOWFLAKE_LEARNING_ROLE":  # a Snowflake default
            out.append(find("9", parent, f"role {child}", [parent, child], [role_edge(parent, child)]))
    for u in users:
        dr = (profile.get(u) or {}).get("DEFAULT_ROLE")
        if dr in ADMIN:
            out.append(find("12", u, f"default role {dr}", [u, dr], user=True, affects=1, impact="1 user", fix=(f"Change in the infrastructure-as-code repo: default role of "
                                                          f"user {u}", f"ALTER USER {sql_name(u)} SET DEFAULT_ROLE = "
                                                                       "<functional role>;")))
    return out


def rules_sensitive(only=None):
    """Rules 6, 7, 10, 11, 15: sensitive data."""
    out, s = [], sensitive()
    for o in s:  # 6
        ps = policies_of(o)["columns"]
        for c in sensitive_cols(o):
            if c not in ps:
                k = "VIEW" if "VIEW" in (kinds.get(o) or "") else "TABLE"
                n = len(readers(o)) if HIERARCHY_ON else None  # the readers need a walk; the finding does not
                out.append(find("6", o, f"column {c}: " + ", ".join(tag_label(t, v) for cc, t, v, _ in s[o] if cc == c),
                                [o], affects=n, impact=None if n is None else f"{plural(n, 'reader')} see it in clear",
                                fix=(f"Add in the infrastructure-as-code repo: a masking policy on {o}.{c}",
                                     f"ALTER {k} {sql_obj(o)} MODIFY COLUMN {sql_name(c)} SET MASKING POLICY <policy>;")))
    read_by = {o: readers(o) for o in s} if HIERARCHY_ON else {}
    for u in users if HIERARCHY_ON else ():  # 7
        if is_service(u) or not inside(only, u, "7"):
            continue
        objs = sorted(o for o, us in read_by.items() if u in us)
        if objs and (is_dormant(u) or is_disabled(u)):
            d = login_days(u)
            why = ("disabled; " if is_disabled(u) else "") + ("never logged in" if d is None else f"last login {d} days ago")
            out.append(find("7", u, f"{why}; reads {len(objs)} sensitive: {', '.join(objs)}", [u],
                            [role_edge(u, r, True) for r in roles_of.get(u, [])], user=True))
    writes = {}  # user -> {sensitive object: [(privilege, type, holder)]}: reach only, no path listing
    for o in s if HIERARCHY_ON else ():
        for r, pv, k in on.get(o, []):
            if priv_class(pv, k) in ("write", "own"):
                for u in ups(r)[1]:
                    writes.setdefault(u, {}).setdefault(o, []).append((pv, k, r))
    for u in users:  # 10: one finding per person; the fix revokes every write grant it uses, on the holder
        got = writes.get(u)
        if got and not is_service(u) and inside(only, u, "10"):
            v = {o: sorted({pv for pv, _, _ in x}) for o, x in sorted(got.items())}
            edges = [priv_edge(r, pv, k, o) for o, x in sorted(got.items()) for pv, k, r in x]
            o0, best = next(iter(v)), best_paths(u, True)
            out.append(find("10", u, "; ".join(f"{', '.join(pv)} on {o}" for o, pv in v.items()),
                            min((best[r] for _, _, r in got[o0]), key=len) + [o0], edges, user=True))
    sr = sens_roles() if HIERARCHY_ON else {}
    for r in roles:  # 11: the fix cuts every held role (and own grant) that leads to sensitive data
        if HIERARCHY_ON and role_kind(r) == "group" and inside(only, r, "11"):
            objs = sorted(sr.get(r, ()))
            if objs:
                edges = [role_edge(r, c) for c in sorted(holds.get(r, [])) if c in sr]
                edges += [priv_edge(r, pv, k, o) for pv, k, o in granted.get(r, []) if o in s and pv in READ_PRIVS]
                out.append(find("11", r, f"reads {len(objs)} sensitive: {', '.join(objs)}; {len(users_through(r))} "
                                         "users", read_path(r, objs[0]), edges))
    for r, pv, k, o in privs:  # 15: read access to future tables / views; owning them (the IaC owner or build
        # pattern) and future functions, stages or schemas open no data before classification
        if (k.startswith("FUTURE") and is_data(k.replace("FUTURE ", "")) and pv in READ_PRIVS - {"OWNERSHIP"}
                and not is_build(r) and r not in ADMIN):
            where = o.rsplit(".", 1)[0]
            hit = sorted(x for x in s if x.startswith(where + "."))
            if hit:
                out.append(find("15", r, f"{pv} on {k.lower()}s in {where}; sensitive: "
                                         f"{', '.join(hit)}", [r, o], [priv_edge(r, pv, k, o)]))
    return out


def rules_users():
    """Rules 8, 16: disabled and dormant users that still hold roles (rule 16 leaves disabled ones to rule 8)."""
    out = []
    for u in users:
        if is_disabled(u) and roles_of.get(u):
            out.append(find("8", u, "holds " + ", ".join(roles_of[u]), [u],
                            [role_edge(u, r, True) for r in roles_of[u]], user=True))
    for u in users:
        if not is_service(u) and not is_disabled(u) and roles_of.get(u) and is_dormant(u):
            d = login_days(u)
            out.append(find("16", u, ("never logged in" if d is None else f"last login {d} days ago") + "; holds "
                            + ", ".join(roles_of[u]), [u], [role_edge(u, r, True) for r in roles_of[u]], user=True))
    return out


def rule17(only=None):
    """Rule 17: read-only roles that can write, one finding per role: every object it writes counted, the first named,
    the shortest path drawn. An inherited write on a role flagged by its name only, that is not mostly read either,
    gets a review hint instead of SQL (the name may just be a team name)."""
    by = {}
    for x in cached("ro", readonly_writes) if only is None else readonly_writes(only=only):
        by.setdefault(x["role"], []).append(x)
    out = []
    for r, xs in by.items():
        x = min(xs, key=lambda y: (len(y["path"]), y["object"]))
        p = x["path"]
        mostly = f"mostly read: {x['read_only']} of {x['objects']} objects read-only; " if x["how"] != "name" else ""
        src = f"via {x['holder']} (inherited)" if x["inherited"] else "direct"
        more = f" and {plural(len(xs) - 1, 'more object')}" if len(xs) > 1 else ""
        edges = [holder_edge(r, pv, x["object"]) if q[-1] == r else role_edge(r, q[1]) for pv, q in x["via"].items()]
        kw = {}
        if x["how"] == "name" and x["inherited"] and (not x["objects"] or x["read_only"] / x["objects"] < READ_SHARE):
            kw = dict(fix=(f"Check what {r} is for; if it is read-only, remove the write role it inherits in the "
                           "infrastructure-as-code repo", ""), edge=(x["holder"], x["object"], x["privileges"][0]))
            edges = []
        out.append(find("17", r, f"{mostly}{', '.join(sorted({pv for y in xs for pv in y['privileges']}))} on "
                                 f"{x['object']}{more} {src}; heuristic: {x['how']}", p, edges, low=x["how"] == "behaviour", **kw))
    return out


def unusual(role=None):
    """Rule 18: privilege sets that differ from the role's capability (name suffix _READ, _WRITE, ... -> CAP_PRIVS),
    on objects inside a schema. extra: held directly, not in the standard set; missing: a partial set, some of the
    capability's own privileges (beyond READ's) held on the object and others of the type's standard ones not
    reached. Row per (role, object): role, cap, object, type, held, extra, missing."""
    out = []
    for r in [role] if role else roles:
        cap = next((c for c in CAP_PRIVS if r.upper().endswith("_" + c.upper())), None)
        held = {}
        for pv, k, o in granted.get(r, []) if cap else []:
            if k not in ("DATABASE", "SCHEMA", "ACCOUNT") and not k.startswith("FUTURE") and split_name(o, k)[1]:
                held.setdefault((k, o), set()).add(pv)
        if not held:
            continue
        eff = {}
        for x in bfs([r]):
            for pv, k, o in granted.get(x, []):
                eff.setdefault((k, o), set()).add(pv)
        std = CAP_PRIVS[cap]
        own = std - CAP_PRIVS.get("READ", set())
        for (k, o), h in sorted(held.items(), key=lambda x: (x[0][1], x[0][0])):
            need = own & STANDARD.get(k, set())
            extra, missing = h - std, (need - eff[(k, o)]) if h & need else set()
            if "OWNERSHIP" in eff[(k, o)]:  # what OWNERSHIP of o already gives (SELECT, READ, ...) changes nothing: not unusual
                extra &= {"OWNERSHIP"}
            if extra or missing:
                out.append(dict(role=r, cap=cap, object=o, type=k, held=sorted(h), extra=sorted(extra),
                                missing=sorted(missing)))
    return out


def rule18():
    out = []
    for x in cached("unusual", unusual):
        r, o, k = x["role"], x["object"], x["type"]
        std = sorted(CAP_PRIVS[x["cap"]], key=lambda p: ((valid_privs(k) + [p]).index(p), p))  # p: READ / WRITE tie, set order is per process
        bits = ([f"extra {', '.join(x['extra'])}"] if x["extra"] else []) + \
            ([f"missing {', '.join(x['missing'])}"] if x["missing"] else [])
        edges = [priv_edge(r, pv, k, o) for pv in x["extra"]]
        kw = {} if edges else dict(fix=(f"Grant {', '.join(x['missing'])} on {k.lower()} {o} to role {r} in the "
                                        "infrastructure-as-code repo, or move the partial grant to its own role", ""))
        out.append(find("18", r, f"{x['cap']} role holds {', '.join(x['held'])} on {k.lower()} {o}; standard "
                                 f"{x['cap']}: {', '.join(std) or 'none'}; " + "; ".join(bits), [r, o], edges,
                        edge=(r, o, (x["extra"] or x["held"])[0]), **kw))
    return out


def rule19():
    """Rule 19: EXECUTE TASK reaching a person (not a service user) or a consumer role (functional or group, not BUILD)."""
    out = []
    for h, pv, k, o in privs:
        if pv != "EXECUTE TASK" or k != "ACCOUNT":
            continue
        best = {}
        for (x, u), (_, p) in up_walk([h])["rows"].items():  # the shortest path per grantee, no listing
            if (u and not is_service(x)) or (not u and role_kind(x) in ("functional", "group") and not is_build(x)):
                best[(x, u)] = p[::-1]
        for (x, u), q in sorted(best.items()):
            out.append(find("19", x, "EXECUTE TASK on ACCOUNT " + (f"via {' > '.join(q[1:])}" if len(q) > 1 else
                                                                   "granted directly"), [x] + q[1:] + [o],
                            [priv_edge(h, pv, k, o)], user=u))
    return out


def owner_side(r, o):
    """r is a build or admin role, or reaches OWNERSHIP of o (the owner or a role above it)."""
    return is_build(r) or r in ADMIN or any(pv == "OWNERSHIP" and x == o for y in bfs([r]) for pv, _, x in granted.get(y, []))


def rules_operate():
    """Rules 20, 21: OPERATE on a task, MODIFY or OPERATE on a warehouse, held outside owner/build roles."""
    out = []
    for r, pv, k, o in privs:
        num = "20" if k == "TASK" and pv == "OPERATE" else "21" if k == "WAREHOUSE" and pv in ("MODIFY", "OPERATE") else None
        if num and not owner_side(r, o):
            owners = ", ".join(sorted({x for x, p2, _ in on.get(o, []) if p2 == "OWNERSHIP"})) or "not in snapshot"
            n = len(users_through(r))
            what = f"runs as its owner {owners}" if num == "20" else f"owner {owners}"
            out.append(find(num, r, f"{pv} on {k.lower()} {o}; {what}; {plural(n, 'user')} reach{'es' * (n == 1)} it", [r, o],
                            [priv_edge(r, pv, k, o)]))
    return out


def rule22():
    """Rule 22: a consumer role (functional or group, not BUILD) reads a stream on a sensitive table it cannot read."""
    out, s = [], sensitive()
    for st, src in sorted(streams.items()):
        if src not in s:
            continue
        best = {}
        for r, pv, k in on.get(st, []):  # the shortest path per role, as who_can() lists them, without listing
            for (x, u), (_, q) in up_rows(r).items() if pv in READ_PRIVS else ():
                p = q[::-1]
                if (not u and role_kind(x) in ("functional", "group") and not is_build(x)
                        and (x not in best or len(p) < len(best[x][1]))):
                    best[x] = (pv, p)
        for x, (pv, p) in sorted(best.items()):
            if src not in reads([x]):
                out.append(find("22", x, f"reads stream {st} on sensitive {src}, but cannot read {src}", p + [st],
                                [holder_edge(p[-1], pv, st)]))
    return out


def rule30():
    """Rule 30: a consumer role (functional or group, not BUILD) reads a view (any object built on others) whose chain
    reaches a sensitive object with data in clear (bare_cols) that the role cannot read itself."""
    out, reads = [], {}  # reads: read_roles per sensitive object, once, not once per view and role
    bare = {b: c for b in sensitive() if (c := bare_cols(b)) is not None}
    # One walk down from each bare object (its steps to every object built on it), not a walk up from every view:
    # that copied a chain per object reached and never finished on deep or looped view chains.
    below, built_on = {}, {}
    for b in bare:
        dist, todo = {b: 0}, [b]
        for x in todo:
            for y in dep_of.get(x, {}):
                if y not in dist and file_link.get((x, y)) != "PIPE_TARGET":  # a pipe copies the files: no owner's-rights read
                    dist[y] = dist[x] + 1
                    todo.append(y)
                    built_on.setdefault(y, []).append(b)
        below[b] = dist

    def way_up(v, b):  # bases(v)[b]: its walk up from v, kept to the objects one step nearer b, gives the same chain
        dist, prev, todo = below[b], {v: None}, [v]
        for x in todo:
            if b in prev:
                break
            for y in sorted(deps.get(x, {})):
                if y not in prev and dist.get(y) == dist[x] - 1:
                    prev[y] = x
                    todo.append(y)
        c = [b]
        while prev[c[-1]] is not None:
            c.append(prev[c[-1]])
        return c[::-1]
    for v in sorted(o for o in built_on if is_data(kinds.get(o, "")) and kinds[o] != "STREAM"):  # streams: rule 22
        hit = {b: (way_up(v, b), bare[b]) for b in built_on[v]}
        if not hit:
            continue
        best, kind = {}, {}
        for r, pv, k in on.get(v, []):  # the shortest path per role, as rule 22
            kind.setdefault((r, pv), k)  # holder_edge's kind without its scan of every grant the holder has
            for (x, u), (_, q) in up_rows(r).items() if pv in READ_PRIVS else ():
                p = q[::-1]
                if (not u and role_kind(x) in ("functional", "group") and not is_build(x)
                        and (x not in best or len(p) < len(best[x][1]))):
                    best[x] = (pv, p)
        for x, (pv, p) in sorted(best.items()):
            for b, (chain, cols) in sorted(hit.items()):
                if b not in reads:
                    reads[b] = read_roles(b)
                if x not in reads[b]:
                    via = f" through {', '.join(chain[1:-1])}" if len(chain) > 2 else ""
                    out.append(find("30", x, f"reads {v}, built on sensitive {b}{via}, but cannot read {b}"
                                    + (f" (in clear: {', '.join(cols)})" if cols else ""), p + [v], [priv_edge(p[-1], pv, kind[p[-1], pv], v)]))
    return out


def rule23(only=None):
    """Rule 23: CREATE ... on a schema reached by a read-only role (rule 17's name or behaviour heuristic; behaviour
    here: share of data objects it only reads >= READ_SHARE over >= READ_MIN_OBJECTS objects)."""
    out, shares = [], read_shares() if only is None else None
    for r in roles:
        if r in ADMIN or r == "PUBLIC" or is_build(r) or not inside(only, r, "23"):
            continue
        name = bool(READ_ROLE_PATTERNS.search(r))
        n, ro_n, _, _, made = (shares or {}).get(r, (0, 0, 0, 0, 0))
        if shares is not None and not (made and (name or (n >= READ_MIN_OBJECTS and ro_n / n >= READ_SHARE))):
            continue  # no CREATE on a schema reached, or neither heuristic: no walk
        cls = data_use(r)[1]
        beh = len(cls) >= READ_MIN_OBJECTS and sum(c == {"read"} for c in cls.values()) / max(len(cls), 1) >= READ_SHARE
        if not (name or beh):
            continue
        made = {}
        for pv, k, o, p in effective(r):
            if k == "SCHEMA" and pv.startswith("CREATE "):
                made.setdefault(o, []).append((pv, p))
        if not made:
            continue
        how = "both" if name and beh else "name" if name else "behaviour"
        for o, v in sorted(made.items()):
            pv0, p = min(v, key=lambda t: len(t[1]))
            src = f"via {p[-1]} (inherited)" if p[-1] != r else "direct"
            out.append(find("23", r, f"{', '.join(sorted({pv for pv, _ in v}))} on schema {o} {src}; heuristic: {how}",
                            p + [o], [holder_edge(q[-1], pv, o) for pv, q in v], edge=(p[-1], o, pv0), low=how == "behaviour"))
    return out


def rules_activity():
    """Rules 24-28 on table activity (what people did, not what they may do): the fix is a review, so no SQL. Per user
    and object, except rule 25 (per service user) and 26 (per user and admin role)."""
    review = ("Ask the user and the role's owner why; move the work to the right user or role", "")
    cut = day(ref_time()) - timedelta(days=NEW_DAYS - 1)
    per, svc, adm, seen = {}, {}, {}, {}
    for x in acts:
        u, o = x["USER_NAME"], x["OBJECT_NAME"]
        per.setdefault((u, o), []).append(x)
        seen[u] = min(seen.get(u, day(x["DAY"])), day(x["DAY"]))
        if is_service(u) and x["CLIENT"] in INTERACTIVE:
            svc.setdefault(u, []).append(x)
        if x["ROLE_NAME"] in ADMIN and o in kinds:
            adm.setdefault((u, x["ROLE_NAME"]), []).append(x)
    out = []
    for (u, o), xs in sorted(per.items()):
        if HIERARCHY_ON and u in profile and not is_service(u) and o in kinds:
            ch = [x for x in xs if x["ACTION"] in ("WRITE", "DDL") and x["ROLE_NAME"]
                  and "own" not in data_use(x["ROLE_NAME"])[1].get(o, ())]
            if ch:
                n = Counter()
                for x in ch:
                    n[x["QUERY_TYPE"] or x["ACTION"]] += int(x["QUERIES"] or 0)
                r = Counter(x["ROLE_NAME"] for x in ch).most_common(1)[0][0]
                out.append(find("24", u, ", ".join(f"{t} {q}" for t, q in n.most_common()) + f" on {o} as {r}, last "
                                + max(str(x["LAST_USED"] or "")[:10] for x in ch), [u, r, o], user=True, fix=review))
        by_hand = [x for x in xs if x.get("RUN_KIND", "direct") == "direct"]  # a procedure or task's first read is a new pipeline
        ds = min((day(x["DAY"]) for x in by_hand), default=None)
        if by_hand and not is_service(u) and seen[u] < cut - timedelta(days=NEW_DAYS) and ds >= cut:  # active before: not a new user
            q = sum(int(x["QUERIES"] or 0) for x in by_hand)
            out.append(find("27", u, f"{o} first on {ds} ({q} quer{'y' if q == 1 else 'ies'}" + (", sensitive" if o in sens else "")
                            + f"), none in the {ACTIVITY_DAYS - NEW_DAYS} days before", [u, o], user=True, fix=review))
        per_day = Counter()
        for x in xs:
            per_day[day(x["DAY"])] += int(x["QUERIES"] or 0)
        if len(per_day) >= 5:  # a usual day needs a few days to go by
            top, usual = max(per_day.items(), key=lambda t: t[1]), statistics.median(per_day.values())
            if top[1] >= SPIKE[1] and top[1] > SPIKE[0] * usual:
                out.append(find("28", u, f"{top[1]} queries on {o} on {top[0]}, {top[1] / usual:.0f}x the usual day "
                                f"(median {usual:g})", [u, o], user=True, fix=review))
    for u, xs in sorted(svc.items()):
        c = Counter()
        for x in xs:
            c[client_label(x["CLIENT"])] += int(x["QUERIES"] or 0)
        out.append(find("25", u, ", ".join(f"{k} {v}" for k, v in c.most_common()) + " queries on "
                        + plural(len({x["OBJECT_NAME"] for x in xs}), "table") + ", last "
                        + max(str(x["LAST_USED"] or "")[:10] for x in xs), [u], user=True, fix=review))
    for (u, r), xs in sorted(adm.items()):
        objs = sorted({x["OBJECT_NAME"] for x in xs})
        w = {x["OBJECT_NAME"] for x in xs if x["ACTION"] != "READ"}
        out.append(find("26", u, f"as {r}: read {plural(len(set(objs) - w), 'object')}, changed {len(w)}: "
                        + ", ".join(objs[:3]) + (" ..." if len(objs) > 3 else ""), [u, r], user=True, fix=review))
    return out


def findings(only=None):
    """Every rule finding, in rule order: dict(num, grantee, detail, path, edges [grant edges the fix removes], edge
    (see find()), fix, paths, affects, impact). only: {rule: users and roles it checks} for the per-grantee rules
    (SCOPED), the other rules check everything (what_if: only what a change can touch)."""
    groups = [lambda: rules_model(only), lambda: rules_admin(only), lambda: rules_sensitive(only), rules_users]
    if HIERARCHY_ON:
        groups += [lambda: rule17(only), rule18, rule19, rules_operate, rule22, lambda: rule23(only), rule29, rule30]
    out, slow = [], []
    for g in groups + [lambda: cached("activity", rules_activity)]:
        t0 = time.monotonic()
        got = g()
        out += got
        slow.append((time.monotonic() - t0, sorted({f["num"] for f in got}, key=int)))
    slow = [(t, n) for t, n in sorted(slow, reverse=True)[:3] if t >= 1 and n]  # the load log names the slow ones
    if slow:
        say("Slowest rules: " + ", ".join(f"{'/'.join(n)} {t:.0f} s" for t, n in slow))
    return sorted(out, key=lambda f: int(f["num"]))


# rules whose check walks role paths (bfs, ups, up_walk, data_use, reads): HIERARCHY=0 skips them; rule 6 then runs
# without its reader count
WALKS = {"3", "5", "7", "10", "11", "14", "17", "18", "19", "20", "21", "22", "23", "24", "29", "30"}
ACTIVITY_RULES = {"24", "25", "26", "27", "28"}


# the rules a source feeds: when it is UNAVAILABLE they find nothing (or only guesses), so they are not read, not passing
RULE_SOURCES = {"activity": ACTIVITY_RULES, "streams": {"22"}, "future_grants": {"15"}, "users": {"7", "8", "12", "16"},
                "tags": {"6", "7", "10", "11", "15", "22", "29", "30"}, "policies": {"6", "30"}, "dependencies": {"30"}}


def skipped_rules():
    """{rule: why it did not run}: HIERARCHY=0 (WALKS), ACTIVITY=0 (rules 24-28), a source not read (RULE_SOURCES; grants or
    user roles: every rule), rules 1 and 2 when no role of a big account matches the ROLE_PREFIXES."""
    out = {} if HIERARCHY_ON else dict.fromkeys(WALKS, SKIP_HIERARCHY)
    src = run.get("SOURCES") or {}
    if src.get("activity") == "SKIPPED":
        out |= {n: out.get(n, SKIP_ACTIVITY) for n in ACTIVITY_RULES}
    for k, v in src.items():
        if v == "UNAVAILABLE" and (k in RULE_SOURCES or k in ("grants", "user_roles")):
            out |= {n: out.get(n, f"not read ({k} unavailable)") for n in RULE_SOURCES.get(k, RULES)}
    if not dep_state()[0]:  # an older setup without TBL_ACCESS_DEPENDENCY, or nothing read: rule 30 is not passing
        out.setdefault("30", "not read (object dependencies unavailable)")
    if src.get("activity") == "ACCOUNT_USAGE" and (run.get("NOTES") or {}).get("activity"):  # SESSIONS unread: no client
        out.setdefault("25", "not read (SESSIONS unavailable)")
    if not cached("prefix_hit", lambda: len(roles) <= 50 or any(role_kind(r) in ("functional", "technical") for r in roles)):
        out |= {n: out.get(n, f"no role starts with {FUNC} / {TECH} (ROLE_PREFIXES)") for n in ("1", "2")}
    return dict(sorted(out.items(), key=lambda t: int(t[0])))
