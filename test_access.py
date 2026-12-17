"""Walker tests on the fake data. Run: python test_access.py (no pytest needed)."""
import gc
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import parse_qsl

os.environ["FAKE"] = "1"  # never Snowflake here, whatever .env says

import access as a
import cache

F, T = a.FUNC, a.TECH


def tiny(links, user_roles=(), pv=()):
    """A hand-made data set: links (granted role, grantee role), user_roles (role, user), pv (role, priv, type, obj)."""
    g = [dict(GRANTEE_ROLE=p, PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=c, IS_FUTURE=False) for c, p in links]
    g += [dict(GRANTEE_ROLE=r, PRIVILEGE=p, GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=False) for r, p, k, o in pv]
    return dict(run={}, GRANT=g, USER_ROLE=[dict(USER_NAME=u, ROLE_NAME=r) for r, u in user_roles],
                USER=[dict(USER_NAME=u) for _, u in user_roles], USAGE=[])


def test_app_ref():  # a personal database has dots in its name: schema and app from the right
    assert a.app_ref("USER$FIRST.LAST@CO.COM.PUBLIC.ST_ONE") == '"USER$FIRST.LAST@CO.COM"."PUBLIC"."ST_ONE"'
    assert a.app_ref("SALES.MART.ST_TWO") == '"SALES"."MART"."ST_TWO"'


def test_user():
    g = a.grants("ANALYST_01", True)
    assert len(g) == 15 and sum(r["count"] for r in g) == 17  # + INSERT on TBL_LOGGING (rule 17), PUBLIC warehouse + lineage,
    # the learning role's 3 grants (USAGE and CREATE SCHEMA on its database, USAGE on its warehouse) through PUBLIC
    assert max(r["depth"] for r in g) == 3
    assert all(r["path"] == r["paths"][0] and len(r["path"]) == r["depth"] + 2 for r in g)
    reach = a.reach("ANALYST_01", True)
    assert {r["role"] for r in reach} == {"GRP_ANALYSTS", "PUBLIC", F + "ANALYST", T + "SALES_MART_READ", T + "SALES_CORE_READ",
                                          T + "SHARED_LOGGING_READ", "SNOWFLAKE_LEARNING_ROLE"}
    assert sum(r["depth"] == 1 for r in reach) == 2 == sum(r["direct"] for r in reach)  # GRP_ANALYSTS + PUBLIC
    assert a.admin_paths("ANALYST_01", True) == []
    assert max(r["depth"] for r in a.grants("FIN_01", True)) == 10
    assert a.profile["FIN_14"]["DISABLED"] and not a.profile["FIN_01"]["DISABLED"]
    assert a.admin_paths("ADMIN_01", True) and a.account_privs("ADMIN_01", True)


def test_depth_limit():
    one = a.grants("ANALYST_01", True, limit=1)  # depth 1: the granted roles themselves (PUBLIC's warehouse)
    assert [(r["privilege"], r["object"], r["holder"]) for r in one] == [("VIEW LINEAGE", "ACCOUNT", "PUBLIC"),
                                                                        ("USAGE", "WH_SALES_XS", "PUBLIC")]
    two = a.grants("ANALYST_01", True, limit=2)
    assert {r["depth"] for r in two} == {1, 2} and {r["holder"] for r in two} == {"PUBLIC", T + "SHARED_LOGGING_READ", "SNOWFLAKE_LEARNING_ROLE"}
    assert a.grants("GRP_ANALYSTS", limit=1) == []  # a role is depth 1 itself; GRP_ANALYSTS holds roles only
    assert {r["depth"] for r in a.grants("GRP_ANALYSTS", limit=2)} == {2}
    assert {r["role"] for r in a.reach("ANALYST_01", True, limit=1)} == {"GRP_ANALYSTS", "PUBLIC"}
    assert len(a.grants("ANALYST_01", True, limit=3)) == len(a.grants("ANALYST_01", True))
    assert {r["depth"] for r in a.grants("FIN_01", True, limit=8)} == {1, 2}  # only PUBLIC's warehouse and, through it, the learning role
    assert {r["depth"] for r in a.grants("FIN_01", True, limit=9)} == {1, 2, 9}  # 2: the learning role, via PUBLIC
    assert a.held(T + "SALES_CORE_READ", limit=1) == []  # no user holds it directly
    assert {r["depth"] for r in a.held(T + "SALES_CORE_READ", limit=2)} == {2}
    assert all(r["depth"] <= 2 for r in a.grantees("FINANCE.REPORT.TBL_REVENUE", limit=2))
    assert {r["grantee"] for r in a.grantees("FINANCE.REPORT.TBL_REVENUE", limit=2)} >= {"REPORT_01", "MARKETING_01"}
    assert not a.capped


def test_can():
    c = a.can("ENGINEER_01", "SELECT", "SALES.CORE.TBL_CUSTOMER")
    assert len(c["paths"]) == 3 and c["shortest"] == 2
    assert all(T + "SALES_CORE_READ" in p["path"] for p in c["paths"])
    assert c["choke"] == [T + "SALES_CORE_READ"] and c["closest"] is None and c["use_role"] == F + "ENGINEER"
    assert [(o["sql"], o["affects"]) for o in c["options"]] == [  # no single grant to the user: both granted roles
        (f"REVOKE ROLE {F}ENGINEER FROM USER ENGINEER_01; REVOKE ROLE {F}ANALYST FROM USER ENGINEER_01;", 1),
        (f"REVOKE SELECT ON TABLE SALES.CORE.TBL_CUSTOMER FROM ROLE {T}SALES_CORE_READ;", 5)]
    ro = a.can("ANALYST_01", "SELECT", "SALES.CORE.TBL_CUSTOMER")["options"]  # affects = users who really lose it
    assert next(o for o in ro if o["sql"] == f"REVOKE ROLE {T}SALES_CORE_READ FROM ROLE {F}ANALYST;")["affects"] == 2
    own = a.can("ENGINEER_01", "OWNERSHIP", "SALES.MART.VW_CUSTOMER")["options"][-1]  # OWNERSHIP is transferred
    assert own["sql"] == "GRANT OWNERSHIP ON VIEW SALES.MART.VW_CUSTOMER TO ROLE <new owner role> COPY CURRENT GRANTS;"
    assert a.revoke(a.role_edge("X; DROP DATABASE P", "R", True))[1] == 'REVOKE ROLE R FROM USER "X; DROP DATABASE P";'
    assert [x["role"] for x in a.ask_for("SELECT", "SALES.CLEAN.TBL_ORDER")] == [F + "MARKETING"]  # never the build role
    assert a.ask_for("INSERT", "FINANCE.REPORT.TBL_REVENUE")[0]["role"] == F + "FINANCE_EDITOR"  # closest on a tie
    hows = [p["how"] for p in c["paths"]]
    # the holder is reached from the default role too: in session without secondary roles, on every path
    assert not any("secondary" in h for h in hows) and any("technical role" in h for h in hows)
    assert len(a.can("ENGINEER_01", "SELECT", "SALES.CORE.TBL_CUSTOMER", default_only=True)["paths"]) == 2
    no = a.can("ANALYST_01", "INSERT", "SALES.CORE.TBL_CUSTOMER")
    assert no["paths"] == [] and no["shortest"] is None
    assert a.from_user(no["closest"]) and no["closest"][-1] == "SALES.CORE.TBL_CUSTOMER"
    assert [x["role"] for x in no["ask"]] == [F + "ENGINEER"] and no["use_role"] is None
    fin = a.can("FIN_14", "SELECT", "FINANCE.REPORT.TBL_REVENUE")
    assert fin["status"] == "disabled" and fin["warehouse"] == "SNOWFLAKE_LEARNING_WH"  # default WH_FINANCE_XS is not
    # granted; the first by name of the two PUBLIC gives
    opts = fin["options"]  # fewest affected users first: the grant closest to the user, the object side last
    assert opts[0]["sql"] == "REVOKE ROLE GRP_EMEA_ALL FROM USER FIN_14;" and opts[0]["affects"] == 1
    assert opts[0]["iac"] == "Remove in the infrastructure-as-code repo: role GRP_EMEA_ALL granted to user FIN_14"
    assert opts[-1]["sql"].startswith("REVOKE SELECT ON TABLE FINANCE.REPORT.TBL_REVENUE FROM ROLE")
    assert opts[-1]["affects"] == 16 and [o["affects"] for o in opts] == sorted(o["affects"] for o in opts)
    own = a.can("SVC_DEPLOY", "SELECT", "FINANCE.REPORT.TBL_REVENUE")
    assert own["paths"] == [] and own["owner"] and own["use_role"] == F + "DEPLOY"  # "Yes, via ownership"


def test_role():
    r = T + "SALES_CORE_READ"
    h = a.held(r)
    assert len(h) == 11 and sum(x["kind"] == "user" for x in h) == 5  # + REPORT_01, MARKETING_01 and their roles
    s = a.role_stats(r)
    assert s["farthest"] == 3 and s["users"] == 5 and s["above"] == 6 and s["future"] == 1 and s["sensitive"] == 1
    assert s["privileges"] == len(a.holds_of(r)) and s["above_direct"] == 5
    f = {x["grantee"]: x for x in a.held(T + "FINANCE_REPORT_READ")}
    assert f["FIN_01"]["depth"] == 10 and f["GRP_EMEA_ALL"]["depth"] == 10 and f[T + "FINANCE_REPORT_WRITE"]["depth"] == 2
    assert f["FIN_01"]["only_via"][:2] == ["GRP_EMEA_ALL", F + "EMEA"]
    g = a.grants("GRP_EMEA_ALL")  # role with no direct grants: effective privileges come from the roles it holds
    assert a.holds_of("GRP_EMEA_ALL") == [] and g and not any(x["direct"] for x in g)
    assert a.role_stats("GRP_EMEA_ALL")["holds_roles"] == [F + "EMEA"]
    assert all(x["direct"] and x["depth"] == 1 for x in a.grants(r))


def test_object():
    o = "FINANCE.REPORT.TBL_REVENUE"
    s = a.object_stats(o)
    assert s["users"] == 17 and s["admin_users"] == 2  # + REPORT_01, MARKETING_01; + OPS_01 (SYSADMIN)
    assert len(s["people"]) == 15 and s["disabled"] == ["FIN_14"] and s["service"] == ["SVC_DEPLOY"]
    assert s["admin"] == ["ADMIN_01", "OPS_01"]
    assert s["owners"] == [T + "FINANCE_REPORT_OWNER"] and s["deployers"] == ["SVC_DEPLOY"] and s["owner_note"] == ""
    ins = a.object_stats(o, "TABLE", "INSERT")  # owner stays, whatever the filter; OWNERSHIP implies INSERT
    assert ins["users"] == 15 and ins["deployers"] == ["SVC_DEPLOY"] and ins["longest"] == 9
    assert a.object_stats("FINANCE", "DATABASE", "USAGE")["owner_note"] == "no OWNERSHIP grant in snapshot"
    m = a.matrix(o)
    assert {x["user"] for x in m if not x["admin"]} == set(a.FIN_USERS) | {"SVC_DEPLOY", "REPORT_01", "MARKETING_01"}
    assert [x["user"] for x in m if x["admin"]] == ["ADMIN_01", "OPS_01"]
    assert m[0]["privs"]["SELECT"]["has"] and list(m[0]["privs"]) == [c for c in a.valid_privs("TABLE") if c != "REFERENCES"]
    mi = a.matrix(o, priv="INSERT")  # the privilege filter keeps holders, implied owners and admins
    assert {x["user"] for x in mi if not x["admin"]} == set(a.FIN_USERS) | {"SVC_DEPLOY"}
    svc = next(x for x in mi if x["user"] == "SVC_DEPLOY")["privs"]
    assert svc["INSERT"]["owner"] and not svc["INSERT"]["has"] and svc["INSERT"]["title"] == "implied by OWNERSHIP"
    e = next(x for x in a.matrix("SALES.CORE.TBL_CUSTOMER") if x["user"] == "ENGINEER_01")
    assert e["privs"]["INSERT"]["title"] == f"INSERT via {F}ENGINEER > {T}SALES_CORE_WRITE"
    assert e["via"]["write"] == [F + "ENGINEER"] and e["via"]["read"] == [F + "ANALYST", F + "ENGINEER"]
    users = {x["grantee"] for x in a.grantees(o) if x["kind"] == "user"}
    assert len(users) == 17  # more than 12 in one lane: the graph collapses it to "+N more"
    assert a.valid_privs("PROCEDURE") == ["OWNERSHIP", "USAGE"] and a.valid_privs("DATABASE")[0] == "OWNERSHIP"


def test_depth():
    """One depth everywhere: roles from the start to the grant holder, holder included (a user is not a role)."""
    g = {(r["privilege"], r["object"]): r for r in a.grants("ANALYST_01", True)}
    ge = {(r["grantee"], r["privilege"]): r["depth"] for r in a.grantees("SALES.CORE.TBL_CUSTOMER")}
    assert g[("SELECT", "SALES.CORE.TBL_CUSTOMER")]["depth"] == 3 == ge[("ANALYST_01", "SELECT")]
    assert ge[(T + "SALES_CORE_READ", "SELECT")] == 1 and ge[(F + "ANALYST", "SELECT")] == 2
    o = "FINANCE.REPORT.TBL_REVENUE"
    f = {(r["privilege"], r["object"]): r["depth"] for r in a.grants("FIN_01", True)}
    m = next(x for x in a.matrix(o) if x["user"] == "FIN_01")["privs"]
    fe = {(r["grantee"], r["privilege"]): r["depth"] for r in a.grantees(o)}
    assert f[("SELECT", o)] == m["SELECT"]["depth"] == fe[("FIN_01", "SELECT")] == 10
    assert f[("INSERT", o)] == m["INSERT"]["depth"] == fe[("FIN_01", "INSERT")] == 9
    assert a.object_stats(o)["longest"] == 10 == a.can("FIN_01", "SELECT", o)["shortest"]
    assert [(r["role"], r["depth"]) for r in a.reach("GRP_ANALYSTS") if r["direct"]] == \
        [(F + "ANALYST", 2), (T + "SHARED_LOGGING_READ", 2)]
    lanes = {n: min(d) for n, d in a.chains(a.walk("ANALYST_01", True)).items()}
    assert lanes["GRP_ANALYSTS"] == 1 and lanes[T + "SALES_CORE_READ"] == 3
    assert min(a.chains([p[::-1] for p in a.up([T + "SALES_CORE_READ"])], True)["ANALYST_01"]) == 3


def test_classes():
    c = a.priv_class
    assert [c("SELECT", "TABLE"), c("REFERENCES", "VIEW"), c("USAGE", "DATABASE"), c("USAGE", "SCHEMA")] == ["read"] * 4
    assert [c(p, "TABLE") for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")] == ["write"] * 4
    assert c("OWNERSHIP", "TABLE") == "own" and c("CREATE SCHEMA", "DATABASE") == "manage"
    assert [c("USAGE", k) for k in ("PROCEDURE", "FUNCTION", "WAREHOUSE")] == ["use"] * 3
    assert c("MONITOR", "WAREHOUSE") == c("MONITOR", "TASK") == "use" and c("SELECT", "FUTURE TABLE") == "read"
    assert [c("OPERATE", "WAREHOUSE"), c("MODIFY", "WAREHOUSE"), c("OPERATE", "TASK"), c("CREATE TABLE", "SCHEMA"),
            c("APPLY MASKING POLICY", "TAG")] == ["manage"] * 5
    assert c("EXECUTE TASK", "ACCOUNT") == "admin" and c("SELECT", "STREAM") == "read"
    t = a.priv_cat
    assert [t("USAGE", "DATABASE"), t("USAGE", "SCHEMA"), t("USAGE", "WAREHOUSE"), t("MONITOR", "TASK")] == ["usage"] * 4
    assert [t("SELECT", "FUTURE TABLE"), t("READ", "STAGE"), t("INSERT", "TABLE"), t("WRITE", "STAGE")] == [
        "read", "read", "write", "write"]
    assert [t("USAGE", "PROCEDURE"), t("EXECUTE TASK", "ACCOUNT"), t("OPERATE", "TASK")] == ["execute"] * 3
    assert [t("OPERATE", "WAREHOUSE"), t("CREATE TABLE", "SCHEMA"), t("MANAGE GRANTS", "ACCOUNT")] == ["manage"] * 3
    assert t("OWNERSHIP", "TABLE") == "own" and t("USAGE", "DATABASE_ROLE") == "hold"
    assert {t(r["privilege"], r["type"]) for r in a.grants("ENGINEER_01", True)} <= set(a.CATS)
    assert {a.kinds[f"SALES.PIPELINE.{o}"] for o in a.SCHEMAS["SALES"]["PIPELINE"]} == {
        "TASK", "STREAM", "STAGE", "FUNCTION", "SEQUENCE", "PIPE", "DYNAMIC TABLE", "TABLE"}
    s = a.split_name
    assert s("SALES.CORE.TBL_CUSTOMER") == ("SALES", "CORE", "TBL_CUSTOMER") and s("FINANCE") == ("FINANCE", "", "FINANCE")
    assert s("WH_SALES_XS") == ("", "", "WH_SALES_XS") and s("SALES.CORE.<TABLE>", "FUTURE TABLE") == ("SALES", "CORE", "<TABLE>")
    assert s("ACCOUNT") == ("", "", "ACCOUNT") and s("SALES.CORE") == ("SALES", "CORE", "CORE")
    assert s("A.B_C", "ROLE") == ("", "", "A.B_C")  # role names are never split
    assert s("SALES.CORE.") == ("SALES", "CORE", "") and a.own_name("SALES.CORE.") == a.BLANK  # Snowflake allows ""
    assert a.own_name("SALES.CORE.TBL_CUSTOMER") == "TBL_CUSTOMER"
    r = next(x for x in a.grants("ENGINEER_01", True) if x["privilege"] == "INSERT" and x["object"].endswith("CUSTOMER"))
    assert r["cls"] == "write" and r["database"] == "SALES" and r["schema"] == "CORE" and r["granted"] == F + "ENGINEER"


def test_sensitive():
    s = a.sensitive()
    assert sorted(s) == ["FINANCE.REPORT.TBL_REVENUE", "FINANCE.REPORT.VW_REVENUE_MONTHLY", "SALES.CORE.TBL_CUSTOMER",
                         "SALES.MART.VW_CUSTOMER", "SHARED.LOGGING.TBL_LOGGING"]
    assert sum(len(a.sensitive_cols(o)) for o in s) == 5
    assert sorted(o for o in s if not a.sensitive_cols(o)) == ["FINANCE.REPORT.TBL_REVENUE",
                                                               "FINANCE.REPORT.VW_REVENUE_MONTHLY"]
    assert "SALES.RAW.TBL_ORDER_RAW" not in s and "SALES.CLEAN.TBL_ORDER" not in s
    assert s["FINANCE.REPORT.TBL_REVENUE"][0][3] == "inherited from database FINANCE"
    assert {t[3] for t in s["SALES.CORE.TBL_CUSTOMER"]} == {"on column"}
    assert a.tag_rules()["SENSITIVITY"] == {"PII", "CONFIDENTIAL"}
    e = {(r["role"], r["object"]): r for r in a.sensitive_reach("ENGINEER_01")}
    assert e[(F + "ENGINEER", "SHARED.LOGGING.TBL_LOGGING")]["path"]
    assert e[(F + "ANALYST", "SHARED.LOGGING.TBL_LOGGING")]["path"] is None
    assert e[(F + "ENGINEER", "SALES.CORE.TBL_CUSTOMER")]["masked"]["EMAIL"] == "clear"
    assert e[(F + "ANALYST", "SALES.CORE.TBL_CUSTOMER")]["masked"]["EMAIL"] == "masked"
    a2 = {}
    for r in a.sensitive_reach("ANALYST_02"):
        if r["path"]:
            a2.setdefault(r["role"], set()).add(r["object"])
    assert a2 == {T + "SALES_MART_READ": {"SALES.MART.VW_CUSTOMER"},
                  "GRP_ANALYSTS": {"SALES.MART.VW_CUSTOMER", "SALES.CORE.TBL_CUSTOMER", "SHARED.LOGGING.TBL_LOGGING"}}
    for u in a.users:  # each role's path is the one reads() gives (the shortest, first reader in bfs order)
        got = {st[1]: a.reads(st) for st in a.starts(u, True)}
        assert all(r["path"] == got[r["role"]].get(r["object"]) for r in a.sensitive_reach(u)), u
    assert a.masked("ENGINEER_01", "SALES.CORE.TBL_CUSTOMER", "EMAIL") == "clear"
    assert a.masked("ANALYST_01", "SALES.CORE.TBL_CUSTOMER", "EMAIL") == "masked"
    assert a.masked("ANALYST_01", "SALES.CORE.TBL_CUSTOMER", "PHONE") == "clear"  # no policy
    a.policies.insert(0, dict(POLICY_NAME="X.Y.MP_TAG", POLICY_KIND="MASKING_POLICY", OBJECT_NAME=None, COLUMN_NAME=None,
                              ARG_COLUMNS=None, TAG_NAME="SNOWFLAKE.CORE.SEMANTIC_CATEGORY",
                              POLICY_BODY=f"IS_ROLE_IN_SESSION('{F}ANALYST')"))
    assert a.masked("ANALYST_01", "SALES.CORE.TBL_CUSTOMER", "EMAIL") == "masked"  # the direct policy wins over a tag one
    del a.policies[0]
    assert a.masked(F + "DEPLOY", "FINANCE.REPORT.TBL_REVENUE") == "clear"  # CURRENT_ROLE() = F_DEPLOY
    assert a.masked("REPORT_01", "FINANCE.REPORT.TBL_REVENUE") == "masked"  # row policy filters
    assert a.clear_for("CASE WHEN IS_ROLE_IN_SESSION('X') OR CURRENT_ROLE() IN ('Y', 'Z') THEN VAL END") == \
        ({"X": "session", "Y": "primary", "Z": "primary"}, True)
    assert a.clear_for("SELECT 1") is None and a.clear_for("DB.S.MY_UDF(VAL)") is None
    assert a.clear_for("ARRAY_CONTAINS(CURRENT_ROLE()::VARIANT, ARRAY_CONSTRUCT('A'))") is None
    assert a.clear_for("IS_DATABASE_ROLE_IN_SESSION('R')") is None
    assert a.clear_for("CURRENT_USER() = 'U' OR IS_ROLE_IN_SESSION('X')")[1] is False
    # a deny-list names the masked roles, never "sees clear": unknown, as is any NOT
    for deny in ("CASE WHEN IS_ROLE_IN_SESSION('X') THEN '***' ELSE VAL END", "CASE WHEN NOT IS_ROLE_IN_SESSION('X') THEN VAL END",
                 "IFF(IS_ROLE_IN_SESSION('A'), SHA2(VAL), VAL)", "CASE WHEN IS_ROLE_IN_SESSION('A') THEN VAL WHEN IS_ROLE_IN_SESSION('B') THEN NULL END"):
        assert a.clear_for(deny) is None, deny
    assert a.clear_for("IFF(IS_ROLE_IN_SESSION('A'), VAL, '***')")[0] == {"A": "session"}
    assert a.clear_for("CASE WHEN CURRENT_ROLE() = 'A' THEN VAL::STRING ELSE '***' END")[0] == {"A": "primary"}
    pl = {p["name"].split(".")[-1]: p for p in map(a.pol, a.policies)}
    assert pl["MP_IP"]["clear"] is None
    assert a.policies_of("FINANCE.REPORT.TBL_REVENUE")["rows"][0]["args"] == "REGION"
    top = a.sensitive_rank()[:2]
    assert {x["object"] for x in top} == {"FINANCE.REPORT.TBL_REVENUE", "FINANCE.REPORT.VW_REVENUE_MONTHLY"}
    assert all(len(x["users"]) == 17 and x["admin"] == ["ADMIN_01", "OPS_01"] for x in top)
    c = next(x for x in a.sensitive_rank() if x["object"] == "SALES.CORE.TBL_CUSTOMER")
    assert c["masked"] == (1, 3) and c["database"] == "SALES" and c["schema"] == "CORE"


def test_users():
    assert {u for u in a.users if a.is_dormant(u)} == {"ANALYST_02", "FIN_12", "FIN_13", "FIN_14"}
    assert [a.status(u) for u in ("ANALYST_01", "ANALYST_02", "FIN_12", "FIN_14")] == ["active", "dormant", "never", "disabled"]
    assert a.login_days("FIN_12") is None and a.login_days("ENGINEER_01") == 0
    a.profile["FIN_12"]["LOGIN_UNKNOWN"] = True  # My access: no last login readable for yourself, not "never"
    assert a.status("FIN_12") == "active" and not a.is_dormant("FIN_12")
    a.profile["FIN_12"]["LOGIN_UNKNOWN"] = False
    ap = {x["user"]: x for x in a.admin_people()}  # ENGINEER_01: EXECUTE TASK, an account-level privilege
    assert list(ap) == ["ADMIN_01", "ENGINEER_01", "OPS_01"] and ap["ENGINEER_01"]["roles"] == []
    assert [pv for pv, _ in ap["ENGINEER_01"]["account"]] == ["EXECUTE TASK"]
    assert a.used_roles("ENGINEER_01")[F + "ANALYST"]["kind"] == "SECONDARY ROLE"
    assert a.search("REVENUE", a.objects + a.roles) == ["FINANCE.REPORT.VW_REVENUE_MONTHLY", "FINANCE.REPORT.TBL_REVENUE"]
    assert a.search("ANALYST_0", a.users)[:2] == ["ANALYST_01", "ANALYST_02"] and a.search("ANALYTS", a.users + a.roles)
    assert a.search("report revenue", a.objects + a.roles) == ["FINANCE.REPORT.TBL_REVENUE", "FINANCE.REPORT.VW_REVENUE_MONTHLY"]  # every word, anywhere
    rv = a.review("FINANCE")
    assert {r["database"] for r in rv} == {"FINANCE"} and all(r["reviewer"] == "" for r in rv)
    assert any(r["user"] == "FIN_14" and r["status"] == "disabled" and r["object"] == "TBL_REVENUE" for r in rv)
    assert any(r["user"] == "OPS_01" and r["privileges"] == "ALL" for r in rv)


def test_rule18_stable():
    """Rule 18's text (part of the Mute key) is the same in every process: READ / WRITE tie on the privilege order."""
    code = "import access as a; a.build(a.fake()); print(sorted(c[3] for c in a.checks() if c[0] == '18'))"
    outs = {subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONHASHSEED": str(i)}, capture_output=True,
                           text=True, cwd=os.path.dirname(os.path.abspath(__file__))).stdout for i in (1, 2, 3, 4)}
    assert len(outs) == 1 and "standard" in outs.pop()


def test_rules():
    rows = a.rule_rows()
    n = {}
    for x in rows:
        n[x["num"]] = n.get(x["num"], 0) + 1
    # old 9 findings for rules 1-5, + F_MARKETING READ inside WRITE (3) and OPS_01 holding SYSADMIN (5)
    assert n == {"1": 2, "2": 2, "3": 3, "4": 1, "5": 3, "6": 3, "7": 4, "8": 1, "9": 1, "10": 17, "11": 2, "12": 1,
                 "13": 1, "14": 1, "15": 1, "16": 3, "17": 4, "18": 3, "19": 2, "20": 1, "21": 1, "22": 1, "23": 4,
                 "24": 1, "25": 1, "26": 1, "27": 1, "28": 1, "29": 1, "30": 1}
    assert set(a.SEVERITY) == set(a.RULES) == {str(i) for i in range(1, 31)}
    low = lambda x: x["num"] in a.LOW_WHEN and x["detail"].endswith("heuristic: behaviour")  # noqa: E731
    assert all(x["severity"] == ("Low" if low(x) else a.SEVERITY[x["num"]]) for x in rows)  # no rule 5 / 9 finding is Critical in the fake data
    assert {x["num"] for x in rows if low(x)} == {"17", "23"}  # read-only by use only, not by name: Low
    assert {x["num"] for x in rows if x["severity"] == "Critical"} == {"7", "26"}
    assert a.BUILD == [F + "DEPLOY"] or "BUILD_ROLES" in os.environ
    by = lambda num: [x for x in rows if x["num"] == num]
    assert {x["detail"].split(":")[0] for x in by("6")} == {"column PHONE", "column BIRTH_DATE", "column CLIENT_IP"}
    assert {x["grantee"] for x in by("7")} == {"ANALYST_02", "FIN_12", "FIN_13", "FIN_14"}
    assert [x["grantee"] for x in by("8")] == ["FIN_14"] and by("8")[0]["same_fix"] == "Rule 7"
    assert by("9")[0]["sql"] == "REVOKE USAGE ON WAREHOUSE WH_SALES_XS FROM ROLE PUBLIC;"
    assert by("9")[0]["affects"] == len(a.users) - 3  # ANALYST_01, ANALYST_02, ENGINEER_01 keep it via F_ANALYST
    assert by("12")[0]["affects"] == 1 and by("13")[0]["affects"] is None and by("13")[0]["impact"] == "—"
    assert by("13")[0]["detail"] == f"holds 1 role: {T}SALES_MART_READ; 0 privileges of its own"
    assert [x["grantee"] for x in by("12")] == ["OPS_01"] and [x["grantee"] for x in by("13")] == [F + "LEGACY_REPORTING"]
    assert by("14")[0]["grantee"] == "GRP_EMEA_ALL" and by("14")[0]["detail"].startswith("10 roles deep")
    assert by("15")[0]["sql"] == f"REVOKE SELECT ON FUTURE TABLES IN SCHEMA SALES.CORE FROM ROLE {T}SALES_CORE_READ;"
    assert {x["grantee"] for x in by("16")} == {"ANALYST_02", "FIN_12", "FIN_13"}  # disabled FIN_14: rule 8
    assert {x["grantee"] for x in by("11")} == {"GRP_ANALYSTS", "GRP_EMEA_ALL"}
    w = {x["grantee"]: x for x in by("10")}
    assert w["ANALYST_01"]["sql"] == f"REVOKE INSERT ON TABLE SHARED.LOGGING.TBL_LOGGING FROM ROLE {T}SHARED_LOGGING_READ;"
    assert "SVC_DEPLOY" not in w and "OWNERSHIP on SALES.MART.VW_CUSTOMER" in w["ENGINEER_01"]["detail"]
    assert by("3")[0]["same_fix"] == "Rule 1" and len(by("3")[0]["paths"]) == 2
    assert all(x["why"] and x["iac"] for x in rows)
    acct = [x for x in rows if x["num"] == "2" and x["path"][-1] == "ACCOUNT"]
    assert acct and acct[0]["detail"] == "MANAGE GRANTS on ACCOUNT"
    assert acct[0]["sql"] == f"REVOKE MANAGE GRANTS ON ACCOUNT FROM ROLE {F}SECURITY;"
    assert len(a.checks()) == len(rows) and a.checks()[0][:3] == (rows[0]["num"], rows[0]["title"], rows[0]["grantee"])


def without(d, edges):
    """d with the grant edges of a fix removed (an OWNERSHIP transfer counts as removed)."""
    gone = {(e["grantee"], e["to"], e["priv"]) for e in edges}
    role = lambda g: g["GRANTED_ON"] == "ROLE" and g["PRIVILEGE"] == "USAGE"
    return d | dict(GRANT=[g for g in d["GRANT"] if (g["GRANTEE_ROLE"], g["OBJECT_NAME"],
                                                     None if role(g) else g["PRIVILEGE"]) not in gone],
                    USER_ROLE=[x for x in d["USER_ROLE"] if (x["USER_NAME"], x["ROLE_NAME"], None) not in gone])


def test_fixes_clear():
    """Applying a finding's fix removes that finding."""
    for num, g in [("10", "ENGINEER_01"), ("10", "FIN_01"), ("11", "GRP_ANALYSTS"), ("17", F + "REPORTING_RO"),
                   ("17", T + "SHARED_LOGGING_READ"), ("7", "ANALYST_02"), ("18", T + "SHARED_LOGGING_READ"),
                   ("19", F + "ENGINEER"), ("20", T + "SALES_PIPELINE_EXECUTE"), ("21", T + "SALES_CORE_EXECUTE"),
                   ("22", F + "SUPPORT"), ("23", F + "MARKETING")]:
        a.build(a.fake())
        f = next(x for x in a.rule_rows() if x["num"] == num and x["grantee"] == g)
        assert f["edges"], (num, g)
        a.build(without(a.fake(), f["edges"]))
        assert not any(x["num"] == num and x["grantee"] == g for x in a.rule_rows()), (num, g, f["sql"])


def test_readonly():
    r = {(x["role"], x["object"]): x for x in a.readonly_writes()}
    assert set(r) == {(F + "REPORTING_RO", "SALES.RAW.TBL_ORDER_RAW"), (F + "MARKETING", "SALES.CLEAN.TBL_ORDER"),
                      (T + "SHARED_LOGGING_READ", "SHARED.LOGGING.TBL_LOGGING"),
                      (F + "FINANCE_REPORTING", "FINANCE.REPORT.TBL_REVENUE")}  # "REPORTING" in the name
    ro = r[(F + "REPORTING_RO", "SALES.RAW.TBL_ORDER_RAW")]
    assert ro["how"] == "both" and ro["inherited"] and ro["holder"] == T + "SALES_RAW_WRITE"
    assert (ro["read_only"], ro["objects"]) == (5, 6) and "INSERT" in ro["privileges"]
    mk = r[(F + "MARKETING", "SALES.CLEAN.TBL_ORDER")]
    assert mk["how"] == "behaviour" and mk["holder"] == T + "SALES_CLEAN_WRITE"
    lg = r[(T + "SHARED_LOGGING_READ", "SHARED.LOGGING.TBL_LOGGING")]
    assert lg["how"] == "name" and not lg["inherited"] and lg["privileges"] == ["INSERT"]
    assert a.readonly_writes(F + "ANALYST") == [] and a.readonly_writes(F + "DEPLOY") == []  # BUILD role excluded
    d = next(x for x in a.rule_rows() if x["num"] == "17" and x["grantee"] == F + "REPORTING_RO")["detail"]
    assert d.startswith("mostly read: 5 of 6 objects read-only; ") and f"via {T}SALES_RAW_WRITE (inherited)" in d
    assert d.endswith("heuristic: both")
    assert sum(x["num"] == "17" for x in a.rule_rows()) == len({x["role"] for x in a.readonly_writes()})  # one per role
    writers = {x for x, pv, p in a.who_can("SHARED.LOGGING.TBL_LOGGING") if pv == "INSERT" and a.from_user(p)}
    assert {"ANALYST_01", "ENGINEER_01"} <= writers


def test_demo_db():
    """test_sql.write writes every table, TAG and POLICY included; snapshot() reads back what fake() holds."""
    import duckdb
    from test_sql import write
    con = duckdb.connect()
    d = a.fake()
    write(con, d)

    lock = threading.Lock()  # snapshot() reads the tables in parallel; one DuckDB connection runs one at a time

    def query(sql):
        with lock:
            cur = con.execute(sql)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    s = a.snapshot(query, "main")
    assert s["run"]["RUN_ID"] == "run-2" and s["run"]["SOURCES"]["tags"] == "ACCOUNT_USAGE"
    assert a.snapshot(query, "main", old=s) is s  # the same run in this shape: kept
    for old in ({k: v for k, v in s.items() if k != "TAG"}, s | {"GRANT": [x | {"RUN_ID": "run-2"} for x in s["GRANT"]]}):
        assert a.snapshot(query, "main", old=old) == s  # a pickle of older code: read again
    for t in a.TABLES + a.OPTIONAL:
        assert [{k: v for k, v in x.items() if k != "RUN_ID"} for x in s[t]] == d[t], t
    con.execute("DROP TABLE TBL_ACCESS_APP")  # a setup from before the table: read as None, then the run is kept
    t = a.snapshot(query, "main")
    assert t["APP"] is None and a.snapshot(query, "main", old=t) is t
    write(con, d)
    seen = []  # a new run finishes while we read: the read starts again on it, never mixes or keeps deleted rows

    def racing(sql):
        with lock:
            seen.append(sql)
            if len(seen) == 3:
                con.execute("UPDATE TBL_ACCESS_RUN SET FINISHED_AT = FINISHED_AT + INTERVAL 2 DAY WHERE RUN_ID = 'run-1'")
        return query(sql)
    assert a.snapshot(racing, "main")["run"]["RUN_ID"] == "run-1"
    con.execute("DROP TABLE TBL_ACCESS_OBJECT_USE")  # a setup from before the table: still loads, no usage
    assert a.snapshot(query, "main")["OBJECT_USE"] is None


def au_grants(sql, plain):
    """A GRANTS_TO_ROLES SELECT (live() or SP_ACCESS_SNAPSHOT) run in DuckDB on rows shaped like the view (bare
    GRANTEE_NAME, NAME, TABLE_CATALOG, TABLE_SCHEMA), made from the GRANT rows plain: tests its qualification."""
    import duckdb
    import pandas as pd
    view = []
    for g in plain:
        o, k, r = g["OBJECT_NAME"], g["GRANTED_ON"], g["GRANTEE_ROLE"]
        p = o.split(".")
        cat, sch, name = (o, None, o) if k == "DATABASE" else p if len(p) == 3 else             (None, None, o) if len(p) == 1 else (p[0], None, p[1])
        view.append(dict(GRANTED_TO="DATABASE_ROLE" if "." in r else "ROLE", GRANTEE_NAME=r.split(".")[-1],
                         PRIVILEGE=g["PRIVILEGE"], GRANTED_ON=k, NAME=name, TABLE_CATALOG=cat, TABLE_SCHEMA=sch,
                         DELETED_ON=None, GRANT_OPTION=False, GRANTED_BY="X"))
    con = duckdb.connect()
    con.execute("CREATE MACRO IFF(c, x, y) AS CASE WHEN c THEN x ELSE y END")
    con.execute("CREATE MACRO ARRAY_CONSTRUCT_COMPACT(a, b, c) AS list_filter([a, b, c], lambda x: x IS NOT NULL)")
    con.register("v", pd.DataFrame(view))
    cur = con.execute(sql.replace("SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES", "v"))
    return [dict(zip([c[0] for c in cur.description], x)) for x in cur.fetchall()]


def fake_snowflake(d, au, info=False):
    """query(sql) answering live()'s SHOW commands from data set d; ACCOUNT_USAGE readable when au (canned rows),
    INFORMATION_SCHEMA DATABASES / SCHEMATA / TABLES views when info (every other INFORMATION_SCHEMA read refused).
    Database roles (DB.ROLE in d) only show up in SHOW DATABASE ROLES, never in SHOW ROLES. As on a real account, the
    grant reads list no Streamlit app grant and no notebook ownership: only SHOW STREAMLITS / NOTEBOOKS (the object
    inventory) and SHOW GRANTS ON STREAMLIT do;
    ACCOUNT_USAGE.TABLES lists the tables and views, all granted already."""
    def apps(g):
        return g["PRIVILEGE"] == "OWNERSHIP" and g["GRANTED_ON"] in ("STREAMLIT", "NOTEBOOK")
    plain = [g for g in d["GRANT"] if not g["IS_FUTURE"] and not apps(g) and g["GRANTED_ON"] != "STREAMLIT"]
    dbr = {g["OBJECT_NAME"] for g in plain if g["GRANTED_ON"] == "DATABASE_ROLE"} |         {g["GRANTEE_ROLE"] for g in plain if "." in g["GRANTEE_ROLE"]}
    roles = sorted(({g["GRANTEE_ROLE"] for g in d["GRANT"]} | {x["ROLE_NAME"] for x in d["USER_ROLE"]}) - dbr)
    dbs = sorted({g["OBJECT_NAME"].split(".")[0] for g in plain if g["GRANTED_ON"] not in ("ROLE", "ACCOUNT", "WAREHOUSE")})
    name = lambda sql: sql.split('"')[1]  # noqa: E731  the first quoted name
    qname = lambda sql: ".".join(sql.split('"')[1::2])  # noqa: E731  "DB"."ROLE" -> DB.ROLE
    schemas = {x: sorted({o.split(".")[1] for o in a_objects(plain) if o.startswith(x + ".")}) for x in dbs}
    tables = [dict(zip(("DATABASE_NAME", "SCHEMA_NAME", "NAME"), g["OBJECT_NAME"].split(".")), OWNER=g["GRANTEE_ROLE"],
                   OWNER_ROLE_TYPE="DATABASE_ROLE" if "." in g["GRANTEE_ROLE"] else "ROLE", KIND=g["GRANTED_ON"])
              for g in plain if g["PRIVILEGE"] == "OWNERSHIP" and g["GRANTED_ON"] in ("TABLE", "VIEW")]
    calls = []

    def files(src, s):  # the FILES rows of one read: one source, one object when the SQL names it
        o = re.findall(r"'([^']*)' AS OBJECT_NAME", s)
        return [dict(x) for x in d.get("FILES") or [] if x["SOURCE"] == src and (not o or x["OBJECT_NAME"] in o)]
    ext = [x for x in d["DEPENDENCY"] if x["DEPENDENCY_TYPE"] == "STAGE_LOCATION"]
    pipes = {x["OBJECT_NAME"]: x for x in d["DEPENDENCY"] if x["DEPENDENCY_TYPE"] == "PIPE_SOURCE"}
    loads = {x["REFERENCED_NAME"]: x["OBJECT_NAME"] for x in d["DEPENDENCY"] if x["DEPENDENCY_TYPE"] == "PIPE_TARGET"}

    def query(sql):
        calls.append(sql)
        s = " ".join(sql.split())
        if "EXTERNAL_TABLE_FILE_REGISTRATION_HISTORY" in s:  # one external table: with ACCOUNT_USAGE's rights
            if not au:
                raise RuntimeError("Object does not exist or not authorized.")
            return files("REGISTRATION", s)
        if "DIRECTORY(@" in s:  # the stage's READ / USAGE is enough
            return files("DIRECTORY", s)
        if s == "SHOW EXTERNAL TABLES IN ACCOUNT":  # the stage as SHOW gives it: @name/path
            return [dict(zip(("database_name", "schema_name", "name"), x["OBJECT_NAME"].split(".")),
                         stage=f"@{x['REFERENCED_NAME']}/orders/") for x in ext]
        if s == "SHOW STAGES IN ACCOUNT":
            return [dict(zip(("database_name", "schema_name", "name"), g["OBJECT_NAME"].split(".")), url="",
                         directory_enabled="Y" if files("DIRECTORY", f"'{g['OBJECT_NAME']}' AS OBJECT_NAME") else "N")
                    for g in plain if g["PRIVILEGE"] == "OWNERSHIP" and g["GRANTED_ON"] == "STAGE"]
        if ".INFORMATION_SCHEMA." in s:  # one database's views; the table functions (tags, policies, history) refused
            view = re.search(r"\.INFORMATION_SCHEMA\.(\w+)", s)[1]
            if not info or "TABLE(" in s or view not in ("DATABASES", "SCHEMATA", "TABLES"):
                raise RuntimeError("Object does not exist or not authorized.")
            if view == "DATABASES":
                return [dict(DATABASE_NAME=None, SCHEMA_NAME=None, NAME=x, OWNER=None, OWNER_ROLE_TYPE=None, TYPE="STANDARD")
                        for x in dbs] + [dict(NAME="SNOWFLAKE", TYPE="IMPORTED DATABASE")]
            if view == "SCHEMATA":
                return [dict(DATABASE_NAME=name(s), SCHEMA_NAME=None, NAME=x, OWNER=None) for x in schemas.get(name(s), [])]
            return [dict(x, OWNER_ROLE_TYPE=None) for x in tables if x["DATABASE_NAME"] == name(s)]
        if "ACCOUNT_USAGE" in s:
            if not au:
                raise RuntimeError("Object does not exist or not authorized.")
            if "ACCOUNT_USAGE.DATABASES " in s + " ":  # database_list: every database, a share too
                return [dict(NAME=x, OWNER=None, OWNER_ROLE_TYPE=None, TYPE="STANDARD") for x in dbs] + [
                    dict(NAME="SNOWFLAKE", TYPE="IMPORTED DATABASE")]
            if "ACCOUNT_USAGE.SCHEMATA " in s + " " and " AS DB," in s:  # the schema list for SHOW FUTURE GRANTS
                return [dict(DB=x, SC=c) for x in dbs for c in schemas[x]]
            if "LIMIT 1" in s:
                return [{"1": 1}]
            if "'USE' AS PART" in s:  # history_sql: object use and activity in one read, the other part's columns NULL
                return ([dict(dict.fromkeys(a.ACT_COLS), **x, PART="USE") for x in d["OBJECT_USE"]] +
                        [dict(dict.fromkeys(a.USE_COLS), **x, PART="ACT") for x in d["ACTIVITY"]])
            if "'COPY' AS HOW" in s:  # lineage_cols_sql
                return [dict(x) for x in d["LINEAGE"]]
            if "OBJECT_MODIFIED_BY_DDL" in s:  # activity_sql: before QUERY_HISTORY, which it joins
                return [dict(x) for x in d["ACTIVITY"]]
            if "PIPE_CATALOG AS DB" in s:  # the names as the COPY text has them: short, lower case
                return [dict(zip(("DB", "SC", "NAME"), p.split(".")), STAGE=x["REFERENCED_NAME"].split(".")[-1].lower(),
                             TARGET=".".join(loads.get(p, "").split(".")[1:]).lower() or None) for p, x in pipes.items()]
            if "STAGE_CATALOG AS DB" in s:
                return [dict(zip(("DB", "SC", "NAME"), g["OBJECT_NAME"].split(".")), URL=None)
                        for g in plain if g["PRIVILEGE"] == "OWNERSHIP" and g["GRANTED_ON"] == "STAGE"]
            if "ACCOUNT_USAGE.COPY_HISTORY " in s:
                return files("COPY", s)
            if "ACCOUNT_USAGE.PIPE_USAGE_HISTORY " in s:
                return files("PIPE", s)
            if "ACCOUNT_USAGE.GRANTS_TO_ROLES " in s + " ":
                return au_grants(s, plain)
            if "ACCOUNT_USAGE.TABLES " in s + " ":  # the object inventory: owner and kind of each table and view
                return [dict(x) for x in tables]
            me = re.search(r"(?:GRANTEE_NAME|AND NAME) = '([^']*)'", s)  # mine(): one user's rows
            if me and "ACCOUNT_USAGE.GRANTS_TO_USERS " in s + " ":
                return [{"ROLE": x["ROLE_NAME"]} for x in d["USER_ROLE"] if x["USER_NAME"] == me[1]]
            if me and "ACCOUNT_USAGE.USERS " in s + " ":
                return [{k: v for k, v in x.items() if k != "USER_NAME"} for x in d["USER"] if x["USER_NAME"] == me[1]]
            for view, rows in (("GRANTS_TO_USERS", d["USER_ROLE"]), ("USERS", d["USER"]),
                               ("QUERY_HISTORY", d["USAGE"]), ("TAG_REFERENCES", d["TAG"]), ("POLICY_REFERENCES", d["POLICY"]),
                               ("ACCESS_HISTORY", d["OBJECT_USE"]),
                               ("OBJECT_DEPENDENCIES", [x for x in d["DEPENDENCY"] if x["DEPENDENCY_TYPE"] not in a.LINK_TYPES]),
                               ("COLUMNS", d["COLUMN"]), ("STREAMS", [dict(STREAM=x["STREAM_NAME"], TABLE_NAME=x["SOURCE_NAME"],
                                                                            SOURCE_TYPE=x["SOURCE_TYPE"]) for x in d["STREAM"]])):
                if f"ACCOUNT_USAGE.{view} " in s + " ":
                    return [dict(x) for x in rows]
            raise AssertionError(s)
        if s.startswith("SELECT CURRENT_TIMESTAMP()"):
            return [{"T": "2026-11-03 10:00"}]
        if s.startswith("SELECT CURRENT_DATABASE()"):
            return [{"D": None}]
        if s == "USE SECONDARY ROLES ALL":
            return []
        if s == "SHOW ROLES":
            return [{"name": r} for r in roles]
        if s.startswith("SHOW GRANTS TO ROLE"):  # a database role comes back quoted, "DB"."ROLE"
            return [{"privilege": g["PRIVILEGE"], "granted_on": g["GRANTED_ON"], "granted_to": "ROLE", "grant_option": "false",
                     "name": '"' + g["OBJECT_NAME"].replace(".", '"."') + '"' if g["GRANTED_ON"] == "DATABASE_ROLE"
                     else g["OBJECT_NAME"]} for g in plain if g["GRANTEE_ROLE"] == name(s)]
        if s.startswith("SHOW DATABASE ROLES IN DATABASE"):
            return [{"name": r.split(".", 1)[1]} for r in sorted(dbr) if r.startswith(name(s) + ".")]
        if s.startswith("SHOW GRANTS TO DATABASE ROLE"):
            return [{"privilege": g["PRIVILEGE"], "granted_on": g["GRANTED_ON"], "name": g["OBJECT_NAME"],
                     "granted_to": "DATABASE_ROLE", "grant_option": "false"} for g in plain if g["GRANTEE_ROLE"] == qname(s)]
        if s.startswith("SHOW GRANTS OF ROLE"):
            return [{"grantee_name": x["USER_NAME"], "granted_to": "USER"} for x in d["USER_ROLE"] if x["ROLE_NAME"] == name(s)]
        if s.startswith("DESCRIBE STREAMLIT"):
            return [{("root_location" if k == "SOURCE_LOCATION" else k.lower()): v for k, v in x.items() if k != "APP_NAME"}
                    for x in d.get("APP") or [] if x["APP_NAME"] == qname(s)]
        if s.startswith("SHOW GRANTS ON STREAMLIT"):
            return [{"privilege": g["PRIVILEGE"], "granted_on": "STREAMLIT", "name": g["OBJECT_NAME"], "grant_option": "false",
                     "granted_to": "DATABASE_ROLE" if "." in g["GRANTEE_ROLE"] else "ROLE",
                     "grantee_name": g["GRANTEE_ROLE"].split(".")[-1]} for g in d["GRANT"]
                    if not g["IS_FUTURE"] and g["GRANTED_ON"] == "STREAMLIT" and g["OBJECT_NAME"] == qname(s)]
        if s == "SHOW DATABASES":
            return [{"name": x, "kind": "STANDARD"} for x in dbs] + [{"name": "SNOWFLAKE", "kind": "IMPORTED DATABASE"}]
        if s.startswith("SHOW SCHEMAS IN DATABASE"):
            return [{"name": x} for x in sorted({o.split(".")[1] for o in a_objects(plain) if o.startswith(name(s) + ".")})
                    ] + [{"name": "INFORMATION_SCHEMA"}]
        if s.startswith("SHOW FUTURE GRANTS IN SCHEMA"):
            where = ".".join(s.split('"')[1::2]) + "."
            return [{"grantee_name": g["GRANTEE_ROLE"], "privilege": g["PRIVILEGE"], "grant_on": g["GRANTED_ON"],
                     "name": g["OBJECT_NAME"], "grant_to": "ROLE"} for g in d["GRANT"]
                    if g["IS_FUTURE"] and g["OBJECT_NAME"].startswith(where)]
        if s.startswith("SHOW FUTURE GRANTS IN DATABASE"):
            return []
        if s == "SHOW USERS":
            return [{k.lower(): ("" if v is None else v) for k, v in x.items()} | {"name": x["USER_NAME"]} for x in d["USER"]]
        if s in ("SHOW STREAMLITS IN ACCOUNT", "SHOW NOTEBOOKS IN ACCOUNT"):
            return [dict(zip(("database_name", "schema_name", "name"), g["OBJECT_NAME"].split(".")), owner=g["GRANTEE_ROLE"],
                         owner_role_type="ROLE") for g in d["GRANT"] if apps(g) and s.split()[1].startswith(g["GRANTED_ON"])]
        if s == "SHOW STREAMS IN ACCOUNT":
            return [dict(zip(("database_name", "schema_name", "name"), x["STREAM_NAME"].split(".")),
                         table_name=x["SOURCE_NAME"], source_type=x["SOURCE_TYPE"]) for x in d["STREAM"]]
        raise AssertionError(s)
    return query, calls


def a_objects(grants):
    return {g["OBJECT_NAME"] for g in grants if g["OBJECT_NAME"].count(".") >= 1 and g["GRANTED_ON"] not in a.ROLE_ON}


def test_each():
    """SHOW statements run SHOW_THREADS at a time, answers in order, a failure as its exception."""
    def query(sql):
        if sql == "bad":
            raise ValueError("no")
        return [{"sql": sql}]
    got = a.each(query, ["a", "bad", "c"] * 20)
    assert [g if isinstance(g, Exception) else g[0]["sql"] for g in got][:3] == ["a", got[1], "c"]
    assert isinstance(got[1], ValueError) and len(got) == 60


def test_switches():
    """HIERARCHY=0 skips the rules that walk role paths (a.WALKS) and lists them as skipped; ACTIVITY=0 reads nothing
    from ACCESS_HISTORY (objects mode: no OBJECT_USE / ACTIVITY table; Direct mode: no probe) and skips rules 24-28.
    At the defaults nothing is skipped and every rule has a finding."""
    d = a.fake()
    a.build(d)
    every = {c[0] for c in a.checks()}
    assert a.skipped_rules() == {} and every == set(a.RULES)
    old = a.HIERARCHY_ON, a.ACTIVITY_ON
    try:
        a.HIERARCHY_ON = False
        a.build(d)
        got, skip = {c[0] for c in a.checks()}, a.skipped_rules()
        assert skip == dict.fromkeys(sorted(a.WALKS, key=int), a.SKIP_HIERARCHY), skip
        assert got == every - a.WALKS and "6" in got, sorted(got, key=int)
        assert all(x["affects"] is None for x in a.rule_rows() if x["edges"])  # who loses access needs a walk too
        assert a.access_of("ENGINEER_01", True)  # pages still walk
        a.HIERARCHY_ON, a.ACTIVITY_ON = True, False
        sent = []

        def query(sql):
            sent.append(sql)
            if ".TBL_ACCESS_RUN " in sql:
                return [{"RUN_ID": "r1", "FINISHED_AT": "2026-11-03 10:00", "SOURCES": '{"activity": "ACCOUNT_USAGE"}',
                         "NOTES": "{}"}]
            return [dict(x) for x in d[re.search(r"TBL_ACCESS_(\w+) WHERE", sql)[1]]]
        s = a.snapshot(query, "D.S")
        assert not [x for x in sent if "OBJECT_USE" in x or "TBL_ACCESS_ACTIVITY" in x]
        assert s["ACTIVITY"] == s["OBJECT_USE"] == [] and s["run"]["SOURCES"]["activity"] == "SKIPPED"
        a.build(s)
        assert a.act_state() == (False, a.SKIP_ACTIVITY) and a.use_state() == (False, a.SKIP_ACTIVITY)
        assert a.skipped_rules() == dict.fromkeys(sorted(a.ACTIVITY_RULES, key=int), a.SKIP_ACTIVITY)
        assert not {c[0] for c in a.checks()} & a.ACTIVITY_RULES
        show, calls = fake_snowflake(d, False)
        s = a.live(show)
        assert not [c for c in calls if "ACCESS_HISTORY" in c or "SESSIONS" in c], calls
        assert s["run"]["SOURCES"]["activity"] == s["run"]["SOURCES"]["object_use"] == "SKIPPED"
        assert s["run"]["NOTES"]["activity"] == a.SKIP_ACTIVITY
        import cache
        assert cache.name("direct").endswith("_noactivity")
    finally:
        a.HIERARCHY_ON, a.ACTIVITY_ON = old
        a.build(d)
    import cache
    assert not cache.name("direct").endswith("_noactivity")


def test_timeout():
    """A statement past STATEMENT_TIMEOUT: sf.rows says which step and how to give it longer, in minutes."""
    import sf

    class Cur:
        def execute(self, sql, **kw):
            self.kw = kw
            raise RuntimeError("000630 (57014): Statement reached its statement or warehouse timeout of 300 second(s) "
                               "and was canceled.")
    cur, old = Cur(), a.STATEMENT_TIMEOUT
    conn = type("Conn", (), {"cursor": lambda self: cur})()
    a.STATEMENT_TIMEOUT = 300  # the default, whatever .env says
    try:
        sf.rows(conn, f"SELECT 1 FROM {a.AU}.ACCESS_HISTORY")
        raise AssertionError("no timeout")
    except TimeoutError as e:
        assert str(e) == (f"{a.AU}.ACCESS_HISTORY: stopped after 5 min (STATEMENT_TIMEOUT=300); set "
                          "STATEMENT_TIMEOUT=600 for 10 minutes"), e
    assert cur.kw == {"_statement_params": {"STATEMENT_TIMEOUT_IN_SECONDS": 300}}
    try:  # the CALL goes without the limit (the procedure limits its own statements), so its timeout is not the app's
        sf.rows(conn, "CALL D.S.SP_ACCESS_SNAPSHOT('AUTO')")
        raise AssertionError("no timeout")
    except TimeoutError as e:
        assert cur.kw == {} and str(e) == ("CALL D.S.SP_ACCESS_SNAPSHOT('AUTO'): stopped after 5 min by the warehouse "
                                           "or account STATEMENT_TIMEOUT_IN_SECONDS, not the app's STATEMENT_TIMEOUT: "
                                           "an admin can raise it"), e
    try:
        assert a.timeout_hint("timeout of 120 second(s)").startswith("stopped after 2 min by the warehouse")
        a.STATEMENT_TIMEOUT = 90
        assert a.timeout_hint("timeout of 90 second(s)") == ("stopped after 1.5 min (STATEMENT_TIMEOUT=90); set "
                                                             "STATEMENT_TIMEOUT=180 for 3 minutes")
        a.STATEMENT_TIMEOUT = 0
        assert a.timeout_hint("reached its statement or warehouse timeout") == (
            "stopped by the warehouse or account STATEMENT_TIMEOUT_IN_SECONDS, not the app's STATEMENT_TIMEOUT: an "
            "admin can raise it")
    finally:
        a.STATEMENT_TIMEOUT = old


def test_lineage():
    """OBJECT_DEPENDENCIES: a view on a view on a table as a tree both ways, a dropped view left out, a table this data
    lacks kept and marked, a cycle cut; rule 30 flags a reader of a view on sensitive data who can't read the table,
    not one whose sensitive columns are all masked; an older setup without the table says so."""
    d = a.fake()
    a.build(d)
    up = a.lineage("HR.PAYROLL.VW_PAY_YEAR")["up"]
    assert [x["name"] for x in up["children"]] == ["HR.PAYROLL.VW_PAY_MONTH"]
    assert [x["name"] for x in up["children"][0]["children"]] == ["HR.PAYROLL.TBL_PAY_00"]
    down = a.lineage("SALES.CORE.TBL_CUSTOMER")["down"]
    assert [x["name"] for x in down["children"]] == ["SALES.MART.VW_CUSTOMER", "SALES.PIPELINE.STR_CUSTOMER"]  # VW_GONE: dropped
    fx = next(x for x in a.lineage("FINANCE.REPORT.VW_REVENUE_MONTHLY")["up"]["children"] if x["name"] == "FINANCE.REF.TBL_FX_RATE")
    assert not fx["known"] and fx["type"] == "TABLE"
    chain, n = [], a.lineage("SALES.MART.VW_CUSTOMER")["up"]  # every level, a definition then copies, to the stage
    while n["children"]:
        n = n["children"][0]
        chain.append((n["name"], n["defined"], (n["copy"] or {}).get("types")))
    assert chain == [("SALES.CORE.TBL_CUSTOMER", True, None), ("SALES.CLEAN.TBL_ORDER", False, ["MERGE"]),
                     ("SALES.RAW.TBL_ORDER_RAW", False, ["INSERT"]), ("SALES.PIPELINE.PIPE_ORDER_RAW", True, None),
                     ("SALES.PIPELINE.STG_LANDING", True, None)], chain  # the pipe that loads the raw orders, on its stage
    raw = a.lineage("SALES.RAW.TBL_ORDER_RAW")["up"]["children"]
    assert [(x["name"], x["defined"]) for x in raw] == [("SALES.PIPELINE.PIPE_ORDER_RAW", True),
                                                        ("SALES.PIPELINE.STG_LANDING", False)], raw  # and the COPY from the stage
    ext = a.lineage("SALES.RAW.EXT_ORDER_FILES")["up"]["children"]
    assert [(x["name"], x["defined"]) for x in ext] == [("SALES.PIPELINE.STG_LANDING", True)], ext  # an external table on its stage
    assert not [x for x in a.acts if x["ACTION"] in a.HOPS]  # copy and join hops are no activity: the Activity tabs never see them
    into = a.moved_from["SALES.CORE.TBL_CUSTOMER"]  # the merge copied from orders, only joined the changes table
    assert not into["SALES.CLEAN.TBL_ORDER"]["joined"] and into["SALES.PIPELINE.TBL_CUSTOMER_CHANGES"]["joined"]
    assert not a.late("SALES.PIPELINE.TBL_CUSTOMER_CHANGES", "SALES.CORE.TBL_CUSTOMER")  # a joined table feeds no rows
    old = [x for x in d["ACTIVITY"] if x["ACTION"] not in a.HOPS]  # a read from before joins were told apart: read again whole
    assert a.activity_start(old, "2026-11-02", "2026-12-02 21:00")[:2] == ([], a.day("2026-11-02") - a.timedelta(days=a.ACTIVITY_DAYS))
    assert a.activity_start(old, "2026-11-02", "now")[:2] == ([], a.day("2026-11-02") - a.timedelta(days=a.ACTIVITY_DAYS))
    cols = a.lineage("SALES.CORE.TBL_CUSTOMER")["columns"]  # column lineage: copied in, read through the view
    assert [(r["way"], r["level"], r["start"], r["at"], r["column"], r["other"], r["other_column"], r["how"], r["sensitive"])
            for r in cols] == [  # followed to both ends: EMAIL back to the raw orders, PHONE ends at the clean ones
        ("in", 1, "EMAIL", "SALES.CORE.TBL_CUSTOMER", "EMAIL", "SALES.CLEAN.TBL_ORDER", "CUSTOMER_EMAIL", "COPY", True),
        ("in", 2, "EMAIL", "SALES.CLEAN.TBL_ORDER", "CUSTOMER_EMAIL", "SALES.RAW.TBL_ORDER_RAW", "EMAIL", "COPY", False),
        ("in", 1, "PHONE", "SALES.CORE.TBL_CUSTOMER", "PHONE", "SALES.CLEAN.TBL_ORDER", "PHONE", "COPY", True),
        ("out", 1, "CUSTOMER_ID", "SALES.CORE.TBL_CUSTOMER", "CUSTOMER_ID", "SALES.MART.VW_CUSTOMER", None, "READ", False),
        ("out", 1, "EMAIL", "SALES.CORE.TBL_CUSTOMER", "EMAIL", "SALES.MART.VW_CUSTOMER", None, "READ", True)], cols
    down = a.lineage("SALES.RAW.TBL_ORDER_RAW")["columns"]  # downstream to the end: raw EMAIL -> clean -> customer -> view
    assert [(r["level"], r["start"], r["other"], r["other_column"]) for r in down if r["start"] == "EMAIL"] == [
        (1, "EMAIL", "SALES.CLEAN.TBL_ORDER", "CUSTOMER_EMAIL"), (2, "EMAIL", "SALES.CORE.TBL_CUSTOMER", "EMAIL"),
        (3, "EMAIL", "SALES.MART.VW_CUSTOMER", None)], down
    # maybe sensitive: untagged columns copied into a tagged one (raw and clean email), or from one (a report copy)
    assert a.maybe_sens() == {("SALES.CLEAN.TBL_ORDER", "CUSTOMER_EMAIL"): dict(way="into", column="SALES.CORE.TBL_CUSTOMER.EMAIL"),
                              ("SALES.CLEAN.TBL_ORDER", "PHONE"): dict(way="into", column="SALES.CORE.TBL_CUSTOMER.PHONE"),
                              ("SALES.RAW.TBL_ORDER_RAW", "EMAIL"): dict(way="into", column="SALES.CORE.TBL_CUSTOMER.EMAIL")}
    assert [r["marks"] for r in down if r["start"] == "EMAIL"] == [
        dict(start="maybe", column="maybe", other="maybe"), dict(start="maybe", column="maybe", other="sensitive"),
        dict(start="maybe", column="sensitive", other=None)]
    sql = a.lineage_sql("SALES.CORE.TBL_CUSTOMER")  # GET_LINEAGE up and down: the object, then each column
    assert "GET_LINEAGE('SALES.CORE.TBL_CUSTOMER', 'TABLE', 'DOWNSTREAM', 5)" in sql
    assert "GET_LINEAGE('SALES.CORE.TBL_CUSTOMER.EMAIL', 'COLUMN', 'UPSTREAM', 5)); -- sensitive" in sql
    assert "GET_LINEAGE('SALES.CLEAN.TBL_ORDER.PHONE', 'COLUMN', 'UPSTREAM', 5)); -- maybe sensitive" in a.lineage_sql("SALES.CLEAN.TBL_ORDER")
    d = a.fake()
    d["LINEAGE"].append(dict(OBJECT_NAME="SALES.MART.TBL_REPORT", COLUMN_NAME="MAIL", SOURCE_NAME="SALES.CORE.TBL_CUSTOMER",
                             SOURCE_COLUMN="EMAIL", HOW="COPY", LAST_USED="2026-11-02 07:00"))
    a.build(d)
    assert a.maybe_sens()[("SALES.MART.TBL_REPORT", "MAIL")] == dict(way="from", column="SALES.CORE.TBL_CUSTOMER.EMAIL")
    a.build(a.fake())
    old = [dict(OBJECT_NAME="X", COLUMN_NAME="C", SOURCE_NAME="Y", SOURCE_COLUMN="D", HOW="COPY", LAST_USED="2026-10-30 08:00"),
           dict(OBJECT_NAME="X", COLUMN_NAME="E", SOURCE_NAME="Y", SOURCE_COLUMN="F", HOW="COPY", LAST_USED="2026-08-01 08:00")]
    old.append(dict(OBJECT_NAME="X", COLUMN_NAME=None, SOURCE_NAME="Y", SOURCE_COLUMN=None, HOW="JOIN", LAST_USED="2025-10-01 08:00"))
    keep, since = a.lineage_start(old, "2026-11-02 07:00", "2026-12-03")[:2]  # LINEAGE_DAYS: out of the year dropped, its newest day read again
    assert keep == old[:2] and since.isoformat() == "2026-10-29", (keep, since)
    assert a.lineage_start(old[:2], "2026-11-02 07:00", "2026-12-03")[0] == old[:2]  # no JOIN row of its own: still kept
    assert a.lineage_start(old, "2026-11-02 07:00", None)[:2] == ([], a.day("2025-11-02"))  # before HOPS_SINCE: read the year again
    new = [dict(old[0], LAST_USED="2026-11-01 09:00")]
    assert a.lineage_merge(keep[:1], new) == new  # one row per hop, the latest time
    older = a.moved_from["FINANCE.REPORT.TBL_REVENUE"]["SALES.CLEAN.TBL_ORDER"]  # a copy before the activity window
    assert older["older"] and older["last"] == "2026-05-10 02:00" and not older["roles"]
    x = a.lineage("SALES.MART.VW_CUSTOMER")["exposed"]
    assert [(e["object"], e["columns"]) for e in x] == [("SALES.CORE.TBL_CUSTOMER", ["BIRTH_DATE", "PHONE"])], x
    f = [c for c in a.checks() if c[0] == "30"]
    assert f == [("30", a.RULES["30"][0], F + "LEGACY_REPORTING", "reads SALES.MART.VW_CUSTOMER, built on sensitive "
                  "SALES.CORE.TBL_CUSTOMER, but cannot read SALES.CORE.TBL_CUSTOMER (in clear: BIRTH_DATE, PHONE)",
                  [F + "LEGACY_REPORTING", T + "SALES_MART_READ", "SALES.MART.VW_CUSTOMER"])], f
    loop = dict(d, DEPENDENCY=d["DEPENDENCY"] + [dict(OBJECT_NAME="HR.PAYROLL.VW_PAY_MONTH", OBJECT_TYPE="VIEW",
                REFERENCED_NAME="HR.PAYROLL.VW_PAY_YEAR", REFERENCED_TYPE="VIEW", DEPENDENCY_TYPE="BY_NAME")])
    a.build(loop)
    m = a.lineage("HR.PAYROLL.VW_PAY_YEAR")["up"]["children"][0]
    assert [(x["name"], x["cycle"]) for x in m["children"]] == [("HR.PAYROLL.TBL_PAY_00", False), ("HR.PAYROLL.VW_PAY_YEAR", True)]
    masked = dict(d, POLICY=d["POLICY"] + [dict(POLICY_NAME="P.M", POLICY_KIND="MASKING_POLICY", OBJECT_NAME="SALES.CORE.TBL_CUSTOMER",
                  COLUMN_NAME=c, ARG_COLUMNS=None, TAG_NAME=None, POLICY_BODY="'***'") for c in ("BIRTH_DATE", "PHONE")])
    a.build(masked)
    assert not [c for c in a.checks() if c[0] == "30"] and not a.lineage("SALES.MART.VW_CUSTOMER")["exposed"]
    a.build(dict(d, DEPENDENCY=None))
    ok, why = a.dep_state()
    assert not ok and "TBL_ACCESS_DEPENDENCY" in why and not a.lineage("SALES.MART.VW_CUSTOMER")["up"]["children"]
    assert a.skipped_rules().get("30", "").startswith("not read")  # not read is not passing
    a.build(d)


def test_live():
    """live() without ACCOUNT_USAGE (SHOW fallback) and with it gives the same lookups as the data it read; writes nothing."""
    d = a.fake()
    a.build(d)
    want = (sorted(a.role_grants), sorted(a.user_grants), sorted(a.privs), a.users[:], dict(a.profile))
    links = [x for x in d["DEPENDENCY"] if x["DEPENDENCY_TYPE"] in a.LINK_TYPES]
    for au, info in ((False, False), (False, True), (True, False)):  # SHOW, INFORMATION_SCHEMA, ACCOUNT_USAGE
        query, calls = fake_snowflake(d, au, info)
        s = a.live(query)
        level = "ACCOUNT_USAGE" if au else "INFORMATION_SCHEMA" if info else "SHOW"
        src = s["run"]["SOURCES"]
        assert src["schemas"] == level and any(c.startswith("SHOW SCHEMAS IN DATABASE") for c in calls) == (level == "SHOW")
        assert (level in src["objects"].split(" + ")) and any(".INFORMATION_SCHEMA.TABLES" in c for c in calls) == info, src
        assert ("TABLES: INFORMATION_SCHEMA (" in (s["run"]["NOTES"].get("objects") or "")) == info  # why the lower level
        if level != "ACCOUNT_USAGE":  # the schema list says why it is not from ACCOUNT_USAGE; the probe saves the reads
            assert s["run"]["NOTES"]["schemas"].startswith("SNOWFLAKE.ACCOUNT_USAGE.DATABASES not readable")
            assert not [c for c in calls if "ACCOUNT_USAGE." in c and "LIMIT 1" not in c], calls
        n = sum("INFORMATION_SCHEMA.DATABASES" in c for c in calls)  # one wave over at most 5 databases, shared
        assert src["objects"].startswith("ACCOUNT_USAGE") == au and (n == 0 if au else 0 < n <= 5), (src, n)
        assert not [c for c in calls if re.match(r"\s*(INSERT|CREATE|UPDATE|DELETE|MERGE|DROP|ALTER|GRANT|CALL)", c, re.I)]
        src = s["run"]["SOURCES"]
        assert src["grants"] == src["users"] == ("ACCOUNT_USAGE" if au else "SHOW") and src["future_grants"] == "SHOW"
        assert sum(g["IS_FUTURE"] for g in s["GRANT"]) == 2  # SELECT and the owner's OWNERSHIP on future tables
        a.build(s)
        assert (sorted(a.role_grants), sorted(a.user_grants), sorted(a.privs), a.users, dict(a.profile)) == want, au
        assert a.role_kind("HR.SC_R_PEOPLE") == "database" and "HR.SC_R_PEOPLE" not in a.objects
        sql = " ".join(c for c in calls if "GRANTS_TO_ROLES" in c and "LIMIT 1" not in c)
        assert ("GRANTED_TO IN ('ROLE', 'DATABASE_ROLE')" in sql) == au  # the database role grantee qualified in SQL
        assert any(c.startswith('SHOW GRANTS TO DATABASE ROLE "HR"."SC_R_PEOPLE"') for c in calls) != au
        if not au:  # tags and policies: per-object INFORMATION_SCHEMA, every object skipped here, the run still loads
            assert src["tags"] == src["policies"] == "INFORMATION_SCHEMA" and "skipped" in s["run"]["NOTES"]["tags"]
            assert src["usage"] == "UNAVAILABLE" and s["STREAM"] == d["STREAM"]
            assert src["dependencies"] == "UNAVAILABLE" and s["DEPENDENCY"] == []  # no stage links without ACCOUNT_USAGE or a deep read
            assert src["stage_links"] == src["files"] == "UNAVAILABLE", s["run"]["NOTES"].get("files")  # not deep: no SHOW
            assert s["FILES"] == [] and "ACCOUNT_USAGE not read" in s["run"]["NOTES"]["files"]
        else:
            assert s["TAG"] == d["TAG"] and s["POLICY"] == d["POLICY"] and s["USAGE"] == d["USAGE"]
            assert s["DEPENDENCY"] == [x for x in d["DEPENDENCY"] if x["DEPENDENCY_TYPE"] != "STAGE_LOCATION"] and src["dependencies"] == "ACCOUNT_USAGE"  # stage links: a deep read
            assert src["stage_links"] == src["files"] == "ACCOUNT_USAGE", s["run"]["NOTES"]  # not deep: COPY and PIPE only
            assert sorted(map(str, s["FILES"])) == sorted(map(str, [x for x in d["FILES"] if x["SOURCE"] in ("COPY", "PIPE")]))
            assert src["files_from"] == "2025-11-03"
            assert any("TASK_HISTORY" in c for c in calls if "OBJECT_MODIFIED_BY_DDL" in c)  # run by a task
            assert s["COLUMN"] == d["COLUMN"] and src["columns"] == "ACCOUNT_USAGE"
            assert s["STREAM"] == d["STREAM"] and src["streams"] == "ACCOUNT_USAGE", s["run"]["NOTES"].get("streams")
            assert sorted(map(str, s["LINEAGE"])) == sorted(map(str, d["LINEAGE"])) and src["lineage"] == "ACCOUNT_USAGE"
            assert s["OBJECT_USE"] == d["OBJECT_USE"] and src["object_use"] == "ACCOUNT_USAGE"
            assert s["ACTIVITY"] == d["ACTIVITY"] and src["activity"] == "ACCOUNT_USAGE"
            sql = next(c for c in calls if "OBJECT_MODIFIED_BY_DDL" in c)
            assert f"'{a.QUERY_TAG}'" in sql and "'2026-09-04 00:00:00 +00:00'::TIMESTAMP_TZ" in sql and "SESSIONS" in sql  # 60 days before 11-03
            assert sql.count("ACCOUNT_USAGE.ACCESS_HISTORY") == 1 and "'USE' AS PART" in sql  # one scan for both
            assert not [c for c in calls if "ACCESS_HISTORY" in c and "LIMIT 1" not in c and c != sql
                        and "'COPY' AS HOW" not in c]  # column lineage: its own read, only the days it lacks

            def shared_fails(sql):  # the shared read fails: each step reads on its own, the same rows
                if "'USE' AS PART" in sql:
                    raise RuntimeError("SQL compilation error")
                return query(sql)
            calls.clear()
            t = a.live(shared_fails)
            assert t["OBJECT_USE"] == d["OBJECT_USE"] and t["ACTIVITY"] == d["ACTIVITY"]
            assert t["run"]["SOURCES"]["object_use"] == t["run"]["SOURCES"]["activity"] == "ACCOUNT_USAGE"
            assert len([c for c in calls if "ACCESS_HISTORY" in c and "LIMIT 1" not in c and "'COPY' AS HOW" not in c]) == 2, calls

            def shared_slow(sql):  # a timeout: no read apart (the same scan under the same limit), both steps say so
                if "'USE' AS PART" in sql:
                    raise TimeoutError(f"{a.AU}.ACCESS_HISTORY: {a.timeout_hint()}")
                return query(sql)
            calls.clear()
            t = a.live(shared_slow)
            assert t["run"]["SOURCES"]["object_use"] == t["run"]["SOURCES"]["activity"] == "UNAVAILABLE"
            assert all("STATEMENT_TIMEOUT" in t["run"]["NOTES"][k] for k in ("object_use", "activity")), t["run"]["NOTES"]
            assert not [c for c in calls if "ACCESS_HISTORY" in c and "LIMIT 1" not in c and "'COPY' AS HOW" not in c], calls
            calls.clear()
            old = [x for x in d["ACTIVITY"] if x["DAY"] < "2026-10-20"]  # an earlier read: only the days it lacks
            lin = [x for x in d["LINEAGE"] if x["HOW"] != "JOIN"]  # an account without a join-only hop: still only new days
            s = a.live(query, old, None, lin, a.BASE_SINCE + " 07:00")
            sql = next(c for c in calls if "OBJECT_MODIFIED_BY_DDL" in c)
            assert "'2026-10-18 00:00:00 +00:00'::TIMESTAMP_TZ" in sql and s["ACTIVITY"][:3] == [x for x in old if x["DAY"] < "2026-10-18"][:3]
            assert "'2025-" not in next(c for c in calls if "'COPY' AS HOW" in c)
        assert au or (src["object_use"] == src["activity"] == "UNAVAILABLE" and s["OBJECT_USE"] == s["ACTIVITY"] == [])
    query, calls = fake_snowflake(d, True)

    def probe_slow(sql):  # a probe that timed out is a busy warehouse: the view is still read, no SHOW per role
        if "LIMIT 1" in sql and "GRANTS_TO_ROLES" in sql:
            raise TimeoutError("timeout")
        return query(sql)
    t = a.live(probe_slow)
    assert t["run"]["SOURCES"]["grants"] == "ACCOUNT_USAGE" and not any(c.startswith("SHOW GRANTS TO ROLE") for c in calls)

    def no_warehouse(sql):  # every SELECT fails, SHOW would work: the load stops at once with the reason
        if sql.startswith("SELECT 1 FROM"):
            raise RuntimeError("000606 (57P03): No active warehouse selected in the current session.")
        return query(sql)
    calls.clear()
    try:
        a.live(no_warehouse)
        raise AssertionError("loaded without a warehouse")
    except RuntimeError as e:
        assert "000606" in str(e) and not any(c.startswith("SHOW GRANTS") for c in calls)
    # SP_ACCESS_SNAPSHOT's copy of that SELECT (sql/1_setup.sql grants()) qualifies the same way
    setup = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql", "1_setup.sql"), encoding="utf-8").read()
    sel = re.search(r"SELECT '\{run_id\}', (IFF\(GRANTED_TO = 'DATABASE_ROLE'.*?GRANTED_TO IN \('ROLE', 'DATABASE_ROLE'\))",
                    setup, re.S).group(1).replace("{AU}", a.AU)
    plain = [g for g in d["GRANT"] if not g["IS_FUTURE"]]
    got = au_grants("SELECT " + sel, plain)
    key = lambda x: tuple(x.values())[:4]  # noqa: E731  grantee, privilege, granted on, object
    assert sorted(map(key, got)) == sorted((g["GRANTEE_ROLE"], g["PRIVILEGE"], g["GRANTED_ON"], g["OBJECT_NAME"])
                                           for g in plain)


def test_live_files():
    """Direct mode's Files read: per SOURCE an earlier read's rows are kept up to the day before its last day and only
    the newer days are read; a failed read keeps that source's (or that object's) earlier rows and says why; the links
    from SHOW name stages and tables in full, upper case; the pipe's COPY text and file names never come back."""
    d = a.fake()
    query, calls = fake_snowflake(d, True)
    old = [x for x in d["FILES"] if x["DAY"] < "2026-10-20"]

    def copy_fails(sql):
        if "COPY_HISTORY" in sql:
            raise RuntimeError("Insufficient privileges to operate on view 'COPY_HISTORY'")
        return query(sql)
    a.DEEP = True
    try:
        s = a.live(copy_fails, None, None, None, None, {"files_from": "2025-11-03"}, old)
    finally:
        a.DEEP = False
    reads = {c.split("'")[1]: c for c in calls if "AS OBJECT_NAME" in c and "TABLE_NAME =>" in c}
    assert "START_TIME => '2026-10-18 00:00:00 +00:00'" in next(iter(reads.values())), reads  # the day before the last kept
    pipe = next(c for c in calls if "PIPE_USAGE_HISTORY" in c)
    assert "'2026-10-18 00:00:00 +00:00'" in pipe and "'2025-" not in pipe  # no head: covered since files_from
    got = s["FILES"]
    assert [x for x in got if x["SOURCE"] == "COPY"] == [x for x in old if x["SOURCE"] == "COPY"]  # failed: all kept
    assert {x["DAY"] for x in got if x["SOURCE"] == "PIPE" and x["DAY"] < "2026-10-18"} == {
        x["DAY"] for x in old if x["SOURCE"] == "PIPE" and x["DAY"] < "2026-10-18"}
    src, why = s["run"]["SOURCES"]["files"], s["run"]["NOTES"]["files"]
    assert src == "ACCOUNT_USAGE + DIRECTORY + INFORMATION_SCHEMA" and why.startswith("COPY: Insufficient privileges"), why
    assert not [c for c in calls if "QUERY_TEXT" in c and "REGEXP_SUBSTR(QUERY_TEXT" not in c]  # names cut inside Snowflake
    assert a.FILE_READS[0] in calls and "DEFINITION AS" not in a.FILE_READS[0]  # the links' pipe read returns names only
    assert s["run"]["SOURCES"]["deep_at"] and "deep read: SHOW EXTERNAL TABLES / STAGES took" in s["run"]["NOTES"]["stage_links"]
    # not deep: no SHOW, no read per external table or stage; the earlier deep read's links and rows are kept
    calls.clear()
    links = [x for x in s["DEPENDENCY"] if x["DEPENDENCY_TYPE"] == "STAGE_LOCATION"]
    n = a.live(query, None, None, None, None, {"files_from": "2025-11-03", "deep_at": "2026-11-01"}, s["FILES"], links)
    assert not [c for c in calls if c.startswith("SHOW EXTERNAL") or "REGISTRATION_HISTORY" in c or "DIRECTORY(@" in c]
    assert calls.count("SHOW STAGES IN ACCOUNT") <= 1  # the object inventory's fallback (this mock lacks its view), not the links
    assert [x for x in n["DEPENDENCY"] if x["DEPENDENCY_TYPE"] == "STAGE_LOCATION"] == links and links
    assert n["run"]["SOURCES"]["deep_at"] == "2026-11-01" and "deep read of 2026-11-01" in n["run"]["NOTES"]["stage_links"]
    keep = lambda f: sorted((x["DAY"], x["OBJECT_NAME"], x["ACTION"]) for x in f if x["SOURCE"] in ("REGISTRATION", "DIRECTORY"))  # noqa: E731
    assert keep(n["FILES"]) == keep(s["FILES"]) and keep(s["FILES"])
    n = a.live(query, None, None, None, None, {"files_from": "2025-11-03"}, s["FILES"], links)
    assert not [x for x in n["DEPENDENCY"] if x["DEPENDENCY_TYPE"] == "STAGE_LOCATION"] and "no deep read yet" in n["run"]["NOTES"]["stage_links"]
    assert not [c for c in calls if "RELATIVE_PATH" in c or "FILE_NAME," in c or "LIST @" in c]  # counts only
    links, ext, stages, how, why = a.file_links([[dict(DB="D", SC="P", NAME="PI", STAGE='"Mixed"', TARGET="t")],
                                                 [dict(DB="D", SC="S", NAME="STG", URL="s3://b/")],
                                                 [dict(database_name="D", schema_name="S", name="E", stage="@d.s.stg/x/")],
                                                 RuntimeError("no")], str)
    assert [(x["OBJECT_NAME"], x["REFERENCED_NAME"], x["DEPENDENCY_TYPE"]) for x in links] == [
        ("D.S.E", "D.S.STG", "STAGE_LOCATION"), ("D.P.PI", "D.P.Mixed", "PIPE_SOURCE"), ("D.P.T", "D.P.PI", "PIPE_TARGET")]
    assert ext == ["D.S.E"] and stages == [("D.S.STG", "s3://b/", False)] and how == "ACCOUNT_USAGE + SHOW" and why == "SHOW STAGES: no"
    assert a.file_links([None, None], str)[3] == "UNAVAILABLE"  # ACCOUNT_USAGE not read, not deep
    assert a.obj_ref("@~/x", "D", "S") is None and a.obj_ref("@%T", "D", "S") is None
    first, since, plan, why = a.files_plan([f"D{i % 2}.S.E{i}" for i in range(a.FILES_MAX + 1)],
                                           [("D.S.ST", "s3://b/", True)], {}, a.day("2026-11-03"), None, "not read")
    reg = [p for p in plan if p[0] == "REGISTRATION"]  # one statement per database and FILES_BATCH tables
    assert sum(len(p[1]) for p in reg) == a.FILES_MAX and "COPY" not in [p[0] for p in plan]
    assert all(isinstance(p[1], tuple) and len(p[1]) <= a.FILES_BATCH and len({o.split(".")[0] for o in p[1]}) == 1
               and p[2].count("EXTERNAL_TABLE_FILE_REGISTRATION_HISTORY") == len(p[1]) for p in reg)
    assert len(reg) == 2 * -(-a.FILES_MAX // 2 // a.FILES_BATCH), len(reg)
    assert plan[-1] == ("DIRECTORY", "D.S.ST", a.directory_sql("D.S.ST", str(first)))  # one object: no UNION ALL
    assert why.startswith("not read; 1 registration reads past FILES_MAX") and since["COPY"] == first
    # a failed batch is read again table by table: only the unreadable one fails
    seen = []

    def run(qs):
        seen.append(len(qs))
        return [ValueError("no") if "D.S.BAD" in q else [] for q in qs]
    _, since, plan, _ = a.files_plan(["D.S.A", "D.S.BAD", "D.S.C"], [], {}, a.day("2026-11-03"), None, "x")
    assert [p[1] for p in plan] == [("D.S.A", "D.S.BAD", "D.S.C")]
    plan, got = a.files_read(plan, since, run)
    assert seen == [1, 3] and [p[1] for p in plan] == ["D.S.A", "D.S.BAD", "D.S.C"] and [type(r) for r in got] == [list, ValueError, list]
    _, why, failed = a.files_note(plan, got, str)
    assert failed["REGISTRATION"] == {"D.S.BAD"} and "REGISTRATION D.S.BAD: no" in why, (failed, why)
    assert a.files_note([("DIRECTORY", ("D.S.X", "D.S.Y"), "")], [ValueError("e")], str)[2]["DIRECTORY"] == {"D.S.X", "D.S.Y"}
    sql = a.activity_sql("2026-01-01", True, None, False)
    assert "TASK_HISTORY" not in sql and "ROOT_QUERY_ID" in sql and "'FILE'" in sql and "LAST_SESSION_ID" in sql
    assert "SELECT QUERY_TEXT" not in sql and "REGEXP_SUBSTR(QUERY_TEXT, 'call[[:space:]]+([^([:space:]]+)', 1, 1, 'ie', 1)" in sql


def test_live_lineage_kept():
    """Direct mode: a failed column lineage read (a 365-day scan that timed out) keeps the earlier read's rows and says
    UNAVAILABLE, so the page says the lineage is not current; the next read reads only the days after them."""
    d = a.fake()
    query, calls = fake_snowflake(d, True)
    lin = [x for x in d["LINEAGE"] if x["HOW"] != "JOIN"]

    def slow(sql):
        if "'COPY' AS HOW" in sql:
            raise TimeoutError("timeout")
        return query(sql)
    s = a.live(slow, None, None, lin, "2026-12-04 07:00")  # at: after HOPS_SINCE, so the rows are kept
    assert s["LINEAGE"] == lin and s["run"]["SOURCES"]["lineage"] == "UNAVAILABLE" and s["run"]["NOTES"]["lineage"] == "timeout"
    a.build(s)
    assert a.col_state() == (False, "timeout")
    calls.clear()
    t = a.live(query, None, None, s["LINEAGE"], "2026-12-04 07:00")
    sql = next(c for c in calls if "'COPY' AS HOW" in c)
    assert "'2026-11-01 00:00:00 +00:00'" in sql and "'2025-" not in sql, sql  # the day before the newest kept row
    assert t["run"]["SOURCES"]["lineage"] == "ACCOUNT_USAGE" and sorted(map(str, t["LINEAGE"])) == sorted(map(str, d["LINEAGE"]))
    a.build(a.fake())


def test_window_head():
    """A window widened after an earlier read (ACTIVITY_DAYS 30 -> 60): the head it lacks, [window start, the first day
    it covered), is read once, merged with the kept rows and the newer days; the next refresh reads only the gap. The
    first day is recorded (SOURCES <step>_from), so quiet days at the start are no head; a read without the record
    reads the days before its earliest row once. Object use and lineage the same."""
    day, td = a.day, a.timedelta
    first = day("2026-11-02") - td(days=a.ACTIVITY_DAYS)
    old = [dict(DAY="2026-10-10"), dict(DAY="2026-10-31")]
    assert a.activity_start(old, "2026-11-02", a.BASE_SINCE, "2026-10-03")[1:] == (day("2026-10-30"), first, day("2026-10-03"))
    assert a.activity_start(old, "2026-11-02", a.BASE_SINCE, first.isoformat())[3] is None  # quiet start: covered
    assert a.activity_start(old, "2026-11-02", a.BASE_SINCE, "2026-08-01")[3] is None  # covered from before the window
    assert a.activity_start(old, "2026-11-02", a.BASE_SINCE)[3] == day("2026-10-10")  # no record: before its earliest row
    u = a.use_start([dict(WEEK="2026-08-03"), dict(WEEK="2026-10-26")], "2026-11-02", "2026-08-03")  # USE_DAYS 90 -> 180
    assert u[2] == a.monday(day("2026-11-02") - td(days=a.USE_DAYS)) and u[3] == day("2026-08-03"), u[1:]
    lin = [dict(LAST_USED="2026-06-01 08:00"), dict(LAST_USED="2026-10-30 08:00")]
    assert a.lineage_start(lin, "2026-11-02", "2026-12-04", "2026-05-06")[1:] == (  # LINEAGE_DAYS 180 -> 365
        day("2026-10-29"), day("2025-11-02"), day("2026-05-06"))

    d = a.fake()  # live(), now 2026-11-03: the window starts 2026-09-04, the earlier read covered from 2026-10-04
    query, calls = fake_snowflake(d, True)

    def windowed(sql):  # each read apart, an activity read gives only its days
        if "'USE' AS PART" in sql:
            raise RuntimeError("SQL compilation error")
        if "OBJECT_MODIFIED_BY_DDL" in sql:
            calls.append(sql)
            m = re.search(r"ACCESS_HISTORY WHERE QUERY_START_TIME >= '([0-9-]+) 00:00:00 \+00:00'::TIMESTAMP_TZ"
                          r"(?: AND QUERY_START_TIME < '([0-9-]+) )?", sql)
            return [dict(x) for x in d["ACTIVITY"] if m[1] <= x["DAY"] < (m[2] or "9")]
        return query(sql)

    def reads():
        return sorted(re.findall(r"QUERY_START_TIME >= '([0-9-]+) 00:00:00 \+00:00'::TIMESTAMP_TZ(?: AND QUERY_START_TIME < '([0-9-]+) )?", c)[0]
                      for c in calls if "OBJECT_MODIFIED_BY_DDL" in c)

    want = sorted(map(str, d["ACTIVITY"]))
    old = [x for x in d["ACTIVITY"] if x["DAY"] >= "2026-10-04"]
    for frm in ({"activity_from": "2026-10-04"}, None):  # recorded, or an older read without it: the same head
        calls.clear()
        s = a.live(windowed, old, None, None, a.BASE_SINCE + " 07:00", frm)
        assert reads() == [("2026-09-04", "2026-10-04"), ("2026-11-01", "")], reads()  # the head once, then the newer days
        assert sorted(map(str, s["ACTIVITY"])) == want and s["run"]["SOURCES"]["activity"] == "ACCOUNT_USAGE"
    src = s["run"]["SOURCES"]
    assert (src["activity_from"], src["lineage_from"]) == ("2026-09-04", "2025-11-03"), src
    assert src["object_use_from"] == a.monday(day("2026-11-03") - td(days=a.USE_DAYS)).isoformat(), src
    calls.clear()
    t = a.live(windowed, s["ACTIVITY"], None, None, a.BASE_SINCE + " 07:00", src)  # the next refresh: only the gap
    assert reads() == [("2026-11-01", "")] and sorted(map(str, t["ACTIVITY"])) == want, reads()

    def no_lineage(sql):  # a failed lineage read keeps the earlier rows and their first day: the next read has no head
        if "HOW IN ('MOVE', 'JOIN')" in sql:
            raise RuntimeError("Statement reached its statement or warehouse timeout")
        return windowed(sql)
    lin = [dict(x, LAST_USED="2026-10-30 08:00") for x in d["LINEAGE"]]
    f = a.live(no_lineage, t["ACTIVITY"], None, lin, a.BASE_SINCE + " 07:00", src)["run"]["SOURCES"]
    assert f["lineage"] == "UNAVAILABLE" and f["lineage_from"] == "2025-11-03", f


def test_live_inside():
    """SOURCE=direct inside Streamlit in Snowflake: config gives direct without a snapshot location; live() with the
    owner role, where USE SECONDARY ROLES, CURRENT_DATABASE() and every SHOW are refused, still loads from
    ACCOUNT_USAGE, and the SHOW-only parts (future grants, streams) land in the notes (the side's Incomplete)."""
    assert cache.config({"SOURCE": "direct", "INSIDE": "1"}) == ("snowflake", "direct", "")
    assert cache.config({"INSIDE": "1"}) == ("snowflake", "direct", "")  # no ACCESS_SNAPSHOT: direct
    d = a.fake()
    a.build(d)
    want = (sorted(a.role_grants), sorted(a.user_grants), a.users[:])
    show, calls = fake_snowflake(d, True)

    def query(sql):
        s = " ".join(sql.split())
        if s.startswith("SHOW") or s.startswith("USE SECONDARY") or "CURRENT_DATABASE" in s:
            raise RuntimeError("Stored procedure execution error: Unsupported statement type 'SHOW'.")
        return show(sql)

    s = a.live(query)
    src, notes = s["run"]["SOURCES"], s["run"]["NOTES"]
    assert src["grants"] == src["users"] == src["tags"] == src["policies"] == "ACCOUNT_USAGE"
    assert src["future_grants"] == "UNAVAILABLE" and "SHOW FUTURE GRANTS" in notes["future_grants"]
    assert src["streams"] == "ACCOUNT_USAGE"  # no SHOW needed for streams either
    assert src["schemas"] == "ACCOUNT_USAGE" and not [c for c in calls if c.startswith("SHOW SCHEMAS")]  # no SHOW needed
    hidden = {'SHOW FUTURE GRANTS IN DATABASE "SALES"', 'SHOW FUTURE GRANTS IN SCHEMA "SALES"."CORE"'}

    def unseen(sql):  # SHOW runs, one database ACCOUNT_USAGE lists is not visible to this role: left out, no note
        if " ".join(sql.split()) in hidden or (sql.startswith("SHOW FUTURE GRANTS IN SCHEMA") and '"SALES"' in sql):
            raise RuntimeError("Database 'SALES' does not exist or not authorized.")
        return show(sql)
    u = a.live(unseen)["run"]
    assert u["SOURCES"]["future_grants"] == "SHOW" and "future_grants" not in u["NOTES"], u["NOTES"]
    assert not [g for g in s["GRANT"] if g["IS_FUTURE"]]
    a.build(s)
    assert (sorted(a.role_grants), sorted(a.user_grants), a.users) == want  # every role link and user still there
    import server
    info = {k: server.note_info(k, src.get(k), "shared")[0] for k in notes}
    assert info["future_grants"] == "Future grants unread" and "streams" not in info


def test_type_spelling():
    """GRANTS_TO_ROLES spells a type with underscores (EXTERNAL_TABLE), SHOW with a space: one kind either way, so
    counts and the Type list do not split; a database role link keeps DATABASE_ROLE."""
    d = a.fake()
    g = next(x for x in d["GRANT"] if x["GRANTED_ON"] == "TABLE")
    d["GRANT"] += [dict(g, GRANTED_ON="EXTERNAL_TABLE", OBJECT_NAME="SALES.CORE.EXT_A"),
                   dict(g, GRANTED_ON="EXTERNAL TABLE", OBJECT_NAME="SALES.CORE.EXT_B")]
    try:
        a.build(d)
        assert a.kinds["SALES.CORE.EXT_A"] == a.kinds["SALES.CORE.EXT_B"] == "EXTERNAL TABLE"
        assert any(x["GRANTED_ON"] == "DATABASE_ROLE" for x in d["GRANT"]) and a.db_roles
    finally:
        a.build(a.fake())


def test_inventory():
    """Direct mode reads the object inventory: objects with no grant row (a Streamlit app and a notebook, as on a real
    account) appear as objects owned by their owner role; one OWNERSHIP row per object, none for an object the grants
    already own; an object no role owns is listed with no holder; a refused read leaves a note."""
    d = a.fake()
    show, calls = fake_snowflake(d, True)
    lost = [dict(database_name="SALES", schema_name="MART", name="NB_LOST", owner="", owner_role_type="ROLE"),
            dict(database_name="SALES", schema_name="MART", name="NB_APP", owner="SOME_APP", owner_role_type="APPLICATION")]

    def query(sql):
        if sql == "SHOW NOTEBOOKS IN ACCOUNT":
            return show(sql) + [dict(x) for x in lost]
        return show(sql)
    s = a.live(query)
    own = Counter(g["OBJECT_NAME"] for g in s["GRANT"] if g["PRIVILEGE"] == "OWNERSHIP" and not g["IS_FUTURE"])
    assert max(own.values()) == 1, [o for o, n in own.items() if n > 1]  # no duplicates with the real grants
    assert any("ACCOUNT_USAGE.TABLES" in c for c in calls) and "SHOW STREAMLITS IN ACCOUNT" in calls
    src, notes = s["run"]["SOURCES"]["objects"], s["run"]["NOTES"]["objects"]
    assert src == "ACCOUNT_USAGE + SHOW" and "SCHEMATA: " in notes and "owner role" not in notes, notes  # only failures
    a.build(s)
    try:
        for o, k, r in (("SALES.PIPELINE.ST_ORDER_BOARD", "STREAMLIT", "PIPELINE"), ("SALES.PIPELINE.NB_CHURN", "NOTEBOOK", "PIPELINE"),
                     ("SALES.MART.ST_CUSTOMER_LOOKUP", "STREAMLIT", "MART")):
            assert a.kinds[o] == k and (f"{a.TECH}SALES_{r}_OWNER", "OWNERSHIP", k) in a.on[o], (o, a.on.get(o))
        assert a.on["SALES.MART.ST_CUSTOMER_LOOKUP"].count((a.TECH + "SALES_MART_EXECUTE", "USAGE", "STREAMLIT")) == 1
        for o in ("SALES.MART.NB_LOST", "SALES.MART.NB_APP"):
            assert a.kinds[o] == "NOTEBOOK" and o in a.objects and not a.on.get(o), o
        assert "SOME_APP" not in a.roles and not [g for g in s["GRANT"] if not g["GRANTEE_ROLE"]]  # kept apart by tidy()
    finally:
        a.build(a.fake())


def test_app_grants():
    """Grants on a Streamlit app the grant reads lack come from SHOW GRANTS ON STREAMLIT, in Direct mode and My access:
    each once, to roles and database roles; a grant to a user is no row but counted per app in the note; a refused app
    is noted and the rest still loads."""
    app, ref = "SALES.MART.ST_CUSTOMER_LOOKUP", "SALES.PIPELINE.ST_ORDER_BOARD"
    show, calls = fake_snowflake(a.fake(), True)
    extra = [dict(privilege="USAGE", granted_to="USER", grantee_name="ANALYST_01"),
             dict(privilege="USAGE", granted_to="USER", grantee_name="ANALYST_02"),
             dict(privilege="USAGE", granted_to="DATABASE_ROLE", grantee_name="DR_APP", grant_option="true", granted_by="X"),
             dict(privilege="USAGE", granted_to="ACCOUNT ROLE", grantee_name="F_APP"),
             dict(privilege="OWNERSHIP", granted_to="ROLE", grantee_name="F_LATE"),  # the inventory named the owner
             dict(privilege="USAGE", granted_to="ROLE", grantee_name="PUBLIC"),
             dict(privilege="USAGE", granted_to="ROLE", grantee_name="PUBLIC"), {}, dict(privilege=None, grantee_name=None)]

    def query(sql, refuse=ref):
        if sql.startswith("SHOW GRANTS ON STREAMLIT"):
            calls.append(sql)
            if refuse in sql.replace('"', ""):
                raise RuntimeError("Insufficient privileges")
            return show(sql) + ([dict(x) for x in extra] if app in sql.replace('"', "") else [])
        if sql.startswith("SELECT CURRENT_USER()"):
            return [{"U": "ANALYST_01", "D": None, "R": '["F_APP"]'}]
        return show(sql)
    s = a.live(query)
    got = Counter((g["GRANTEE_ROLE"], g["PRIVILEGE"]) for g in s["GRANT"] if g["OBJECT_NAME"] == app and not g["IS_FUTURE"])
    want = [(g["GRANTEE_ROLE"], g["PRIVILEGE"]) for g in a.fake()["GRANT"] if g["OBJECT_NAME"] == app and not g["IS_FUTURE"]]
    assert got == Counter(want + [("SALES.DR_APP", "USAGE"), ("F_APP", "USAGE"), ("PUBLIC", "USAGE")]), got
    note = s["run"]["NOTES"]["app_grants"]
    assert s["run"]["SOURCES"]["app_grants"] == "SHOW" and f"{app} to USER: 2" in note
    assert f"apps unread: {ref}: Insufficient privileges" in note and "ANALYST" not in note, note
    dr = next(g for g in s["GRANT"] if g["GRANTEE_ROLE"] == "SALES.DR_APP")
    assert dr["GRANT_OPTION"] and dr["GRANTED_BY"] == "X"
    assert 'SHOW GRANTS ON STREAMLIT "SALES"."MART"."ST_CUSTOMER_LOOKUP"' in calls
    assert s["APP"] == a.fake()["APP"] and s["run"]["SOURCES"]["apps"] == "SHOW" and "apps" not in s["run"]["NOTES"]

    def refused(sql):  # DESCRIBE refused for one app: the other still read, the note names the refused one
        if sql.startswith("DESCRIBE STREAMLIT") and ref in sql.replace('"', ""):
            raise RuntimeError("Insufficient privileges")
        return query(sql, refuse="-")
    t = a.live(refused)
    assert [x["APP_NAME"] for x in t["APP"]] == [app] and f"{ref}: Insufficient privileges" in t["run"]["NOTES"]["apps"]
    import server
    assert server.note_info("app_grants", "SHOW", "shared")[0] == "App grants partly read"

    m = a.mine(query, None)  # an app no own role owns: its grants to the own roles and PUBLIC, nobody else's
    assert sorted((g["GRANTEE_ROLE"], g["PRIVILEGE"]) for g in m["GRANT"] if g["OBJECT_NAME"] == app) == [
        ("F_APP", "USAGE"), ("PUBLIC", "USAGE")]
    assert f"{app} to USER: 2" in m["run"]["NOTES"]["app_grants"]
    u = a.live(lambda sql: query(sql, ""))["run"]  # every app refused: UNAVAILABLE, the load goes on
    assert u["SOURCES"]["app_grants"] == "UNAVAILABLE" and u["SOURCES"]["grants"] == "ACCOUNT_USAGE"
    assert a.app_grants({None, "X"}, [], lambda s: [], str) == ([], "SHOW", None)  # no app: nothing sent


def test_duckdb():
    """The SQL copy in .cache/access.duckdb: the TBL_ACCESS_ tables of sql/1_setup.sql with the same columns, one
    schema per cache key, the read before as _PREV; off inside Snowflake and (unless DUCKDB=1) for fake
    data; without duckdb one note and the read still works."""
    import shutil
    import tempfile
    import time as t_
    from pathlib import Path
    import duckdb
    setup = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql", "1_setup.sql"), encoding="utf-8").read()
    for name, cols in cache.COLUMNS.items():
        body = re.search(rf"TABLE IF NOT EXISTS &DB\.&SCHEMA\.TBL_ACCESS_{name} \(.*?\n(.*?)\n\)[^;\n]*;", setup, re.S).group(1)
        want = [ln.split()[0] for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("--")]
        assert [c.split()[0] for c in cols.split(", ")] == want, name
    assert set(cache.COLUMNS) == {"RUN"} | set(a.TABLES) | set(a.OPTIONAL)
    old = cache.DIR, cache.DUCKDB, a.INSIDE, dict(cache.SQL), cache.HOURS
    cache.DIR, cache.HOURS = Path(tempfile.mkdtemp(prefix="o'brien_")), 24  # a quote in the path
    try:
        cache.DUCKDB, a.INSIDE = "", False
        assert cache.sql_wanted(True) and not cache.sql_wanted(False)  # Snowflake yes, fake only with DUCKDB=1
        d = a.fake()
        cache.get("acct_direct", lambda: d)  # a read from Snowflake (disk): copied, in a thread
        cache.COPYING["acct_direct"].join()
        con = duckdb.connect(str(cache.sql_file()), read_only=True)
        s = cache.schema("acct_direct")
        for tb in a.TABLES + a.OPTIONAL:
            want = len(d[tb]) + len(d["UNOWNED"]) * (tb == "GRANT")  # objects no role owns: grant rows without a grantee
            assert con.execute(f'SELECT COUNT(*) FROM "{s}".TBL_ACCESS_{tb}').fetchone()[0] == want, tb
        assert con.execute(f'SELECT COUNT(*) FROM "{s}".TBL_ACCESS_GRANT WHERE IS_FUTURE').fetchone()[0] == sum(g["IS_FUTURE"] for g in d["GRANT"])
        rid = con.execute(f'SELECT RUN_ID FROM "{s}".TBL_ACCESS_RUN').fetchone()[0]
        assert con.execute(f'SELECT DISTINCT RUN_ID FROM "{s}".TBL_ACCESS_GRANT').fetchall() == [(rid,)]
        assert con.execute("SELECT SCHEMA_NAME, CACHE_KEY, PREV_RUN_ID FROM COPIES").fetchall() == [(s, "acct_direct", None)]
        con.close()
        info = cache.sql_info("acct_direct")
        assert info["on"] and info["schema"] == s and info["path"].endswith("access.duckdb") and info["written_at"]
        cache.sql_copy("acct_direct", a.fake_previous(), t_.time())  # another run: the first becomes _PREV
        con = duckdb.connect(str(cache.sql_file()), read_only=True)
        assert con.execute(f'SELECT RUN_ID FROM "{s}".TBL_ACCESS_RUN_PREV').fetchone()[0] == rid
        assert con.execute("SELECT PREV_RUN_ID FROM COPIES").fetchone()[0] == rid
        n = con.execute(f'SELECT COUNT(*) FROM "{s}".TBL_ACCESS_GRANT_PREV').fetchone()[0]
        con.close()
        cache.sql_copy("acct_direct", a.fake_previous(), t_.time())  # the same run again: _PREV stays
        con = duckdb.connect(str(cache.sql_file()), read_only=True)
        assert con.execute(f'SELECT RUN_ID FROM "{s}".TBL_ACCESS_RUN_PREV').fetchone()[0] == rid
        assert con.execute(f'SELECT COUNT(*) FROM "{s}".TBL_ACCESS_GRANT_PREV').fetchone()[0] == n
        con.close()
        cache.DUCKDB = "1"
        assert cache.sql_wanted(False)  # fake data when asked
        a.INSIDE = True
        assert not cache.sql_wanted(True) and "Inside Snowflake" in cache.sql_info("x")["note"]
        a.INSIDE, cache.DUCKDB = False, ""
        locked = duckdb.connect(str(cache.sql_file()))  # another session holds the file: a note, the read works
        try:
            cache.MEM.clear()
            cache.drop("acct_direct")
            got, _ = cache.get("acct_direct", lambda: d)
            cache.COPYING["acct_direct"].join()  # written in a thread
        finally:
            locked.close()
        assert got is d
        saved = sys.modules.get("duckdb")
        sys.modules["duckdb"] = None  # not installed
        try:
            cache.sql_copy("k2", d, t_.time())
        finally:
            sys.modules["duckdb"] = saved
        assert "not installed" in cache.SQL["k2"]["note"] and "not installed" in cache.sql_info("k2")["note"]
    finally:
        shutil.rmtree(cache.DIR, ignore_errors=True)
        cache.DIR, cache.DUCKDB, a.INSIDE, cache.HOURS = old[0], old[1], old[2], old[4]
        cache.SQL.clear()
        cache.SQL.update(old[3])
        cache.MEM.clear()


def test_db_roles():
    """A database role is a role that is held: role link, kind "database", its grants count for the user; mine()
    follows it with SHOW GRANTS TO DATABASE ROLE, recursively, and notes one it can't read."""
    w, r = "HR.SC_W_PEOPLE", "HR.SC_R_PEOPLE"
    assert (w, F + "ENGINEER") in a.role_grants and (r, w) in a.role_grants and w not in a.objects
    assert [a.kind_of(w), a.node_kind(r)] == ["database", "database"]
    reach = {x["role"]: x for x in a.reach("ENGINEER_01", True)}
    assert reach[w]["depth"] == 2 and reach[r]["depth"] == 3 and reach[r]["path"] == ["ENGINEER_01", F + "ENGINEER", w, r]
    got = {(x["privilege"], x["object"]) for x in a.grants("ENGINEER_01", True)}
    assert {("USAGE", "HR.PEOPLE"), ("SELECT", "HR.PEOPLE.TBL_EMPLOYEE"), ("INSERT", "HR.PEOPLE.TBL_EMPLOYEE")} <= got
    assert not [x for x in a.privs if x[2] == "DATABASE_ROLE"]  # USAGE on a database role is a link, not a privilege
    assert not [x for x in a.rule_rows() if x["kind"] == "database" and x["num"] in ("1", "2", "13")]
    assert a.revoke(a.role_edge(F + "ENGINEER", w))[1] == f"REVOKE DATABASE ROLE HR.SC_W_PEOPLE FROM ROLE {F}ENGINEER;"
    assert a.revoke(a.role_edge(w, r))[1] == "REVOKE DATABASE ROLE HR.SC_R_PEOPLE FROM DATABASE ROLE HR.SC_W_PEOPLE;"
    own = a.revoke(a.priv_edge(F + "ENGINEER", "OWNERSHIP", "DATABASE_ROLE", r))  # SQL keyword, not GRANTED_ON
    assert own[1].startswith(f"GRANT OWNERSHIP ON DATABASE ROLE {r} TO") and "database role " + r in own[0]
    d, want = a.fake(), sorted(x for x in got if "<" not in x[1])  # mine() reads no future grants
    mine_roles = [x["role"] for x in reach.values() if x["kind"] != "database"]
    for bad, au in ((None, False), (r, False), (None, True)):  # au: ACCOUNT_USAGE first, no SHOW per role
        show, calls = fake_snowflake(d, au)

        def query(sql):
            if sql.startswith("SELECT CURRENT_USER()"):
                return [{"U": "ENGINEER_01", "D": None, "R": json.dumps(mine_roles)}]
            if sql.startswith("SHOW GRANTS TO USER"):
                return [{"role": x} for x in a.roles_of["ENGINEER_01"]]
            if bad and sql == f'SHOW GRANTS TO DATABASE ROLE {a.db_ident(bad)}':
                raise RuntimeError("Insufficient privileges")
            return show(sql)

        m = a.mine(query, None)
        assert sum(c.startswith('SHOW GRANTS TO DATABASE ROLE "HR".') for c in calls) == (1 if bad else 2)  # each once
        src = m["run"]["SOURCES"]
        assert "positional argument" not in json.dumps(m["run"]["NOTES"])  # a code error kept in a note, not Snowflake's
        assert (src["grants"] == src["user_roles"] == src["users"] == "ACCOUNT_USAGE") == au
        assert any(c.startswith("SHOW GRANTS TO ROLE") for c in calls) != au
        a.build(m)
        assert a.kind_of(r) == "database" and r in {x["role"] for x in a.reach("ENGINEER_01", True)}
        mine_got = sorted({(x["privilege"], x["object"]) for x in a.grants("ENGINEER_01", True)})
        if bad:
            assert "HR.SC_R_PEOPLE (Insufficient" in m["run"]["NOTES"]["database_roles"]
            assert ("USAGE", "HR.PEOPLE") not in mine_got and ("INSERT", "HR.PEOPLE.TBL_EMPLOYEE") in mine_got
        else:
            assert mine_got == want and "database_roles" not in m["run"]["NOTES"]


def test_missing_names():
    """A grant or user-role row without a name (Snowflake gave None) is left out with a note, never a crash in sort."""
    d = a.fake()
    d["GRANT"] = d["GRANT"] + [dict(GRANTEE_ROLE=None, PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=F + "ENGINEER",
                                    IS_FUTURE=False)]
    d["USER_ROLE"] = d["USER_ROLE"] + [dict(USER_NAME="ENGINEER_01", ROLE_NAME=None)]
    a.build(d)
    assert None not in a.roles and "2 grant rows" in d["run"]["NOTES"]["missing_names"]
    assert d["_tidy"] == a.tidy_stamp()  # tidied once: a rebuild (restart, What if) does not scan the rows again
    d["GRANT"].append(None)
    a.tidy(d)
    assert None in d["GRANT"]  # skipped
    a.build(a.fake())


def test_empty_reads():
    """Unreadable or odd data: empty results plus a note, never a crash, and never kept as if it were read."""
    run = dict(RUN_ID="R1", FINISHED_AT="2026-11-01", SOURCES=None, NOTES=None)
    down = {"on": True}

    def query(sql):  # TBL_ACCESS_GRANT times out once; the other tables are empty
        if "TBL_ACCESS_RUN" in sql:
            return [dict(run)]
        if "TBL_ACCESS_GRANT" in sql and down["on"]:
            raise RuntimeError("statement timeout")
        return []
    d1 = a.snapshot(query, "DB.S")
    assert d1["GRANT"] == [] and "TBL_ACCESS_GRANT" in d1["run"]["NOTES"]["grants"]
    down["on"] = False
    assert a.snapshot(query, "DB.S", old=d1) is not d1  # the table that failed is read again, not reused

    def gone(sql):  # a lost session is no empty snapshot: the real error stops the load
        raise ConnectionError("Connection lost")
    try:
        a.snapshot(gone, "DB.S")
    except ConnectionError:
        pass
    else:
        raise AssertionError("a lost session gave an empty snapshot")
    # My access with DESC USER refused: no "run sql/1_setup.sql" columns note
    a.build(dict(run=dict(RUN_ID="live", FINISHED_AT="now", SOURCES={}, NOTES={"users": "DESC USER: refused"}),
                 GRANT=[], USER_ROLE=[dict(USER_NAME="ME", ROLE_NAME="R")], USER=[dict(USER_NAME="ME")],
                 USAGE=[], TAG=[], POLICY=[], STREAM=[]))
    assert "missing_columns" not in a.run["NOTES"]
    d = a.fake()  # a nameless policy: the note stays short, without the policy body
    d["POLICY"] = d["POLICY"] + [dict(d["POLICY"][0], POLICY_NAME=None, POLICY_BODY="CASE WHEN x " * 50)]
    a.build(d)
    assert "CASE WHEN" not in a.run["NOTES"]["missing_names"] and len(a.run["NOTES"]["missing_names"]) < 300
    d = a.fake()  # names that are not text: read as text
    d["GRANT"] = d["GRANT"] + [dict(GRANTEE_ROLE=123, PRIVILEGE="SELECT", GRANTED_ON="TABLE", OBJECT_NAME=456, IS_FUTURE=False)]
    a.build(d)
    assert "123" in a.roles
    for r in ("null", "{}", "[1, null, \"X\"]", "not json"):  # CURRENT_AVAILABLE_ROLES() that is no role list
        def q(sql, r=r):
            if sql.startswith("SELECT CURRENT_USER()"):
                return [dict(U="ENGINEER_01", D=None, R=r)]
            if sql.startswith("USE"):
                return []
            raise RuntimeError("not authorized")
        m = a.mine(q, None)
        assert isinstance(m["GRANT"], list), r
    base = a.fake()  # Direct mode on rows without any column: loads, with notes
    real = fake_snowflake(base, True)[0]
    m = a.live(lambda sql: [{} for _ in (real(sql) or [])])
    a.build(m)
    a.build(a.fake())


def none_variants(full=True):
    """(name, data set) of a.fake() with missing, NULL or empty data: every table [] / None / gone, every field None
    in one row and (full) in every row, one row per field without that column, run None / {} / gone."""
    import copy
    base = a.fake()
    for t in a.TABLES + a.OPTIONAL:
        for v in ([], None, "gone"):
            d = copy.deepcopy(base)
            d.pop(t) if v == "gone" else d.__setitem__(t, v)
            yield f"{t}={v}", d
        fields = list(dict.fromkeys(f for r in base[t] for f in r))
        d, n = copy.deepcopy(base), len(base[t])
        for i, f in enumerate(fields):  # field i None in row i, so one data set covers every field
            d[t][i * 7 % n][f] = None
        yield f"{t}: each field None in one row", d
        d = copy.deepcopy(base)
        for i, f in enumerate(fields):
            d[t][(i * 7 + 3) % n].pop(f, None)
        yield f"{t}: each column missing in one row", d
        for f in fields if full else ():
            d = copy.deepcopy(base)
            for r in d[t]:
                r[f] = None
            yield f"{t}[*].{f}=None", d
    for v in (None, {}, "gone", dict(base["run"], SOURCES=None, NOTES="null")):
        d = copy.deepcopy(base)
        d.pop("run") if v == "gone" else d.__setitem__("run", v)
        yield f"run={v}", d
    yield "every table []", {t: [] for t in a.TABLES + a.OPTIONAL} | {"run": dict(base["run"])}


def test_none_fuzz():
    """The rule: missing, NULL or empty data gives empty results plus a note, never an exception. A row without a
    name or day is left out (NOTES missing_names); a failed build never counts as built for its key."""
    for name, d in none_variants():
        try:
            a.build(d, ("fuzz", name))
            a.checks()
            a.rule_rows()
            a.build(d, ("fuzz", name))  # the same key again: the built lookups, not a half-built set
        except Exception as e:
            raise AssertionError(f"{name}: {type(e).__name__}: {e}") from e
        assert isinstance(a.run.get("NOTES"), dict) and isinstance(a.run.get("SOURCES"), dict), name
        assert None not in a.roles and None not in a.users and None not in a.objects, name
    d = a.fake()
    d["ACTIVITY"][0]["USER_NAME"] = None
    del d["ACTIVITY"][1]["CLIENT"]
    a.build(d)
    assert "1 activity row" in a.run["NOTES"]["missing_names"] and "lacks CLIENT" in a.run["NOTES"]["missing_columns"]
    d = a.fake()
    d["STREAM"] = None
    a.build(d)
    assert a.run["SOURCES"]["streams"] == "UNAVAILABLE" and not a.streams
    a.build(a.fake())
    assert len({c[0] for c in a.checks()}) == 30  # good data: every rule as before


def test_no_twice_defined():
    """A second top-level def replaces the first silently: My access lost its INFORMATION_SCHEMA reads to a one-argument
    info_schema() once, every call failing inside its try."""
    import ast
    for f in ("access.py", "server.py", "cache.py", "sf.py", "run.py", "ui.py", "app.py"):
        names = Counter(x.name for x in ast.parse(open(f, encoding="utf-8").read()).body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)))
        assert not [n for n, k in names.items() if k > 1], (f, [n for n, k in names.items() if k > 1])


def test_pages():
    """app.py (Streamlit) runs for every page key without an exception and hands the page to the React component
    (st_react.app). AppTest can't draw the component; test_server.py checks the content of every page."""
    from unittest import mock
    from streamlit.testing.v1 import AppTest
    import server
    import st_react
    os.environ["FAKE"] = "1"  # never Snowflake here, whatever .env says
    app = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    for view in ("shared", "mine"):
        for k in server.PAGES:
            with mock.patch.object(st_react, "app") as comp:
                at = AppTest.from_file(app, default_timeout=120)
                at.query_params.update(dict(page=k) | (dict(data="mine") if view == "mine" else {}))
                at.run()
                assert not at.exception, (k, view, [x.value for x in at.exception])
                assert comp.call_count == 1 and not at.error, (k, view)
    at = AppTest.from_file(app, default_timeout=120)  # the real component call: no value yet, nothing answered
    at.run()
    assert not at.exception and not at.error
    assert "did not load" in at.info[0].value  # a blocked component leaves this hint, not a blank page
    # the query string goes to the frame URL-encoded, and the frame's URL comes back decoded: '&', '+', '#', spaces
    sent = []
    with mock.patch.object(st_react, "_comp", lambda **kw: sent.append(kw["query"]) or
                           {"requests": [], "url": "page=check&name=X%26Y+Z&q=a%2Bb"}):
        at = AppTest.from_file(app, default_timeout=120)
        at.query_params.update(name="A & B#1")
        at.run()
        assert not at.exception and dict(parse_qsl(sent[0])) == {"name": "A & B#1"}, sent
        assert dict(at.query_params) == {"page": "check", "name": "X&Y Z", "q": "a+b"}, dict(at.query_params)
        assert not at.info  # the component talked back: the hint is gone


def test_sis_upload():
    """sql/4_streamlit.sql uploads every repo module app.py needs (its imports, followed), the whole bundle,
    environment.yml (Streamlit pinned to 1.30+) and sis/.env; old bundle files are removed first."""
    import ast
    import glob
    here = os.path.dirname(os.path.abspath(__file__))
    sql = open(os.path.join(here, "sql", "4_streamlit.sql"), encoding="utf-8").read()
    put = set(re.findall(r"PUT 'file://&HERE/([^']+)'", sql))
    need, todo = set(), ["app.py"]
    while todo:
        f = todo.pop()
        if f in need:
            continue
        need.add(f)
        for n in ast.walk(ast.parse(open(os.path.join(here, f), encoding="utf-8").read())):
            names = [x.name for x in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and n.module else []
            todo += [m.split(".")[0] + ".py" for m in names if os.path.isfile(os.path.join(here, m.split(".")[0] + ".py"))]
    assert need <= put, need - put
    assert {"environment.yml", "sis/.env", "web/dist-st/index.html", "web/dist-st/assets/*", "access_queries/*.sql"} <= put  # Show SQL
    assert glob.glob(os.path.join(here, "web", "dist-st", "assets", "*.js"))
    assert sql.index("REMOVE @&DB.&SCHEMA.STG_ACCESS_APP/web/dist-st/assets/") < sql.index("PUT 'file://&HERE/web/dist-st/assets/*'")
    pin = re.search(r"^\s*-\s*streamlit=(\d+)\.(\d+)", open(os.path.join(here, "environment.yml"), encoding="utf-8").read(), re.M)
    assert pin and (int(pin[1]), int(pin[2])) >= (1, 30), "environment.yml: pin streamlit (1.30+)"
    assert f"streamlit={pin[1]}.{pin[2]}" in open(os.path.join(here, "web", "ST.md"), encoding="utf-8").read()


def test_setup_errors():
    """Clear messages instead of Snowflake syntax errors or a KeyError: unfilled settings, an unknown &NAME, a file
    a PUT needs; a local run without .env is not "inside Snowflake" and says to create .env."""
    import run_sql
    import sf
    old = dict(run_sql.NAMES)
    try:
        run_sql.NAMES.update(DB="<DB>")
        for f in (run_sql.check_names, lambda: run_sql.fill("USE &NO_SUCH")):
            try:
                f()
                raise AssertionError(f)
            except SystemExit as x:
                assert "DB" in str(x) or "NO_SUCH" in str(x), x
    finally:
        run_sql.NAMES.clear()
        run_sql.NAMES.update(old)
    assert run_sql.missing_files("PUT 'file://&HERE/no_such_dir/.env' @S;\nPUT 'file://&HERE/web/dist-st/assets/*' @S;") == ["no_such_dir/.env"]
    env = {k: os.environ.pop(k) for k in ("SNOWFLAKE_ACCOUNT", "FAKE", "INSIDE") if k in os.environ}
    try:
        assert a.in_snowflake() is False  # no snowpark session here, whatever SNOWFLAKE_ACCOUNT says
        os.environ["INSIDE"] = "1"
        assert a.in_snowflake() is True
        os.environ.pop("INSIDE")
        try:
            sf.connect()
            raise AssertionError("connected without settings")
        except RuntimeError as x:
            assert "copy .env.example to .env" in str(x) and "--fake" in str(x)
    finally:
        os.environ.pop("INSIDE", None)
        os.environ.update(env)


def test_kinds():
    assert {"USERADMIN", "ORGADMIN", "ACCOUNTADMIN"} <= a.ADMIN
    k = a.kind_of
    assert [k("ANALYST_01"), k("SYSADMIN"), k(F + "ANALYST"), k(T + "SALES_CORE_READ"), k("PUBLIC"), k("GRP_ANALYSTS"),
            k("SALES.CORE.TBL_CUSTOMER"), k("ACCOUNT")] == \
        ["user", "admin", "functional", "technical", "group", "group", "object", "object"]


def test_cycle():
    a.build(tiny([("A", "B"), ("B", "A")], [("A", "U")], [("B", "SELECT", "TABLE", "DB.S.T")]))
    assert sorted(a.walk("U", True)) == [["U", "A"], ["U", "A", "B"], ["U", "PUBLIC"]]
    assert len(a.held("A")) == 2 and not a.capped
    assert set(a.bfs(["A"])) == {"A", "B"}


def test_review_logic():
    """Review 2026-11-09: PUBLIC is in every session, default role only, rule 15 scope, role loops."""
    can = a.can("ADMIN_01", "USAGE", "WH_SALES_XS")  # through PUBLIC: active with or without secondary roles
    assert can["paths"] and all("secondary" not in q["how"] for q in can["paths"] if "PUBLIC" in q["path"]), can["paths"]
    d = tiny([("F_A", "F_B"), ("F_C", "F_C2")], [("F_A", "U"), ("F_B", "U"), ("F_C2", "U")],
             [("F_A", "SELECT", "TABLE", "D.S.T"), ("F_C", "SELECT", "TABLE", "D.S.T2")])
    d["USER"] = [dict(USER_NAME="U", DEFAULT_ROLE="F_A")]
    a.build(d)
    g = {r["object"]: r for r in a.grants("U", True, True)}  # only F_A in session: one route, not also U > F_B > F_A
    assert g["D.S.T"]["count"] == 1 and g["D.S.T"]["path"] == ["U", "F_A", "D.S.T"] and "D.S.T2" not in g
    assert [q["path"] for q in a.can("U", "SELECT", "D.S.T", default_only=True)["paths"]] == [["U", "F_A", "D.S.T"]]
    assert "secondary" not in a.can("U", "SELECT", "D.S.T")["paths"][0]["how"]
    assert "secondary" in a.can("U", "SELECT", "D.S.T2")["paths"][0]["how"]  # F_C2 is not the default role
    a.build(a.fake())  # rule 15: future SELECT on sensitive tables, not the IaC owner's future OWNERSHIP
    r15 = [x for x in a.rule_rows() if x["num"] == "15"]
    assert len(r15) == 1 and r15[0]["detail"].startswith("SELECT on future tables in SALES.CORE")
    assert any(r == T + "SALES_CORE_OWNER" and k == "FUTURE TABLE" for r, pv, k, o in a.privs)
    # a role loop: A -> B, A -> C, B <-> C. Counted and listed walks differ there, so the app warns
    a.build(tiny([("B", "A"), ("C", "A"), ("C", "B"), ("B", "C")], [("A", "U")], [("B", "SELECT", "TABLE", "D.S.T")]))
    assert a.loops() == [["B", "C"]]
    assert a.grants("U", True)[0]["count"] == 1 and len(a.can("U", "SELECT", "D.S.T")["paths"]) == 2
    a.build(tiny([("B", "A"), ("C", "A"), ("C", "B"), ("B", "C")], [("A", "U")],
                 [("B", "SELECT", "TABLE", "D.S.T"), ("C", "SELECT", "TABLE", "D.S.T2")]))
    both = {"D.S.T", "D.S.T2"}  # the Access graph's "leads to" goes round the loop
    assert a.access_graph("user", "U")["leads"]["B"] == both and a.access_graph("role", "A")["leads"]["C"] == both
    a.build(a.fake())
    assert a.loops() == []


def test_public():
    a.build(tiny([], [("R1", "U1"), ("R2", "U2")], [("PUBLIC", "SELECT", "TABLE", "DB.S.T")]))
    assert len(a.can("U1", "SELECT", "DB.S.T")["paths"]) == 1
    assert a.object_stats("DB.S.T")["users"] == 2 and len(a.matrix("DB.S.T")) == 2
    assert a.role_stats("PUBLIC")["users"] == 2
    assert a.can("U1", "SELECT", "DB.S.T")["options"][0]["affects"] == 2  # only the PUBLIC grant can be revoked
    # Snowflake's defaults on PUBLIC (account privileges, SNOWFLAKE.* database roles) are not rule 9
    a.build(tiny([("SNOWFLAKE.CORTEX_USER", "PUBLIC")], [("R1", "U1")],
                 [("PUBLIC", "VIEW LINEAGE", "ACCOUNT", "ACCOUNT"), ("PUBLIC", "SELECT", "TABLE", "DB.S.T")]))
    assert [x["detail"] for x in a.rules_admin() if x["num"] == "9"] == ["SELECT on TABLE DB.S.T"]
    assert not a.admin_people() and a.account_privs("U1", True)
    # Critical: an admin-level account privilege on PUBLIC; an admin role held by someone who never logged in
    a.build(tiny([("SYSADMIN", "R1")], [("R1", "U1"), ("ACCOUNTADMIN", "U2")],
                 [("PUBLIC", "MANAGE GRANTS", "ACCOUNT", "ACCOUNT"), ("PUBLIC", "SELECT", "TABLE", "DB.S.T")]))
    sev = {(x["num"], x["detail"]): x["severity"] for x in a.rule_rows() if x["num"] in ("5", "9")}
    assert sev[("9", "MANAGE GRANTS on ACCOUNT ACCOUNT")] == "Critical" and sev[("9", "SELECT on TABLE DB.S.T")] == "High"
    assert sev[("5", "SYSADMIN")] == sev[("5", "ACCOUNTADMIN")] == "Critical"  # tiny(): nobody has logged in
    a.profile["U1"] = dict(LAST_SUCCESS_LOGIN=a.ref_time())
    a.memo.clear()
    assert [x["severity"] for x in a.rules_admin() if x["num"] == "5" and x["grantee"] == "U1"] == ["High"]


def test_cap():
    chain = [f"R{i:02}" for i in range(60)]
    a.build(tiny(list(zip(chain[1:], chain)), [("R00", "U")], [("R59", "SELECT", "TABLE", "DB.S.T")]))
    deepest = max(len(p) - 1 for p in a.walk("U", True))
    assert deepest == a.MAX_HOPS and a.capped == {"U"}
    assert a.grants("U", True) == []  # R59 is beyond the cap
    a.capped.clear()
    a.walk("U", True, limit=10)
    assert not a.capped  # a depth limit is not the safety cap


def test_new_rules():
    rows = a.rule_rows()
    by = lambda num: {x["grantee"]: x for x in rows if x["num"] == num}
    assert all("edge" in x for x in rows) and all(x["edge"] for x in rows if 18 <= int(x["num"]) <= 23)  # 24-28: what was done, on no grant
    r18 = by("18")
    assert set(r18) == {T + "SHARED_LOGGING_READ", T + "SALES_PIPELINE_EXECUTE", T + "SALES_PIPELINE_WRITE"}
    assert r18[T + "SALES_PIPELINE_WRITE"]["detail"].endswith("missing DELETE, TRUNCATE")
    assert r18[T + "SALES_PIPELINE_WRITE"]["sql"] == "" and r18[T + "SHARED_LOGGING_READ"]["edge"] == \
        (T + "SHARED_LOGGING_READ", "SHARED.LOGGING.TBL_LOGGING", "INSERT")
    assert set(by("19")) == {F + "ENGINEER", "ENGINEER_01"}  # SVC_DEPLOY (service) and F_DEPLOY (build) are fine
    assert by("19")["ENGINEER_01"]["edge"] == (T + "SALES_PIPELINE_EXECUTE", "ACCOUNT", "EXECUTE TASK")
    t = by("20")[T + "SALES_PIPELINE_EXECUTE"]
    assert "runs as its owner " + T + "SALES_PIPELINE_OWNER" in t["detail"] and t["severity"] == "High"
    assert list(by("21")) == [T + "SALES_CORE_EXECUTE"]  # MODIFY by the owner role is fine
    assert by("21")[T + "SALES_CORE_EXECUTE"]["sql"] == f"REVOKE OPERATE ON WAREHOUSE WH_SALES_XS FROM ROLE {T}SALES_CORE_EXECUTE;"
    s = by("22")[F + "SUPPORT"]
    assert s["edge"] == (T + "SALES_PIPELINE_READ", "SALES.PIPELINE.STR_CUSTOMER", "SELECT") and s["path"][-1] == \
        "SALES.PIPELINE.STR_CUSTOMER"
    r23 = by("23")
    assert set(r23) == {T + "FINANCE_REPORT_READ", F + "REPORTING_RO", F + "FINANCE_REPORTING", F + "MARKETING"}
    assert r23[F + "MARKETING"]["detail"].endswith("heuristic: behaviour") and r23[F + "REPORTING_RO"]["detail"].endswith("both")
    assert all(x["edge"] == (T + "FINANCE_REPORT_READ", "FINANCE.REPORT", "CREATE VIEW") for x in r23.values())
    assert by("6")["SALES.CORE.TBL_CUSTOMER"]["edge"] is None  # object finding: no edge
    assert by("14")["GRP_EMEA_ALL"]["edge"][1:] == ("FINANCE.REPORT.TBL_REVENUE", "SELECT")
    # CAP_PRIVS is a setting: READ may INSERT too, no EXECUTE / OWNER sets -> only the partial write set is left
    env = dict(os.environ, CAP_PRIVS='{"READ": ["SELECT", "USAGE", "INSERT"], "WRITE": ["INSERT", "UPDATE", "DELETE", '
                                     '"TRUNCATE"]}')
    out = subprocess.run([sys.executable, "-c", "import access as a; a.build(a.fake()); "
                          "print(sorted(x['grantee'] for x in a.rule_rows() if x['num'] == '18'))"],
                         env=env, capture_output=True, text=True, check=True).stdout
    assert out.strip() == f"['{T}SALES_PIPELINE_WRITE']"
    # a stage's own privileges are READ and WRITE: standard for READ / WRITE roles, no rule 18
    a.build(tiny([], [], [(T + "D_S_READ", "USAGE", "STAGE", "D.S.STG"), (T + "D_S_READ", "READ", "STAGE", "D.S.STG"),
                          (T + "D_S_WRITE", "READ", "STAGE", "D.S.STG"), (T + "D_S_WRITE", "WRITE", "STAGE", "D.S.STG")]))
    assert a.unusual() == []
    # rule 17 review hint: no fix edges, but its edge is still the write arrow (holder, object, privilege)
    a.build(a.fake())
    r17 = [x for x in a.rule_rows() if x["num"] == "17" and not x["edges"]]
    assert r17 and all(x["edge"][2] and a.role_kind(x["edge"][1]) == "object" for x in r17)


def test_fast():
    """Counted paths and lazily listed chains equal the full enumeration on the fake data."""
    for n, user in [(u, True) for u in a.users] + [(r, False) for r in a.roles]:
        for lim in (None, 1, 2, 3, 5):
            for only in ([False, True] if user else [False]):
                slow = a.group(((pv, k, o), p + [o]) for pv, k, o, p in a.access_of(n, user, only, lim))
                cnt = a.grant_count(n, user, only, lim)  # before grants(): counted from the walk, no rows built
                fast = {(r["privilege"], r["type"], r["object"]): r for r in a.grants(n, user, only, lim)}
                assert set(slow) == set(fast) and cnt == len(fast) == a.grant_count(n, user, only, lim), (n, lim)
                rs = a.grants(n, user, only, lim)  # server.user_rows sorts by type only: it keeps this order
                assert rs == sorted(rs, key=lambda r: (r["object"], r["privilege"], r["type"])), n
                assert all(fast[k]["paths"] == ps and fast[k]["count"] == len(ps) for k, ps in slow.items()), (n, lim)
                slow = a.group((p[-1], p) for p in a.walk(n, user, only, lim) if len(p) > 1)
                fast = {r["role"]: r for r in a.reach(n, user, only, lim)}
                assert set(slow) == set(fast) and all(fast[r]["paths"] == ps for r, ps in slow.items()), (n, lim)
    assert a.paths_note(a.grants("FIN_01", True)[0]) == ""
    a.MAX_PATHS = 1  # cut lists: counts stay exact, the shortest path is kept
    try:
        r = next(x for x in a.grants("ENGINEER_01", True) if x["privilege"] == "SELECT"
                 and x["object"] == "SALES.CORE.TBL_CUSTOMER")
        assert r["count"] == 3 and len(r["paths"]) == 1 and len(r["path"]) == 4 and a.paths_note(r) == "first 1 of 3"
    finally:
        a.MAX_PATHS = int(os.environ.get("MAX_PATHS", "200"))
    a.build(tiny([("B", "A"), ("C", "B"), ("C", "A"), ("A", "C")], [("A", "U")], [("C", "SELECT", "TABLE", "D.S.T")]))
    r = a.grants("U", True)[0]  # the loop C -> A is cut, both ways to C count
    assert r["count"] == 2 and r["paths"] == [["U", "A", "C", "D.S.T"], ["U", "A", "B", "C", "D.S.T"]] and not a.capped


def test_duck_reach():
    """The DuckDB walk (duck(): role path counts per hop) answers who loses access and the rule 17 / 23 pre-filter
    exactly as the Python walk does: every fix edge of the fake data and big(); a loop falls back to Python."""
    for d in (a.fake(), big()):
        a.build(d)
        es = [e for f in a.findings() for e in f["edges"]]
        want = {a.lose_key(e): a.losing(e) for e in es}
        a.lose_all(es)
        assert all(a.memo[k] == v for k, v in want.items())
        n17, n23 = a.readonly_writes(), a.rule23()
        a.memo["shares"] = None  # the walk over every role
        assert n17 == a.readonly_writes() and n23 == a.rule23()
    d = a.fake()
    d["GRANT"] = d["GRANT"] + [dict(GRANTEE_ROLE=a.TECH + "SALES_CORE_READ", PRIVILEGE="USAGE", GRANTED_ON="ROLE",
                                    OBJECT_NAME=a.FUNC + "ENGINEER", IS_FUTURE=False)]
    a.build(d)
    assert a.loops() and a.duck() is None
    a.build(a.fake())
    a.readonly_writes()
    n = len(a.DUCKS)  # earlier tests' data sets kept in built hold theirs
    a.what_if([{"op": "drop_role", "role": a.FUNC + "ENGINEER"}])  # What if opens no DuckDB
    assert len(a.DUCKS) == n
    for i in range(a.KEEP_BUILT + 3):  # a data set dropped from built frees its own
        a.build(a.fake(), ("k", i))
        a.readonly_writes()
    gc.collect()
    assert len(a.DUCKS) <= n + a.KEEP_BUILT + 1, (n, len(a.DUCKS))


def test_admin_tie():
    """Two holders equally near an admin role: the one that gives the most, whatever the hash order."""
    assert a.admin_via("SALES.CORE.TBL_CUSTOMER")["SYSADMIN"][-2] == a.TECH + "SALES_CORE_OWNER"


def test_lean():
    """A graph's first drawing leaves out PUBLIC, databases and schemas, future grants, and says so; never to nothing."""
    g, every = a.graph_input("ENGINEER_01", user=True, lean=True), a.graph_input("ENGINEER_01", user=True)
    nodes = {n for _, ns in g["lanes"] for n in ns}
    assert g["level"] == "object" and "PUBLIC" not in nodes and not nodes & {o for o, k in a.kinds.items() if k in ("DATABASE", "SCHEMA")}
    assert g["left"] and not every["left"] and every["shown"] > g["shown"], (g["left"], g["shown"])
    assert a.graph_input("PUBLIC", user=False, lean=True) is not None
    obj = next(r["object"] for r in a.grants("ANALYST_01", True) if r["type"] == "TABLE" and "PUBLIC" not in r["holders"])
    data = a.fake()
    data["GRANT"].append(next(g for g in data["GRANT"] if g["OBJECT_NAME"] == obj and g["PRIVILEGE"] == "SELECT") | dict(GRANTEE_ROLE="PUBLIC"))
    a.build(data)
    try:  # a role gives it and PUBLIC too (as WH_SALES_XS already): drawn without PUBLIC, and said
        g = a.graph_input("ANALYST_01", user=True, lean=True)
        assert "2 with a PUBLIC route too" in g["left"] and "PUBLIC" not in {n for _, ns in g["lanes"] for n in ns}, g["left"]
        assert all(r["paths"] for r in g["rows"])
    finally:
        a.build(a.fake())
    for u in a.users:  # with the default role only: no row without a way to it
        assert all(r["paths"] for r in (a.graph_input(u, user=True, lean=True, default_only=True) or dict(rows=[]))["rows"]), u
    for u in a.users:  # whoever reaches something still has a graph
        assert bool(a.graph_input(u, user=True, lean=True)) == bool(a.graph_input(u, user=True)), u


def test_counted():
    """Can they?, Where to cut, Remove, loses, held, grantees, brings and What changed's facts count over the role graph
    and walk by reach: the same answers as the full listing (access_of, up, access_objects), and with MAX_PATHS=2 the
    same counts, choke points, cuts and shortest paths."""
    subs = [(u, True) for u in a.users] + [(r, False) for r in a.roles]
    cases = [(n, u, r["privilege"], r["object"]) for n, u in subs for r in a.grants(n, u)][::2]
    pairs = lambda p: set(zip(p, p[1:]))
    got = {}
    for n, u, pv, o in cases:
        ps = sorted((p + [o] for q, k, x, p in a.access_of(n, u) if q == pv and x == o), key=len)
        c = a.can(n, pv, o, is_user=u)
        assert [x["path"] for x in c["paths"]] == ps and c["count"] == len(ps), (n, pv, o)
        assert c["choke"] == [r for r in ps[0][1:-1] if all(r in p for p in ps)], (n, pv, o)
        cut = a.cut_points(n, [pv], o, u)
        assert all(all((e["grantee"], e["to"]) in pairs(p) for p in ps for e in x["edges"]) for x in cut), (n, pv, o)
        got[(n, u, pv, o)] = (c["count"], c["choke"], c["options"], c["paths"][0], cut)
    for x in a.users:
        for r in a.roles_of.get(x, []):
            g = a.group(((pv, o), p) for pv, k, o, p in a.access_of(x, True))
            assert a.loses(x, x, r) == sorted(k for k, ps in g.items() if all((x, r) in pairs(p) for p in ps)), (x, r)
    old = {(x, o["object"]): (o["level"], o["privileges"]) for x in a.users for o in a.access_objects(a.grants(x, True), True)
           if o["category"] == "data" and o["level"] and a.is_data(o["type"])}
    f = a.facts()  # per granted role, never per (user, object): the pairs come back from fact_level
    pairs = lambda f: {(x, o): v for x, rs in f["of"].items() for o in sorted(set().union(*(a.side_reach(f, r) for r in rs)))
                       if (v := a.fact_level(f, rs, o))[0]}
    assert pairs(f) == old
    with a.loaded(a.fake_previous()):
        g = a.facts()
    now, was, rank = pairs(f), pairs(g), a.LEVELS.index
    for x, y in ((f, g), (g, f)):  # moved() looks only at the roles that changed: the same as comparing every pair
        px, py = pairs(x), pairs(y)
        assert a.moved(x, y) == [k for k, (lv, _) in px.items() if k not in py or rank(lv) > rank(py[k][0])]
    assert a.moved(f, g) and a.moved(g, f) and now != was
    for r in a.roles[::5]:
        for o in a.objects[::7]:
            rows = a.grants(r)
            os_ = [x for x in a.access_objects([q for q in rows if q["object"] != o]) if x["category"] == "data" and x["level"]]
            assert a.brings(r, o)["extra"] == sum(q["object"] != o for q in rows)
            assert sum(e["count"] for e in a.brings(r, o)["also"]) <= len(os_)
    ups = {(r, k): [p for p in a.up([r])] for r in a.roles for k in (0,)}
    held = {r: a.held(r) for r in a.roles}
    for r, rows in held.items():
        for x in rows:
            ps = [p[::-1] for p in ups[(r, 0)][1:] if a.node_name(p[-1]) == x["grantee"] and a.from_user(p[::-1]) == (x["kind"] == "user")]
            assert x["paths"] == sorted(ps, key=len) and x["count"] == len(ps), (r, x["grantee"])
    gr = {o: a.grantees(o) for o in a.objects}
    a.MAX_PATHS = 2  # lists cut: counts, choke points, cuts and the shortest path stay
    try:
        for (n, u, pv, o), (count, choke, options, first, cut) in got.items():
            c = a.can(n, pv, o, is_user=u)
            assert (c["count"], c["choke"], c["options"], c["paths"][0]) == (count, choke, options, first), (n, pv, o)
            assert len(c["paths"]) <= 2 and a.cut_points(n, [pv], o, u) == cut, (n, pv, o)
        for r, rows in held.items():
            now = {(x["grantee"], x["kind"]): x for x in a.held(r)}
            assert all((x["count"], x["path"], x["only_via"]) == (now[(x["grantee"], x["kind"])]["count"],
                       now[(x["grantee"], x["kind"])]["path"], now[(x["grantee"], x["kind"])]["only_via"]) for x in rows), r
        for o, rows in gr.items():
            assert [(x["grantee"], x["privilege"], x["count"], x["path"]) for x in a.grantees(o)] == \
                [(x["grantee"], x["privilege"], x["count"], x["path"]) for x in rows], o
    finally:
        a.MAX_PATHS = int(os.environ.get("MAX_PATHS", "200"))


def test_built():
    """build() keeps a few data sets built by key: switching back (shared / My access, builtin=1) rebuilds nothing."""
    d = a.fake()
    a.build(d, "one")
    rows = a.cached("rows", a.rule_rows)
    a.build(a.only(d, "ANALYST_01"), "two")
    assert a.users == ["ANALYST_01"] and "rows" not in a.memo
    a.build(d, "one")
    assert a.memo["rows"] is rows and len(a.users) == len(set(a.profile) | set(a.roles_of)) > 1
    a.build(d, "one", True)  # builtin=1 is another data set
    assert "rows" not in a.memo
    kept = list(a.built)  # a build without a key (What changed, What if) keeps no copy and evicts no kept set
    with a.loaded(d):
        pass
    a.what_if([dict(op="revoke_role_from_user", user="ANALYST_01", role=a.roles_of["ANALYST_01"][0])])
    assert list(a.built) == kept and a.memo["key"] == ("one", True)


def test_admin_paths():
    """Rule 5 and the admin paths: 512 paths to SYSADMIN do not hide ACCOUNTADMIN, shortest first per admin role."""
    links = [("L1A", "A"), ("L1B", "A"), ("SYSADMIN", "L9A"), ("SYSADMIN", "L9B"), ("GX", "B"), ("ACCOUNTADMIN", "GX")]
    links += [(f"L{i + 1}{y}", f"L{i}{x}") for i in range(1, 9) for x in "AB" for y in "AB"]
    a.build(tiny(links, [("A", "BOB"), ("B", "BOB")]))
    ps = a.admin_paths("BOB", True)
    assert {p[-1] for p in ps} == {"ACCOUNTADMIN", "SYSADMIN"} and ["BOB", "B", "GX", "ACCOUNTADMIN"] in ps
    assert sorted((c[2], c[3]) for c in a.checks() if c[0] == "5") == [("BOB", "ACCOUNTADMIN"), ("BOB", "SYSADMIN")]


def test_shortest_default():
    """Default role only: the default role's 3-hop start does not beat a shorter route through PUBLIC."""
    d = tiny([("X1", "GALL"), ("DR", "X1"), ("TR", "DR"), ("GP", "PUBLIC"), ("TR", "GP")], [("GALL", "BOB")])
    d["USER"][0]["DEFAULT_ROLE"] = "DR"
    a.build(d)
    sts, kids, _, hops = a.fast("BOB", True, True)
    assert a.shortest(sts, kids, hops)["TR"] == ["BOB", "PUBLIC", "GP", "TR"]


def test_builtin():
    """Snowflake's built-in grants through PUBLIC: left out by default (one fold box in graphs), never rule 9 or 13;
    the database with 18 database roles held by two group roles."""
    info, rules = a.builtin_info(), Counter(c[0] for c in a.checks())
    assert info["grants"] == len(a.hidden) > 300 and {"SNOWFLAKE.CORTEX_USER", "SNOWFLAKE.PUBLIC"} <= set(info["roles"])
    assert not [n for n in a.roles + a.objects if a.is_builtin(n)]
    assert a.is_builtin("SYSTEM$STREAMLIT_NOTEBOOK_WH") and a.is_builtin("SYSTEM_COMPUTE_POOL_GPU") and not a.is_builtin("SNOWFLAKE")
    g = a.graph_input("ANALYST_01")
    assert g["lanes"][-1][1][-1] == a.BUILTIN_NODE and g["kinds"][a.BUILTIN_NODE] == "fold"
    assert ("PUBLIC", a.BUILTIN_NODE, "use", "USAGE", info["objects"]) in g["edges"]
    assert a.BUILTIN_NODE in a.role_graph("PUBLIC", a.held("PUBLIC"))[0][-1][1]
    n, extra = len(a.grants("ANALYST_01", True)), len({(x["PRIVILEGE"], x["OBJECT_NAME"]) for x in a.hidden
                                                         if x["GRANTED_ON"] not in a.ROLE_ON})
    dw = [r for r in a.roles if r.startswith("DW.")]
    assert len(dw) == 18 and {a.role_kind(r) for r in dw} == {"database"}
    assert {p for r in dw for p in a.held_by[r] if p not in dw} == {"GRP_DW_ENGINEERS", "GRP_DW_READERS"}
    reach = {x["role"]: x["path"] for x in a.reach("DW_DEV_01", True)}
    assert reach["DW.SC_R_ODS"] == ["DW_DEV_01", "GRP_DW_ENGINEERS", "DW.SC_M_ODS", "DW.SC_W_ODS", "DW.SC_R_ODS"]
    assert not [r for r in a.grants("DW_BI_01", True) if r["cls"] == "write"]
    a.build(a.fake(), builtin=True)
    assert a.builtin_info() is None and len(a.grants("ANALYST_01", True)) == n + extra
    assert sum(o.startswith("SNOWFLAKE.CORE.FN_") for o in a.objects) >= 200
    assert a.role_kind("SNOWFLAKE.CORTEX_USER") == "database" and "SNOWFLAKE.CORTEX_USER" in {
        x["role"] for x in a.reach("ANALYST_01", True)}
    assert Counter(c[0] for c in a.checks()) == rules  # the same findings: no rule 9 on them, no orphan learning role


def test_whatif_indirect():
    """A role held further down can be taken away: cut where it is granted, on the grantee's paths; then unreached."""
    r, g = next((r, g) for r in sorted(a.roles) for g in sorted(a.ups(r)[0] - {r})
                if r not in a.holds.get(g, []) and g != "PUBLIC" and not any(x in a.ADMIN for x in a.ups(r)[0]))
    via = {h for h in a.held_by[r] if g in a.ups(h)[0]}
    w = a.what_if([dict(op="revoke_role_from_role", role=r, grantee=g)])
    assert "held through" in w["changes"][0]["label"] and all(h in w["sql"] for h in via), w["changes"][0]
    cut, _ = a.changes_of([dict(op="revoke_role_from_role", role=r, grantee=g)])
    assert cut["link"] == {(r, h) for h in via}
    u = next(u for u in sorted(a.users) if a.roles_of.get(u) and r not in a.roles_of[u] and u in a.ups(r)[1]
             and "PUBLIC" not in a.held_by.get(r, []))
    cut, _ = a.changes_of([dict(op="revoke_role_from_user", role=r, user=u)])
    assert cut["link"] and not cut["user"]
    try:
        a.changes_of([dict(op="revoke_role_from_role", role=r, grantee=r + "_NOPE")])
        raise AssertionError("no error")
    except ValueError as x:
        assert "does not reach" in str(x)


def test_learning_role():
    """SNOWFLAKE_LEARNING_* is no built-in: what its role holds counts for everyone through PUBLIC; its default link from
    PUBLIC is no rule 9 finding, a grant PUBLIC holds on its objects is."""
    for pv, o in [("CREATE SCHEMA", "SNOWFLAKE_LEARNING_DB"), ("USAGE", "SNOWFLAKE_LEARNING_DB"), ("USAGE", "SNOWFLAKE_LEARNING_WH")]:
        assert [p["path"] for p in a.can("ANALYST_01", pv, o)["paths"]] == [
            ["ANALYST_01", "PUBLIC", "SNOWFLAKE_LEARNING_ROLE", o]]
    assert not [g for g in a.hidden if "LEARNING" in g["GRANTEE_ROLE"] + g["OBJECT_NAME"]]
    nine = lambda: [c for c in a.checks() if c[0] == "9" and "LEARNING" in str(c)]
    assert not nine()
    d = a.fake()
    d["GRANT"].append(dict(GRANTEE_ROLE="PUBLIC", PRIVILEGE="USAGE", GRANTED_ON="DATABASE", OBJECT_NAME="SNOWFLAKE_LEARNING_DB",
                           IS_FUTURE=False))
    a.build(d)
    assert len(nine()) == 1
    a.build(a.fake())


def test_builtin_on():
    """The built-in grants left out on an object or on its database and schema."""
    assert a.builtin_on("SYSTEM_COMPUTE_POOL_CPU") == dict(grants=1, roles=["PUBLIC"])
    assert a.builtin_on("SALES.CORE.TBL_CUSTOMER") is None and a.builtin_on("SNOWFLAKE_LEARNING_DB") is None
    d = a.fake()
    d["GRANT"] += [dict(GRANTEE_ROLE=r, PRIVILEGE="USAGE", GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=False)
                   for r, k, o in [("SNOWFLAKE.CORE_VIEWER", "DATABASE", "SALES"), ("SNOWFLAKE.ML_USER", "SCHEMA", "SALES.CORE")]]
    a.build(d)
    assert a.builtin_on("SALES.CORE.TBL_CUSTOMER") == dict(grants=2, roles=["SNOWFLAKE.CORE_VIEWER", "SNOWFLAKE.ML_USER"])
    a.build(d, builtin=True)
    assert a.builtin_on("SALES.CORE.TBL_CUSTOMER") is None
    a.build(a.fake())


def test_whatif():
    """What if: revokes simulated in memory, the loaded lookups untouched; the scoped rule recheck equals a rebuild."""
    keep = (a.roles, list(a.privs), list(a.role_grants), dict(a.holds), a.cached("findings", a.findings))
    nine = next(x for x in a.rule_rows() if x["num"] == "9")
    pub = a.what_if([dict(op="empty_public")])
    lost = {x["user"] for x in pub["users"] if "WH_SALES_XS" in {r["object"] for r in x["lost_rows"]}}
    assert len(lost) == nine["affects"] == len(a.users) - 3 and pub["counts"]["users"] == len(a.users)  # VIEW LINEAGE
    kept = {x["user"]: x["kept_rows"][0] for x in pub["users"] if x["kept_rows"]}
    assert set(kept) == {"ANALYST_01", "ANALYST_02", "ENGINEER_01"} and {x["via"][-2] for x in kept.values()} == {F + "ANALYST"}
    assert pub["sql"] == "REVOKE USAGE ON WAREHOUSE WH_SALES_XS FROM ROLE PUBLIC; REVOKE VIEW LINEAGE ON ACCOUNT FROM ROLE PUBLIC; REVOKE ROLE SNOWFLAKE_LEARNING_ROLE FROM ROLE PUBLIC;"
    assert [(f["num"], f["status"]) for f in pub["findings"]] == [("9", "fixed"), ("13", "new")]  # 13: the learning role, held by PUBLIC only
    assert pub["summary"].startswith(f"{len(a.users)} users lose access to 4 objects; 3 keep access")
    w = a.what_if([dict(op="revoke_role_from_role", role=T + "SALES_CORE_READ", grantee=F + "ANALYST")])
    u = {x["user"]: x for x in w["users"]}
    assert set(u) == {"ANALYST_01", "ANALYST_02", "ENGINEER_01"} and w["sql"] == f"REVOKE ROLE {T}SALES_CORE_READ FROM ROLE {F}ANALYST;"
    assert "SALES.CORE.TBL_CUSTOMER" in {r["object"] for r in u["ANALYST_01"]["lost_rows"]}
    assert u["ENGINEER_01"]["lost"] == 0 and u["ENGINEER_01"]["kept_roles"][0]["through"] == F + "ENGINEER"
    w = a.what_if([dict(op="revoke_role_from_user", role="GRP_ANALYSTS", user="ANALYST_01")])
    assert {(pv, r["object"]) for r in w["users"][0]["lost_rows"] for pv in r["privileges"]} == set(
        a.loses("ANALYST_01", "ANALYST_01", "GRP_ANALYSTS"))
    assert ("10", "ANALYST_01", "fixed", False) in {(f["num"], f["grantee"], f["status"], f["changed"]) for f in w["findings"]}
    w = a.what_if([dict(op="revoke_priv", role=T + "SALES_MART_OWNER", privilege="OWNERSHIP", object="SALES.MART.VW_CUSTOMER")])
    assert w["objects"] == [dict(object="SALES.MART.VW_CUSTOMER", type="VIEW", sensitive=True, unreached=False, ownerless=True)]
    assert w["sql"].startswith("GRANT OWNERSHIP ON VIEW SALES.MART.VW_CUSTOMER TO ROLE <new owner role>")
    w = a.what_if([dict(op="drop_role", role=F + "ENGINEER")])
    fixed = {(f["num"], f["grantee"]) for f in w["findings"] if f["status"] == "fixed" and not f["changed"]}
    assert {("4", F + "ENGINEER"), ("19", F + "ENGINEER")} <= fixed and w["sql"] == f"DROP ROLE {F}ENGINEER;"
    assert T + "SALES_CORE_WRITE" in {r["role"] for r in w["roles"] if r["orphan"]}
    assert "HR.PEOPLE.TBL_EMPLOYEE" in {x["object"] for x in w["objects"] if x["unreached"]}
    assert w["csv"][0] == dict(section="change", name=f"Drop role {F}ENGINEER", privilege="", type="", object="", cls="",
                               status="", path="", detail=f"DROP ROLE {F}ENGINEER;")
    assert (a.roles, a.privs, a.role_grants, a.holds) == keep[:4] and a.roles is keep[0]
    assert a.cached("findings", a.findings) is keep[4]  # the memo is back too
    for bad in ([dict(op="grant_role")], [dict(op="drop_role", role="PUBLIC")], [dict(op="drop_role", role="SYSADMIN")],
                [dict(op="revoke_role_from_user", role=F + "ENGINEER", user="ANALYST_01")],
                [dict(op="revoke_priv", role=F + "ANALYST", privilege="SELECT", object="NO.SUCH.TABLE")]):
        try:
            a.what_if(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    for ch in ([dict(op="empty_public")], [dict(op="drop_role", role=F + "ENGINEER")],
               [dict(op="revoke_role_from_user", role="GRP_ANALYSTS", user="ANALYST_02")],
               [dict(op="revoke_role_from_role", role=F + "FINANCE_EDITOR", grantee=F + "FINANCE_REPORTING")],
               [dict(op="revoke_priv", role=T + "SHARED_LOGGING_READ", privilege="INSERT", object="SHARED.LOGGING.TBL_LOGGING"),
                dict(op="drop_role", role="GRP_DW_READERS")]):
        w = a.what_if(ch)
        b3 = {(f["num"], f["grantee"], f["user"]) for f in a.findings()}
        a.build(a.without_cuts(a.fake(), a.changes_of(ch)[0]))
        a3 = {(f["num"], f["grantee"], f["user"]) for f in a.findings()}
        a.build(a.fake())
        got = lambda st: {(f["num"], f["grantee"], f["kind"] == "user") for f in w["findings"]  # noqa: E731
                          if f["status"] == st and not f["changed"]}
        assert got("fixed") == b3 - a3 and got("new") == a3 - b3, ch


def big():
    """2,000 objects (5 databases x 10 schemas x 40 tables), 300 roles (200 technical, 100 functional nested into
    earlier ones, so paths fan out), 500 users; BIG_01 holds the 10 last functional roles."""
    rnd, g = random.Random(7), []

    def grant(r, pv, k, o):
        g.append(dict(GRANTEE_ROLE=r, PRIVILEGE=pv, GRANTED_ON=k, OBJECT_NAME=o, IS_FUTURE=False))

    techs = []
    for d in range(5):
        for s in range(10):
            base = f"{T}DB{d}_S{s}"
            techs += [f"{base}_READ", f"{base}_WRITE", f"{base}_OWNER", f"{base}_EXECUTE"]
            grant(f"{base}_WRITE", "USAGE", "ROLE", f"{base}_READ")
            for i in range(40):
                o = f"DB{d}.S{s}.TBL_{i:02}"
                grant(f"{base}_OWNER", "OWNERSHIP", "TABLE", o)
                grant(f"{base}_READ", "SELECT", "TABLE", o)
                for pv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                    grant(f"{base}_WRITE", pv, "TABLE", o)
    funcs = [f"{F}TEAM_{i:03}" for i in range(100)]
    for i, f in enumerate(funcs):
        for t in rnd.sample(techs, 6):
            grant(f, "USAGE", "ROLE", t)
        for j in rnd.sample(range(i), min(i, 3)):
            grant(f, "USAGE", "ROLE", funcs[j])
    users = [f"U_{i:03}" for i in range(499)] + ["BIG_01"]
    ur = [(u, f) for u in users[:-1] for f in rnd.sample(funcs, 2)] + [("BIG_01", f) for f in funcs[-10:]]
    pc = "SNOWFLAKE.CORE.PRIVACY_CATEGORY"  # some sensitive columns and a row policy, so the sensitive rules work too
    tags = [dict(OBJECT_NAME=f"DB{d}.S0.TBL_{i:02}", DOMAIN="COLUMN", COLUMN_NAME="EMAIL", TAG_NAME=pc,
                 TAG_VALUE="IDENTIFIER", APPLY_METHOD="CLASSIFIED") for d in range(5) for i in range(10)]
    pol = [dict(POLICY_NAME="D.S.RAP", POLICY_KIND="ROW_ACCESS_POLICY", OBJECT_NAME="DB0.S0.TBL_00", COLUMN_NAME=None,
                ARG_COLUMNS="REGION", TAG_NAME=None, POLICY_BODY=f"IS_ROLE_IN_SESSION('{funcs[0]}')")]
    return dict(run={}, GRANT=g, USER_ROLE=[dict(USER_NAME=u, ROLE_NAME=r) for u, r in ur],
                USER=[dict(USER_NAME=u) for u in users], USAGE=[], TAG=tags, POLICY=pol)


PERF_SCALE = float(os.environ.get("PERF_SCALE", "1"))  # a slow machine: PERF_SCALE=2 doubles every budget


def timed(f, budget, reset=None, runs=5):
    """f() under budget (x PERF_SCALE) seconds, best of up to runs runs (reset() untimed before a retry, so caches
    start empty again): a slow run on a busy machine is not a regression, only a best run over budget is."""
    took, budget = [], budget * PERF_SCALE
    while len(took) < runs and (not took or min(took) >= budget):
        if took and reset:
            reset()
        t = time.perf_counter()
        f()
        took.append(time.perf_counter() - t)
    assert min(took) < budget, f"best {min(took):.1f} s of {len(took)} runs, budget {budget:.1f} s"


def test_perf():
    """Budgets with room for a busy machine: about half of each is what a laptop takes. PERF=0 skips it."""
    if os.environ.get("PERF") == "0":
        return
    d, got = big(), {}

    def first():
        a.build(d)
        got["rows"] = a.grants("BIG_01", True)
        got["groups"] = a.group_objects(got["rows"], "schema")
    timed(first, 5)
    rows, groups = got["rows"], got["groups"]
    assert len(a.objects) == 2000 and len(a.roles) >= 299 and len(a.users) == 500
    assert len({r["object"] for r in rows}) > 1000 and max(r["count"] for r in rows) > a.MAX_PATHS
    assert sum(g["objects"] for g in groups) == len({r["object"] for r in rows})

    def second():  # the graph, the rule checks, the summary and one busy object
        got["g"] = a.graph_input("BIG_01")
        a.rule_rows()
        a.grantees("DB0.S0.TBL_00")
        a.data_view("BIG_01", "DB0.S0.TBL_00", True)
    timed(second, 10, lambda: a.build(d))  # 4 - 6 s on a laptop
    g, n = got["g"], len({r["object"] for r in rows})
    assert g["header"] == f"{n:,} objects, grouped by {g['level']}" and g["level"] != "object"
    g = a.graph_input("BIG_01", groups[0]["group"])  # 40 tables in one schema: one type group
    assert g["level"] == "type" and g["lanes"][-1][1] == [groups[0]["group"] + " · TABLE"]
    for ch in ([dict(op="revoke_role_from_role", role=F + "TEAM_005", grantee=a.held_by[F + "TEAM_005"][0])],
               [dict(op="drop_role", role=F + "TEAM_010")]):  # what if: hundreds of users lose or keep access
        timed(lambda: got.update(w=a.what_if(ch)), 5, lambda: a.build(d))  # 1.5 - 3 s on a laptop
        assert got["w"]["counts"]["users"] > 10

    # the pages that listed every path before (review 2026-11-09): counted now, each well under its budget
    o = "DB0.S0.TBL_00"
    few = next(u for u in sorted(a.users) if not a.can(u, "INSERT", o)["paths"])  # no INSERT on o: nearest ways in
    held = list(dict.fromkeys(r["privilege"] for r in rows if r["object"] == o))
    most = max(rows, key=lambda r: r["count"])  # over MAX_PATHS routes: counted, a capped list
    rebuild = lambda: (a.build(d), a.cached("findings", a.findings))
    tabs = sorted({g["OBJECT_NAME"] for g in d["GRANT"] if g["GRANTED_ON"] == "TABLE"})
    many = [dict(DAY="2026-11-01", USER_NAME=f"U_{i % 499:03}", ROLE_NAME=f"{F}TEAM_{i % 100:03}", CLIENT="JDBC", ACTION="READ",
                 OBJECT_NAME=tabs[i * 7 % len(tabs)], QUERY_TYPE="SELECT", QUERIES=1, LAST_USED="2026-11-01 10:00", HOURS={}, APP=None)
            for i in range(600000)]

    def use():  # 600k activity rows: one person's use, and who used an object without a grant
        a.acts[:] = many
        a.kinds["DB0"] = "DATABASE"  # no grant on it in big(): a prefix match over every row
        try:
            return a.used_anyway("U_001", True, "DB0"), a.used_by("DB0", set())
        finally:
            a.acts.clear()
            del a.kinds["DB0"]
    steps = [  # (name, call, budget in s; best of 3, about a quarter of it on a laptop)
        ("access_objects", lambda: a.access_objects(rows, True), 1.5),
        ("can", lambda: got.update(c=a.can("BIG_01", most["privilege"], most["object"])), 1),
        ("cut_points", lambda: got.update(cut=a.cut_points("BIG_01", held, o)), 1),
        ("loses", lambda: [a.loses("BIG_01", "BIG_01", r) for r in a.roles_of["BIG_01"]], 1),
        ("can no", lambda: got.update(no=a.can(few, "INSERT", o)), 1),
        ("nearest", lambda: got.update(near=a.nearest(few, "INSERT", o)), 5),
        ("suggest", lambda: a.suggest(["SELECT"], o, few), 5),
        ("held, grantees", lambda: (a.held(T + "DB0_S0_READ"), a.grantees(o), a.admin_holders()), 1),
        ("facts", lambda: got.update(f=a.facts()), 8),
        ("review", lambda: got.update(rv=a.review("DB0")), 4),
        ("used_anyway", lambda: got.update(u=use()), 1),
        ("flow, grid", lambda: (a.sens_flow(), a.review_grid(), a.review_grid("db", "DB0"), a.review_grid(obj=o)), 4),
    ]
    for name, f, budget in steps:
        try:
            timed(f, budget, rebuild, runs=3)
        except AssertionError as x:
            raise AssertionError(f"{name}: {x}") from None
    assert all(got["u"])
    c = got["c"]
    assert c["count"] > a.MAX_PATHS >= len(c["paths"])
    assert not got["no"]["paths"] and got["no"]["closest"] and got["near"]
    assert len(got["f"]["of"]) == len(a.users) and not a.moved(got["f"], got["f"])
    assert len(got["rv"]) > 100000
    # rule 30 over views built on views: 300 objects each built from three others, chains to sensitive tables
    dep = dict(d, DEPENDENCY=[dict(OBJECT_NAME=tabs[i], OBJECT_TYPE="VIEW", REFERENCED_NAME=tabs[j], REFERENCED_TYPE="TABLE",
                                   DEPENDENCY_TYPE="BY_NAME") for i in range(1, 300) for j in {i - 1, i // 2, i // 3}])
    a.build(dep)
    timed(lambda: got.update(r30=a.rule30()), 2, lambda: a.build(dep), runs=3)  # under 0.5 s on a laptop
    assert got["r30"]


def test_group_graph():
    rows = a.grants("SVC_DEPLOY", True)
    gs = {g["group"]: g for g in a.group_objects(rows, "schema")}
    p = gs["SALES.PIPELINE"]  # 2 of them only owned (a Streamlit app, a notebook)
    assert p["objects"] == 11 and p["classes"] == ["own"] and p["holders"] == [T + "SALES_PIPELINE_OWNER"]
    assert gs["FINANCE.REPORT"]["sensitive"] == 2 and gs["FINANCE.REPORT"]["findings"] > 0
    # CREATE SCHEMA on database SALES: an object of its own at schema level, not a "SALES" group of 1
    assert gs["WH_SALES_XS"]["level"] == "object" and gs["SALES"]["level"] == "object"
    assert {g["group"] for g in a.group_objects(rows, "database")} == {"SALES", "SHARED", "FINANCE", "WH_SALES_XS",
                                                                      "WH_FINANCE_XS", "ACCOUNT", "SNOWFLAKE_LEARNING_DB", "SNOWFLAKE_LEARNING_WH"}  # learning: via PUBLIC
    assert a.group_objects(rows, "schema", [a.group_key(r, "schema") for r in rows]) == a.group_objects(rows, "schema")
    holders = {h for r in a.grants("ANALYST_01", True) if r["database"] == "SALES" for h in r["holders"]}
    assert set(next(g for g in a.group_objects(a.grants("ANALYST_01", True), "database")
                    if g["group"] == "SALES")["holders"]) == holders  # every holder, not one per row
    g = a.graph_input("SVC_DEPLOY", max_objects=41)
    assert g["level"] == "object" and g["header"] == "41 objects" and g["kinds"] == {a.BUILTIN_NODE: "fold"}
    g = a.graph_input("SVC_DEPLOY", max_objects=20)  # over the cap: grouped by schema (17 groups, under 20)
    assert g["header"] == "41 objects, grouped by schema" and g["lanes"][-1][0] == "Schemas"
    assert g["kinds"]["SALES.PIPELINE"] == "schema" and "SALES" not in g["kinds"] and "WH_SALES_XS" not in g["kinds"]
    assert (T + "SALES_PIPELINE_OWNER", "SALES.PIPELINE", "own", "OWNERSHIP", 11) in g["edges"]
    assert g["info"]["SALES.PIPELINE"]["count"] == 11 and "count" not in g["info"].get("SALES", {})
    g = a.graph_input("SVC_DEPLOY")  # over a lane's 12, and 17 schema groups: grouped by database
    assert g["header"] == "41 objects, grouped by database" and g["kinds"]["SALES"] == "database"
    assert g["info"]["SALES"]["count"] == 24 and g["info"]["SALES"]["noun"] == "objects"
    d = a.graph_input("SVC_DEPLOY", "SALES")  # a database: its schemas, its own grants as objects
    assert d["level"] == "schema" and "SALES" in d["lanes"][-1][1] and "SALES" not in d["kinds"]
    g = a.graph_input("SVC_DEPLOY", "SALES.PIPELINE", max_objects=3)
    assert g["header"] == "11 objects in SALES.PIPELINE, grouped by object type"
    assert [n for _, ns in g["lanes"][1:-1] for n in ns] == [F + "DEPLOY", T + "SALES_OWNER", T + "SALES_PIPELINE_OWNER"]
    assert set(g["kinds"].values()) == {"type-group"} and "SALES.PIPELINE · TASK" in g["kinds"]
    assert g["types"]["SALES.PIPELINE · TASK"] == "TASK"  # a type box links to ?otype=TASK
    t = a.graph_input("SVC_DEPLOY", "SALES.PIPELINE", max_objects=3, otype="TASK")  # one type: its objects, one by one
    assert t["level"] == "object" and t["lanes"][-1][1] and all(a.kinds[o] == "TASK" for o in t["lanes"][-1][1])
    g = a.graph_input("SVC_DEPLOY", "SALES.PIPELINE")
    assert g["level"] == "object" and len(g["lanes"][-1][1]) == 11
    assert a.graph_input("SVC_DEPLOY", "NO.SUCH") is None
    h = a.graph_input("HR_01", "HR.PAYROLL")  # the fake data's own type boxes, at the default MAX_OBJECTS
    assert h["types"] == {"HR.PAYROLL · TABLE": "TABLE", "HR.PAYROLL · VIEW": "VIEW"}
    assert len(a.graph_input("HR_01", "HR.PAYROLL", otype="TABLE")["lanes"][-1][1]) == 13
    e = a.graph_input("ENGINEER_01", max_objects=40)  # object by object: the edge details below
    task = e["info"][(T + "SALES_PIPELINE_EXECUTE", "SALES.PIPELINE.TSK_LOAD_CUSTOMER", "manage")]
    assert [r[0] for r in task["rules"]] == ["18", "20"] and task["has"] == ["OPERATE"] and task["lacks"] == ["MONITOR"]
    assert e["info"][(F + "ENGINEER", T + "SALES_MART_OWNER", "inherit")]["rules"][0][:2] == ("4", "High")
    assert a.in_scope(dict(database="SALES", schema=""), "SALES") and not a.in_scope(dict(database="", schema=""), "X")
    assert a.scopes(a.grants("SVC_DEPLOY", True)) >= {"SALES", "SALES.PIPELINE"}


def test_has_lacks():
    x = a.has_lacks(T + "SALES_PIPELINE_WRITE", "SALES.PIPELINE.TBL_CUSTOMER_CHANGES")
    assert x["has"] == ["SELECT", "INSERT", "UPDATE"] and x["lacks"] == ["DELETE", "TRUNCATE", "REFERENCES"]
    assert x["text"] == "SELECT, INSERT, UPDATE but not DELETE, TRUNCATE, REFERENCES"
    o = a.has_lacks(F + "DEPLOY", "SALES.CORE.TBL_CUSTOMER")
    assert o["has"] == ["OWNERSHIP"] and o["lacks"] == [] and "INSERT" in o["implied"]
    assert a.has_lacks("ANALYST_01", "SALES.CORE.TBL_CUSTOMER", True)["has"] == ["SELECT"]
    assert a.has_lacks(T + "SALES_CORE_READ", "SALES.CORE.TBL_CUSTOMER")["text"] == \
        "SELECT but not INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES"
    assert a.valid_privs("TASK") == ["OWNERSHIP", "MONITOR", "OPERATE"]


def test_data_view():
    rev, order, raw, cust = ("FINANCE.REPORT.TBL_REVENUE", "SALES.CLEAN.TBL_ORDER", "SALES.RAW.TBL_ORDER_RAW",
                             "SALES.CORE.TBL_CUSTOMER")
    v = a.data_view("MARKETING_01", rev)
    assert v["can_read"] and v["rows"]["state"] == "none" and v["summary"] == "can read: no rows"
    assert v["rows"]["reason"].startswith(f"RAP_REGION allows only {F}FINANCE (in session) or {F}DEPLOY (primary role); "
                                          "MARKETING_01 holds neither -> sees no rows")
    assert "IS_ROLE_IN_SESSION" in v["rows"]["body"] and a.masked("MARKETING_01", rev) == "masked"
    assert a.data_view("FIN_01", rev)["rows"]["state"] == "all"  # F_FINANCE is inherited: in session
    assert a.data_view(F + "DEPLOY", rev)["rows"]["state"] == "all"  # primary role
    assert a.data_view(F + "DEPLOY", order)["rows"]["state"] == "all"
    assert a.data_view(F + "FINANCE_EDITOR", rev)["rows"]["state"] == "none"  # holds F_FINANCE? no: F_FINANCE holds it
    f = a.data_view("MARKETING_01", order)["rows"]
    assert f["state"] == "filtered" and f["condition"] == "REGION = 'EU'" and "only rows where REGION = 'EU'" in f["reason"]
    assert a.data_view(F + "MARKETING", order)["rows"]["state"] == "filtered"
    assert a.data_view("REPORT_01", order)["rows"]["state"] == "none"
    u = a.data_view("REPORT_01", raw)
    assert u["rows"]["state"] == "unknown" and "depends on policy logic" in u["rows"]["reason"] and a.masked("REPORT_01", raw) == "?"
    c = {x["column"]: x for x in a.data_view("ENGINEER_01", cust)["columns"]}
    assert c["EMAIL"]["state"] == "clear" and c["PHONE"]["state"] == "clear" and c["PHONE"]["reason"] == "no masking policy"
    assert c["EMAIL"]["tags"] and c["PHONE"]["sensitive"]
    m = {x["column"]: x for x in a.data_view(F + "ANALYST", cust)["columns"]}
    assert m["EMAIL"]["state"] == "masked" and m["EMAIL"]["reason"].startswith(f"MP_EMAIL shows the value only to {F}ENGINEER")
    assert a.data_view("FIN_01", cust)["summary"] == "cannot read it (no SELECT or OWNERSHIP)"
    assert {v["object"] for v in a.data_views("MARKETING_01")} >= {rev, order, cust}
    t = {p["name"].split(".")[-1]: a.policy_text(p) for p in map(a.pol, a.policies)}
    assert t["RAP_REGION"] == f"RAP_REGION: {F}FINANCE (in session): all rows; {F}DEPLOY (primary role): all rows; " \
                              "everyone else: no rows"
    assert "only rows where REGION = 'EU'" in t["RAP_ORDER_REGION"] and "unknown" in t["RAP_ORDER_MAP"]
    assert t["MP_EMAIL"] == f"MP_EMAIL: clear for {F}ENGINEER (in session); everyone else: masked"
    p = dict(name="X.Y.P", kind="ROW_ACCESS_POLICY", args='["REGION"]', clear=None, body=None)
    for body, want in [("CURRENT_ROLE() IN ('A', 'B')", ["A", "B"]), ("NOT IS_ROLE_IN_SESSION('A')", None),
                       ("IS_ROLE_IN_SESSION('A') AND CURRENT_USER() = 'U'", None), ("1 = 1", None),
                       ("(IS_ROLE_IN_SESSION('A') OR CURRENT_ROLE() = 'B') AND REGION = 'EU'", None)]:
        q = p | dict(body=body, clear=a.clear_for(body))
        got = a.row_terms(q)
        assert (got and [r for g in got[0]["roles"] for r, _ in g]) == want if want else got is None, body
    k = a.governance_kpis()
    assert (k["row_tables"], k["masked_columns"]) == (3, 3) and k["text"]["Masking"] == "3 columns"  # SOURCE_IP through the NETWORK_DATA tag
    a.build(tiny([], [("R", "U")], [("R", "SELECT", "TABLE", "D.S.T"), ("R", "USAGE", "DATABASE", "D"),
                                    ("R", "USAGE", "SCHEMA", "D.S")]))
    assert set(a.governance_kpis()["text"].values()) == {"not used"} and a.data_view("U", "D.S.T")["summary"] == \
        "can read: all rows"
    a.build(tiny([], [("R", "U")], [("R", "SELECT", "TABLE", "D.S.T"), ("R", "USAGE", "DATABASE", "D")]))
    v = a.data_view("U", "D.S.T")  # SELECT without schema USAGE: blocked, as Can they? says
    assert not v["can_read"] and v["summary"] == "holds SELECT, but no USAGE on schema D.S: blocked"
    a.build(tiny([], [("R", "U")], [("R", "SELECT", "TABLE", "D.S.T"), ("R", "IMPORTED PRIVILEGES", "DATABASE", "D")]))
    assert a.data_view("U", "D.S.T")["can_read"] and a.can("U", "SELECT", "D.S.T")["blocked"] == []  # shared database


def test_namespaces():
    """Users and roles are separate namespaces: user Z holds R9, R9 holds role Z, role Z reads D.S.Z; role X and
    user X both hold R2."""
    a.build(tiny([("Z", "R9"), ("R2", "X")], [("R9", "Z"), ("R2", "X")],
                 [("Z", "SELECT", "TABLE", "D.S.Z"), ("R2", "SELECT", "TABLE", "D.S.T")]))
    assert ["Z", "R9", "Z"] in a.walk("Z", True)  # down() does not block role Z under user Z
    c = a.can("Z", "SELECT", "D.S.Z")  # listed() neither: Can they? and Where to cut walked an empty list
    assert [p["path"] for p in c["paths"]] == [["Z", "R9", "Z", "D.S.Z"]] and c["count"] == 1
    assert a.cut_points("Z", {"SELECT"}, "D.S.Z")
    g = a.grants("Z", True)
    assert [(r["object"], r["path"], r["depth"]) for r in g] == [("D.S.Z", ["Z", "R9", "Z", "D.S.Z"], 2)]
    assert {r["role"]: r["kind"] for r in a.reach("Z", True)}["Z"] == "group"  # the role, not the user
    ge = {(r["grantee"], r["kind"]): r for r in a.grantees("D.S.Z")}
    assert ge[("Z", "group")]["depth"] == 1 and ge[("Z", "user")]["depth"] == 2
    assert not a.from_user(["Z"]) and a.from_user(["Z" + a.UTAG, "R9", "Z"]) and not a.from_user(["Z", "R9"])
    assert {(r["grantee"], r["kind"]) for r in a.held("R9")} == {("Z", "user")}
    # user X and role X both hold R2: one row each, counted once each
    assert sorted((r["grantee"], r["kind"], r["count"]) for r in a.held("R2")) == [("X", "group", 1), ("X", "user", 1)]
    assert a.role_stats("R2")["users"] == 1 and a.role_stats("R2")["above"] == 1
    assert sorted((r["grantee"], r["kind"], r["depth"]) for r in a.grantees("D.S.T")) ==         [("R2", "group", 1), ("X", "group", 2), ("X", "user", 1)]
    assert a.object_stats("D.S.T")["users"] == 1 and a.object_stats("D.S.T")["roles"] == 2
    assert [m["user"] for m in a.matrix("D.S.T")] == ["X"] and [r["user"] for r in a.review() if r["object"] == "T"] == ["X"]
    a.build(tiny([("R2", "X")], [], [("R2", "SELECT", "TABLE", "D.S.T")]) | dict(USER=[dict(USER_NAME="X")]))
    assert not a.from_user(["X", "R2"])  # a user X exists, but only role X holds R2
    assert [(r["grantee"], r["kind"]) for r in a.grantees("D.S.T")] == [("R2", "group"), ("X", "group")]
    # role X (held by user Y) and user X both hold R2: cutting role X -> R2 takes it from Y, not from user X
    a.build(tiny([("X", "Y0"), ("R2", "X")], [("X", "Y"), ("R2", "X")], [("R2", "SELECT", "TABLE", "D.S.T")]))
    assert a.users_through("X") == {"Y"} and a.users_through("X", True) == {"X"}
    assert a.lose(a.role_edge("X", "R2")) == {"Y"} and a.lose(a.role_edge("X", "R2", True)) == {"X"}
    # rule 13 sees role Z although a user Z exists; rule 19 paths start at the plain user name
    a.build(tiny([], [("R9", "Z"), ("R2", "X")], [("Z", "SELECT", "TABLE", "D.S.T"), ("R9", "SELECT", "TABLE", "D.S.U"),
                                                  ("R2", "EXECUTE TASK", "ACCOUNT", "ACCT"), ("X", "SELECT", "TABLE", "D.S.T")]))
    assert {c[2] for c in a.checks() if c[0] == "13"} >= {"Z", "X"}
    assert ["X", "R2", "ACCT"] in [c[4] for c in a.checks() if c[0] == "19"]
    # graphs: user Z and role Z are two boxes; the role page walks the role, not the user
    a.build(tiny([("Z", "R9"), ("T2", "Z")], [("R9", "Z"), ("A", "Z")],
                 [("A", "SELECT", "TABLE", "D.S.T1"), ("T2", "SELECT", "TABLE", "D.S.T2")]))
    g = a.graph_input("Z", user=True)
    names = [n for _, ns in g["lanes"] for n in ns]
    assert names[0] == "Z" + a.UTAG and "Z" in names[1:] and a.node_kind(names[0]) == "user" and a.node_kind("Z") == "group"
    assert a.node_name(names[0]) == "Z" and ("Z" + a.UTAG, "R9") in g["edges"] and ("R9", "Z") in g["edges"]
    r = a.graph_input("Z", user=False)
    assert r["lanes"][-1][1] == ["D.S.T2"] and r["lanes"][0][1] == ["Z"]
    lanes, edges, _ = a.down_graph("Z", a.grants("Z", True), user=True)
    assert lanes[0][1] == ["Z" + a.UTAG] and "Z" in {n for _, ns in lanes[1:] for n in ns}


# ---------- graph inputs: every page graph of the fake data (drawn by the React graph, web/src/components) ----------

def page_graphs():
    """(where, (lanes, edges, notes), selected lane) for every graph the pages draw on the fake data."""
    rank = lambda k: 0 if a.is_data(k) else 1 if k == "WAREHOUSE" else 3 if k in ("DATABASE", "SCHEMA") else 2
    for u in a.users:
        for only in (False, True):
            rows = [r for r in a.grants(u, True, only) if not (r["privilege"] == "USAGE" and r["type"] in ("DATABASE", "SCHEMA"))]
            rows.sort(key=lambda r: (rank(r["type"]), r["object"], r["privilege"]))
            g = a.down_graph(u, rows, a.walk(u, True, only))
            if g:
                yield f"user {u} default_only={only}", g, None
    for r in a.roles:
        lanes, edges, notes, far = a.role_graph(r, a.held(r))
        yield f"role {r}", (lanes, edges, notes), far
    for o in a.objects:
        t = a.kinds[o]
        g = a.grantees(o, t)
        users = sorted({x["grantee"] for x in g if x["kind"] == "user" and a.from_user(x["path"])})
        shown = [x for x in g if x["kind"] != "user" or x["grantee"] in users]
        g = a.object_graph(o, t, shown, users)
        if g:
            yield f"object {o}", g, None


def test_graph_inputs():
    n, holders = 0, 0
    for where, (lanes, edges, notes), sel in page_graphs():
        lane = {x: i for i, (_, ns) in enumerate(lanes) for x in ns}
        assert len(lane) == sum(len(ns) for _, ns in lanes), (where, "one box per node")
        assert all(e[0] in lane and e[1] in lane for e in edges), (where, "edges join drawn nodes")
        n += 1
        if where.startswith("object "):  # lanes follow the chain: every line runs left to right
            assert all(lane[e[0]] < lane[e[1]] for e in edges), where
            holders += any("also grant holder" in b for b, _ in notes.values())
    assert n > 50 and holders
    # ENGINEER_01: T_SALES_CORE_READ once, at depth 2, also reached at depth 3 through the WRITE role (also-deeper edge)
    rows = a.grants("ENGINEER_01", True)
    lanes, edges, notes = a.down_graph("ENGINEER_01", rows, a.walk("ENGINEER_01", True))
    assert notes[T + "SALES_CORE_READ"][0] == "D2 · also D3"
    assert (T + "SALES_CORE_WRITE", T + "SALES_CORE_READ") in [tuple(e[:2]) for e in edges]
    assert "D3: ENGINEER_01 > " + F + "ENGINEER > " + T + "SALES_CORE_WRITE" in notes[T + "SALES_CORE_READ"][1]


def test_summary():
    """Big graphs are drawn as a summary (granted roles -> one fold box each -> grant holders -> groups) that fits the
    card; the fake data's graphs never are."""
    assert not [n for n in a.users + a.roles if (g := a.graph_input(n)) and a.too_big(g)]
    a.build(big())
    for scope in (None, "DB0", "DB0.S1"):
        g = a.graph_input("BIG_01", scope, user=True)
        assert a.too_big(g), scope
        s = a.summary(g)
        assert [lb for lb, _ in s["lanes"][1:-1]] == ["Granted roles", "Roles between", "Grant holders"], scope
        folds = [n for n, k in s["kinds"].items() if k == "fold"]
        assert folds and s["folded"] > 0 and all(s["notes"][f][0].startswith("down to D") for f in folds)
        assert s["lanes"][-1] == g["lanes"][-1]  # the same groups as the full graph


def test_cache():
    import shutil
    import tempfile
    from pathlib import Path
    old = cache.DIR, cache.HOURS, a.INSIDE, {k: os.environ.get(k) for k in ("SNOWFLAKE_USER", "SNOWFLAKE_ROLE")}
    cache.DIR = Path(tempfile.mkdtemp())
    try:
        cache_steps()
    finally:
        shutil.rmtree(cache.DIR, ignore_errors=True)
        cache.DIR, cache.HOURS, a.INSIDE = old[:3]
        for k, v in old[3].items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def cache_steps():
    # the key holds what changes a read: snapshot location, user and role, so dev and prod never share a copy
    os.environ["SNOWFLAKE_USER"], os.environ["SNOWFLAKE_ROLE"] = "U1", "R1"
    keys = {cache.name("objects", where=w) for w in ("DEV.ACCESS", "PROD.ACCESS")}
    os.environ["SNOWFLAKE_ROLE"] = "R2"
    keys |= {cache.name("objects", where="DEV.ACCESS"), cache.name("mine", "U1", "DEV.ACCESS")}
    assert len(keys) == 4 and len({cache.file(k) for k in keys}) == 4, keys
    a.INSIDE = True  # inside Snowflake: no disk
    assert not cache.local()
    a.INSIDE = False
    reads = []
    def read():
        reads.append(1)
        return a.fake()
    d, at = cache.get("k", read)
    assert len(reads) == 1 and cache.file("k").is_file()
    cache.MEM.clear()  # a new process: the local file answers
    d2, at2 = cache.get("k", read)
    assert len(reads) == 1 and d2["USER"] == d["USER"] and abs(at2 - at) < 5
    o = cache.old("k2", "k")  # a Direct load starts from the lineage too, and knows when that read finished
    assert o["LINEAGE"] == d["LINEAGE"] and o["AT"] == d["run"]["FINISHED_AT"], o.keys()
    cache.drop("k")  # "read again": memory and file gone
    cache.get("k", read)
    assert len(reads) == 2
    assert cache.prev("k") is None  # the same run read again: not a previous snapshot
    newer = lambda: a.fake_previous() | dict(run=dict(a.fake()["run"], RUN_ID="newer"))  # noqa: E731
    cache.drop("k")
    cache.get("k", newer)
    assert cache.prev("k")[0]["run"]["RUN_ID"] == "fake" and cache.get("k", read)[0]["run"]["RUN_ID"] == "newer"
    cache.MEM.clear()
    cache.get("k", read)  # expired file: the next read keeps it as the previous one too
    assert cache.prev("k")[0]["run"]["RUN_ID"] == "fake"
    cache.drop("k")  # no OK run read (TBL_ACCESS_RUN refused once): memory only, the previous snapshot stays
    no_run = {t: [] for t in a.TABLES} | {"run": dict(RUN_ID=None, FINISHED_AT=None, SOURCES={}, NOTES={"no_run": "x"})}
    cache.get("k", lambda: no_run)
    assert not cache.file("k").exists() and cache.prev("k")[0]["run"]["RUN_ID"] == "fake"
    cache.drop("k")
    cache.get("k", newer)
    assert cache.prev("k")[0]["run"]["RUN_ID"] == "fake"
    cache.HOURS = 0  # memory only: nothing written
    cache.drop("k")
    cache.get("k", read)
    assert not cache.file("k").exists()
    for env, err in (({"SOURCE": "objects"}, "ACCESS_SNAPSHOT"), ({"SOURCE": "x"}, "SOURCE must be")):
        try:
            cache.config(env)
        except ValueError as x:
            assert err in str(x)
        else:
            raise AssertionError(env)
    assert cache.config({"SOURCE": "objects", "SNOWFLAKE_DATABASE": "D", "SNOWFLAKE_SCHEMA": "S"}) == ("snowflake", "objects", "D.S")
    assert cache.config({"ACCESS_SNAPSHOT": "D.S"}) == ("snowflake", "objects", "D.S")  # backward compatible
    assert cache.config({}) == ("snowflake", "direct", "") and cache.config({"FAKE": "1"})[0] == "fake"


def test_ladder():  # access ladder: highest level per object, counts at or above a step, DW_DEV_01 groups by schema
    assert a.level_of("SELECT", "TABLE") == "read" and a.level_of("TRUNCATE", "TABLE") == "change"
    assert a.level_of("OWNERSHIP", "VIEW") == "own" and a.level_of("USAGE", "SCHEMA") == "names"
    assert a.category("USAGE", "WAREHOUSE") == "runnable" and a.category("OPERATE", "TASK") == "runnable"
    assert a.category("CREATE TABLE", "SCHEMA") == "account" and a.category("OWNERSHIP", "SCHEMA") == "data"
    assert a.category("USAGE", "DATABASE_ROLE") == "hold" and a.category("EXECUTE TASK", "ACCOUNT") == "account"
    o = a.access_objects(a.grants("ENGINEER_01", True), True)
    n = a.ladder_counts(o)
    assert (n["read"], n["change"], n["own"], n["runnable"], n["account"], n["usage"]) == (5, 5, 2, 6, 4, 9) and n["future"] == 1, n  # learning role via PUBLIC: its warehouse runnable, CREATE SCHEMA account, its database usage; the future grant is not an object; runnable: the Streamlit app through the MART owner role
    mart = next(x for x in o if x["object"] == "SALES.MART")
    assert mart["level"] == "own" and mart["privileges"][0] == "OWNERSHIP"  # its USAGE folds into the owned row
    cust = next(x for x in o if x["object"] == "SALES.CORE.TBL_CUSTOMER")
    assert cust["first"] == F + "ENGINEER" and cust["ways"] > 1 and cust["privileges"][-1] == "SELECT"
    dw = [x for x in a.access_objects(a.grants("DW_DEV_01", True), True) if x["category"] == "data" and x["level"] == "change"]
    assert len(dw) == 15 and len({(x["database"], x["schema"]) for x in dw}) == 5


def test_blocked():  # Can they? / Who has access: the privilege without USAGE on the schema or database is blocked
    o = "DW.SANDBOX.TBL_SANDBOX_01"  # fake: the SANDBOX read role has no USAGE on its schema
    c = a.can("DW_BI_01", "SELECT", o)
    assert c["paths"] and c["blocked"] == [("SCHEMA", "DW.SANDBOX")] and a.gap_text(c["blocked"]) == "no USAGE on schema DW.SANDBOX"
    assert c["unblock"] == ("Add in the infrastructure-as-code repo: USAGE on schema DW.SANDBOX granted to database role DW.SC_R_SANDBOX",
                            "GRANT USAGE ON SCHEMA DW.SANDBOX TO DATABASE ROLE DW.SC_R_SANDBOX;")
    assert a.can("DW_DEV_01", "SELECT", o)["blocked"] == []  # the write role it also reaches has the schema
    assert a.can("GRP_DW_READERS", "SELECT", o, is_user=False)["blocked"] == [("SCHEMA", "DW.SANDBOX")]
    assert a.can("HR_01", "SELECT", "HR.PAYROLL.TBL_PAY_00")["blocked"] == []
    assert a.can("ADMIN_01", "USAGE", "SHARED.STAGE")["blocked"] == []  # an admin holder is never reported as blocked
    assert a.can(T + "SHARED_STAGE_READ", "USAGE", "SHARED.STAGE", is_user=False)["blocked"] == [("DATABASE", "SHARED")]
    assert a.can("ANALYST_01", "USAGE", "WH_SALES_XS")["blocked"] == []  # an account object has no container
    assert a.containers("DW.SANDBOX") == [("DATABASE", "DW")] and a.containers("DW") == [] == a.containers("WH_SALES_XS")
    assert "WH_SALES_XS" in a.can("DW_BI_01", "SELECT", o)["warehouses"]  # through PUBLIC
    w = a.who_has(o)
    by = {x["name"]: x for x in w["people"] + w["roles"]}
    assert by["DW_BI_01"]["blocked"] == by["GRP_DW_READERS"]["blocked"] == "no schema USAGE" and by["DW_BI_01"]["level"] == "read"
    assert by["DW_DEV_01"]["blocked"] is None and "OPS_01" not in by  # DW's database roles are not below SYSADMIN
    g = a.same_paths(w["people"])
    assert any(x["blocked"] for x in g) and all(x["blocked"] is None for x in g if "DW_DEV_01" in x["names"])
    assert all(x["blocked"] is None for x in a.who_has("SALES.CORE.TBL_CUSTOMER")["people"])
    # a database role holds USAGE on its own database; a future grant does not count
    a.build(dict(run={}, GRANT=[dict(GRANTEE_ROLE="D.DR", PRIVILEGE="SELECT", GRANTED_ON="TABLE", OBJECT_NAME="D.S.T", IS_FUTURE=False),
                                dict(GRANTEE_ROLE="D.DR", PRIVILEGE="USAGE", GRANTED_ON="SCHEMA", OBJECT_NAME="D.<SCHEMA>", IS_FUTURE=True),
                                dict(GRANTEE_ROLE="R", PRIVILEGE="USAGE", GRANTED_ON="DATABASE_ROLE", OBJECT_NAME="D.DR", IS_FUTURE=False)],
                 USER_ROLE=[dict(USER_NAME="U", ROLE_NAME="R")], USER=[dict(USER_NAME="U")], USAGE=[], TAG=[], POLICY=[]))
    assert a.can("U", "SELECT", "D.S.T")["blocked"] == [("SCHEMA", "D.S")]


def test_who_has():  # screen 2: one entry per user / role at its highest step, admins inherit, same routes grouped
    w = a.who_has("SALES.CORE.TBL_CUSTOMER")
    by = {x["name"]: x for x in w["people"]}
    assert by["ENGINEER_01"]["level"] == "change" and by["ENGINEER_01"]["first"] == F + "ENGINEER" and by["ENGINEER_01"]["ways"] > 1
    assert by["SVC_DEPLOY"]["level"] == "own" and by["ANALYST_01"]["privileges"] == ["SELECT"]
    assert by["OPS_01"]["level"] == "admin" and by["OPS_01"]["path"][:2] == ["OPS_01", "SYSADMIN"] and by["OPS_01"]["first"] == "SYSADMIN"
    assert by["OPS_01"]["path"][-1] == "SALES.CORE.TBL_CUSTOMER" and by["OPS_01"]["holder"] in a.admin_below("SYSADMIN")
    assert [x["level"] for x in w["people"]] == sorted((x["level"] for x in w["people"]), key=lambda l: -a.OBJ_LEVELS.index(l))
    assert {x["name"] for x in w["roles"]} >= {F + "ENGINEER", T + "SALES_CORE_READ"} and all(x["users"] >= 0 for x in w["roles"])
    assert a.obj_level("USAGE", "WAREHOUSE") == "use" and a.obj_level("OPERATE", "WAREHOUSE") == "change"
    g = a.same_paths(a.who_has("WH_SALES_XS")["people"])
    assert g[0]["route"][0] == "PUBLIC" and len(g[0]["names"]) > 10 and g[0]["level"] == "use", g[0]
    assert sum(len(x["names"]) for x in g) == len(a.who_has("WH_SALES_XS")["people"])
    adm = a.admin_access()
    assert {x["name"] for x in adm["people"]} == set(a.admin_users()) and all(x["level"] == "admin" for x in adm["people"])
    assert all(x["name"] not in a.ADMIN for x in adm["roles"])
    cols, seen = a.column_view("SALES.CORE.TBL_CUSTOMER", list(by))
    em = next(c for c in cols if c["column"] == "EMAIL")
    assert em["policies"] and em["masked"] and "ENGINEER_01" in em["clear"]
    assert next(c for c in seen["ANALYST_01"] if c["column"] == "EMAIL")["state"] == "masked"


def test_admin_real_links():  # admin roles reach what their real role links reach, not every object
    sys_ = a.admin_below("SYSADMIN")
    assert F + "ENGINEER" in sys_ and "GRP_DW_READERS" not in sys_ and "DW.SC_R_SANDBOX" not in sys_
    assert set(a.admin_below("ACCOUNTADMIN")) >= set(sys_) | set(a.admin_below("SECURITYADMIN"))
    assert not a.admin_objects("SECURITYADMIN") and not a.admin_objects("USERADMIN") and not a.admin_objects("ORGADMIN")
    o = "DW.SANDBOX.TBL_SANDBOX_01"  # granted to DW's database roles, held by group roles only: below no admin role
    assert a.admin_via(o) == {} and a.admin_readers(o) == {} and a.object_stats(o)["admin_users"] == 0
    assert not {"ADMIN_01", "OPS_01"} & {x["name"] for x in a.who_has(o)["people"]}
    assert not {"ADMIN_01", "OPS_01"} & {x["user"] for x in a.matrix(o)}
    c = "SALES.CORE.TBL_CUSTOMER"
    assert set(a.admin_readers(c)) == {"ADMIN_01", "OPS_01"} and a.admin_readers(c)["ADMIN_01"] == ["SYSADMIN"]
    d = a.fake()
    d["USER_ROLE"].append(dict(USER_NAME="SEC_ONLY", ROLE_NAME="SECURITYADMIN", GRANTED_BY="SECURITYADMIN"))
    a.build(d)
    assert a.admin_users()["SEC_ONLY"] == ["SECURITYADMIN"]  # still an admin holder, shown red
    assert "SEC_ONLY" not in a.admin_readers(c) and "SEC_ONLY" not in {x["name"] for x in a.who_has(c)["people"]}
    assert all("SEC_ONLY" not in r["admin"] + r["users"] for r in a.sensitive_rank())
    assert "SEC_ONLY" not in a.flow_sets()["group_of"] and "SEC_ONLY" not in {x["user"] for x in a.matrix(c)}
    assert not a.review_grid()["rows"] or "SEC_ONLY" not in {r["user"] for r in a.review_grid()["rows"]}
    assert any("SECURITYADMIN" in r["object"] for r in a.review() if r["user"] == "SEC_ONLY")  # its learning database row (via PUBLIC) comes first
    assert {x["name"] for x in a.admin_access()["people"]} >= {"SEC_ONLY", "OPS_01"}
    a.build(a.fake())


def test_nearest():  # screens 3, 12, 15: lanes and cuts, nearest ways in, suggested role, approver
    o = "HR.PEOPLE.TBL_EMPLOYEE"
    r = a.can("ENGINEER_01", "SELECT", o)
    ls, cut = a.lanes([q | dict(privilege="SELECT") for q in r["paths"]])
    assert len(ls) == 1 and cut == [F + "ENGINEER", "HR.SC_W_PEOPLE", "HR.SC_R_PEOPLE"], (ls, cut)
    cs = a.cut_points("ENGINEER_01", ["SELECT", "INSERT", "UPDATE"], o)
    assert [c["people"] for c in cs] == [["ENGINEER_01"]] * 2 and cs[0]["lost"] < cs[1]["lost"], cs
    assert "HR.SC_W_PEOPLE FROM ROLE" in cs[0]["sql"] and "FROM USER ENGINEER_01" in cs[1]["sql"]
    pub = a.cut_points("ANALYST_01", ["USAGE"], "WH_SALES_XS")
    assert all("PUBLIC" not in (e["grantee"], e["to"]) for c in pub for e in c["edges"])
    n = a.nearest("FIN_09", "SELECT", o)
    assert n[0]["role"] == F + "ENGINEER" and n[0]["to_user"] and n[0]["cost"] == 1 and n[0]["people"] == 0, n[0]
    assert [x["cost"] for x in n] == sorted(x["cost"] for x in n)
    g = next(x for x in n if x["to"] == "GRP_EMEA_ALL" and x["role"] == "HR.SC_R_PEOPLE")
    assert g["missing"] == 1 and g["people"] > 10 and g["broad"] and g["path"][-1] == o
    assert any(x["path"][1] == "<NEW_ROLE>" and x["cost"] == 2 for x in n)  # a database role can't go to a user
    assert all(x["role"] not in a.ADMIN and not a.reaches_admin(x["role"]) and x["role"] != "PUBLIC" for x in n)
    s = a.suggest(["SELECT"], "SALES.CORE.TBL_CUSTOMER", "FIN_09")
    assert s[0]["role"] == F + "ANALYST" and [x["extra"] + len(x["here"]) for x in s] == sorted(x["extra"] + len(x["here"]) for x in s), s
    assert s[0]["holders"] >= 1 and "PHONE" in s[0]["unmasked"] and all(a.role_kind(x["role"]) == "functional" for x in s)
    assert not any(x["role"] == F + "ENGINEER" for x in a.suggest(["SELECT"], o, "ENGINEER_01"))  # already held
    assert a.suggest(["INSERT", "UPDATE"], o, "FIN_09")[0]["role"] == F + "ENGINEER"
    s = a.suggest(["SELECT"], "FINANCE.REPORT.TBL_REVENUE", "SUPPORT_01")
    assert s[0]["here"] == ["DELETE", "INSERT", "TRUNCATE", "UPDATE"], s[0]  # a role for reading that writes says so
    assert a.approver(o) == "HR data owner" and a.approver("SALES.CORE.TBL_CUSTOMER") is None
    assert a.need_privs("TABLE", "change") == ["INSERT", "UPDATE"] and a.need_privs("WAREHOUSE", "read") == ["USAGE"]
    assert a.basic_priv("VIEW") == "SELECT" and a.need_privs("TABLE", "own") == ["OWNERSHIP"]
    assert a.brings(F + "ENGINEER", o)["extra"] > 10
    # a role as the subject: its own grants and the roles it inherits; routes start at the role (depth 1 itself)
    y = a.can(F + "ENGINEER", "SELECT", o, is_user=False)
    assert y["paths"][0]["path"] == [F + "ENGINEER", "HR.SC_W_PEOPLE", "HR.SC_R_PEOPLE", o] and y["paths"][0]["depth"] == 3
    assert y["use_role"] == F + "ENGINEER" and y["status"] is None and "secondary" not in y["paths"][0]["how"]
    rc = a.cut_points(F + "ENGINEER", ["SELECT"], o, False)
    assert rc and all(c["people"] == ["ENGINEER_01"] for c in rc) and not any(e["user"] for c in rc for e in c["edges"])
    assert any(f"FROM ROLE {F}ENGINEER" in c["sql"] for c in rc)
    assert a.removal(F + "ENGINEER", "SELECT", o, False)[0]["users"] == ["ENGINEER_01"]
    no = a.can(F + "ANALYST", "SELECT", o, is_user=False)
    assert not no["paths"] and not no["owner"] and no["use_role"] is None
    rn = a.nearest(F + "ANALYST", "SELECT", o, is_user=False)
    assert rn and all(x["to"] == F + "ANALYST" and not x["to_user"] and x["cost"] == 1 and x["path"][0] == F + "ANALYST"
                      and 0 < x["people"] < len(a.ups(F + "ANALYST")[1]) for x in rn), rn  # ENGINEER_01 has it already
    assert all(F + "ANALYST" not in a.best_paths(x["role"]) for x in rn)  # never a role that holds it (a loop)
    assert a.nearest(F + "ENGINEER", "SELECT", o, is_user=False) == []  # holds it already: nothing missing
    m, rev = F + "MARKETING", "FINANCE.REPORT.TBL_REVENUE"  # Partly: the grant is there, the row policy returns none
    pm = a.can(m, "SELECT", rev, is_user=False)
    assert pm["paths"] and pm["paths"][0]["path"][0] == m and a.data_view(m, rev, False)["rows"]["state"] == "none"
    rs = a.suggest(["SELECT"], o, F + "ANALYST", is_user=False)
    assert rs and all(x["role"] != F + "ANALYST" and F + "ANALYST" not in a.best_paths(x["role"]) for x in rs)
    assert a.suggest(["SELECT"], o, "HR.SC_R_PEOPLE", is_user=False) == []  # an account role can't go to a database role
    # a database role as the subject: no USE ROLE (it can't be activated), ways in only from its own database
    dr = "DW.SC_C_CORE"
    g = a.grants(dr, False)[0]
    yd = a.can(dr, g["privilege"], g["object"], is_user=False)
    assert (yd["paths"] or yd["owner"]) and yd["use_role"] is None
    near = [(s, n) for s in sorted(a.db_roles) for x in a.objects if a.is_data(a.kinds[x])
            for n in a.nearest(s, "SELECT", x, is_user=False)]
    assert near and all(a.role_kind(x["role"]) == "database" and a.role_db(x["role"]) == a.role_db(s) for s, x in near)
    assert a.role_db(dr) == "DW" and a.role_db(F + "ENGINEER") is None


def plan_on(d, changes):
    """d with Compare's changes made, for a rebuild: revokes drop rows, grants add them."""
    for c in changes:
        r, to = c.get("role"), c["to"]
        if c["toUser"]:
            row = dict(USER_NAME=to, ROLE_NAME=r, GRANTED_BY="SECURITYADMIN")
            d["USER_ROLE"] = [x for x in d["USER_ROLE"] if (x["USER_NAME"], x["ROLE_NAME"]) != (to, r)]
        else:
            on = ("DATABASE_ROLE" if c["roleDb"] else "ROLE") if r else c["objectType"]
            row = dict(GRANTEE_ROLE=to, PRIVILEGE="USAGE" if r else c["privilege"], GRANTED_ON=on, OBJECT_NAME=r or c["object"],
                       IS_FUTURE=False, GRANTED_BY="SECURITYADMIN", GRANT_OPTION=None)
            d["GRANT"] = [g for g in d["GRANT"] if (g["GRANTEE_ROLE"], g["PRIVILEGE"], g["OBJECT_NAME"]) != (to, row["PRIVILEGE"], row["OBJECT_NAME"])]
        if c["op"] == "grant":
            d["USER_ROLE" if c["toUser"] else "GRANT"].append(row)
    return d


def test_compare_equal():
    """Make B equal to A (equal_match + trim) leaves no difference on data and runnable objects, also when a trimmed
    first hop carried what both have and when a B extra is reached through two first-hop roles."""
    def equal(x, xu, y, yu, d=None):
        a.build(d or a.fake())
        c = a.compare(x, xu, y, yu, "all")
        key = lambda m: (m["op"], m.get("role"), m.get("privilege"), m.get("object"))
        assert c["trim"] and set(map(key, c["match"])) <= set(map(key, c["equal_match"])), (x, y)
        a.build(plan_on(d or a.fake(), c["trim"] + c["equal_match"]))
        n = a.compare(x, xu, y, yu, "all")["counts"]
        assert n["only_a"] == n["only_b"] == n["different"] == 0, (x, y, n)
        return c
    for x, xu, y, yu in (("ANALYST_01", True, "ENGINEER_01", True), ("DW_BI_01", True, "DW_DEV_01", True),
                         ("DW.SC_R_CORE", False, "DW.SC_M_CORE", False), ("DW.SC_R_CORE", False, "GRP_DW_ENGINEERS", False),
                         ("ANALYST_02", True, a.TECH + "SALES_PIPELINE_EXECUTE", False)):  # A's warehouse via PUBLIC
        equal(x, xu, y, yu)
    # the trim cuts B's admin role (F_SECURITY): what it covered of A's comes back
    a.build(a.fake())
    assert {m.get("role") for m in a.compare(a.FUNC + "EMEA", False, "ADMIN_01", True, "all")["equal_match"]} == {a.FUNC + "EMEA"}
    # B's extra technical role held straight and through a bridge role that holds nothing else: both hops go
    e = next(r for r in a.roles if a.kind_of(r) == "technical" and r not in a.below(a.FUNC + "ANALYST") and a.granted.get(r))
    d, b, t = a.fake(), a.FUNC + "TWO", a.TECH + "BRIDGE"
    link = lambda g, r: dict(GRANTEE_ROLE=g, PRIVILEGE="USAGE", GRANTED_ON="ROLE", OBJECT_NAME=r, IS_FUTURE=False,
                             GRANTED_BY="SECURITYADMIN", GRANT_OPTION=None)
    d["GRANT"] += [link(b, a.FUNC + "ANALYST"), link(b, e), link(b, t), link(t, e)]
    c = equal(a.FUNC + "ANALYST", False, b, False, d)
    assert {e, t} <= {m.get("role") for m in c["trim"]}, c["trim"]


def test_graph_see_compare():  # screens 4, 7, 9: access graph, what they see, compare
    o = "SALES.CORE.TBL_CUSTOMER"
    g = a.access_graph("object", o)
    cls = {(e[0], e[1]): e[2] for e in g["edges"]}
    assert cls[(T + "SALES_CORE_READ", o)] == "read" and cls[(T + "SALES_CORE_WRITE", o)] == "write"
    assert cls[(F + "ENGINEER", T + "SALES_CORE_WRITE")] == "write" and cls[("SYSADMIN", o)] == "admin"
    assert [lab for lab, _ in g["lanes"]][0] == "People" and g["lanes"][-1] == ("Table", [o])
    st = next(s for s, us in g["stacks"].items() if "ANALYST_01" in us)
    assert set(g["stacks"][st]) == {"ANALYST_01", "ANALYST_02"} and (st, "GRP_ANALYSTS") in cls
    st = next(s for s, us in g["stacks"].items() if "OPS_01" in us)  # OPS_01 and ADMIN_01 both come through SYSADMIN
    assert g["risky"][(st, "SYSADMIN")] == "admin" and g["people"][o] and g["leads"]["GRP_ANALYSTS"] == {o}
    assert ("SECURITYADMIN", o) not in cls  # SECURITYADMIN reads no data: nothing is granted below it
    lane = {n: i for i, (_, ns) in enumerate(g["lanes"]) for n in ns}
    assert lane["GRP_ANALYSTS"] == 1 and lane[F + "ANALYST"] == 1  # shortest step: ENGINEER_01 holds it directly
    assert not a.access_graph("object", o, same=False)["stacks"]
    assert not any(e[2] == "admin" for e in a.access_graph("object", o, admin=False)["edges"])
    u = a.access_graph("user", "ENGINEER_01")
    assert u["start"] == "ENGINEER_01" and a.BUILTIN_NODE in u["leads"]["PUBLIC"]
    assert u["risky"][(T + "SHARED_LOGGING_READ", "SHARED.LOGGING.TBL_LOGGING")] == "writes"
    assert u["risky_nodes"]["PUBLIC"] == "public" and u["levels"][F + "ENGINEER"] == "own"
    r = a.access_graph("role", F + "ENGINEER")
    lane = {n: i for i, (_, ns) in enumerate(r["lanes"]) for n in ns}
    assert lane["SYSADMIN"] < lane[F + "ENGINEER"] < lane[T + "SALES_CORE_READ"] and r["lanes"][-1][0] == "Reaches"
    assert ("SYSADMIN", F + "ENGINEER") in {(e[0], e[1]) for e in r["edges"]}
    for st, n in [("user", x) for x in a.users] + [("role", x) for x in a.roles] + [("object", x) for x in a.objects]:
        g = a.access_graph(st, n)
        ids = {x for _, ns in g["lanes"] for x in ns}
        assert all(e[0] in ids and e[1] in ids for e in g["edges"]), (st, n)
    try:
        a.access_graph("role", "NOPE")
        assert False
    except ValueError:
        pass
    s = a.seen("ENGINEER_01", True)
    assert s["counts"]["columns"] == 5 and s["counts"]["clear"] == 5 and s["counts"]["unprotected"] == 3, s["counts"]
    c = next(x for x in s["cards"] if x["object"] == o)
    assert {x["column"]: x["fix"] for x in c["columns"]} == {"BIRTH_DATE": True, "EMAIL": False, "PHONE": True}
    assert s["cards"][0]["sensitive"] and not s["cards"][-1]["sensitive"]
    m = a.seen(F + "ANALYST", False)["counts"]
    assert m["masked"] == 2 and m["clear"] == 2
    d = a.compare("ENGINEER_01", True, "ANALYST_01", True)
    assert d["counts"] == dict(only_a=0, only_b=0, different=2, same=1), d["counts"]
    assert [r["diff"] for r in d["rows"]] == ["different", "different", "same"]
    core = lambda cs: [{k: c[k] for k in c if k not in ("sql", "roleDb", "toDb")} for c in cs]
    assert core(d["match"]) == [dict(op="grant", role=F + "ENGINEER", to="ANALYST_01", toUser=True)]
    assert dict(op="revoke", role=F + "ENGINEER", to="ENGINEER_01", toUser=True) in core(d["extras"])
    x = a.compare(F + "DEPLOY", False, F + "MARKETING", False)
    assert x["counts"]["only_a"] == 2 and all(c["op"] == "grant" and not c["toUser"] for c in x["match"])
    assert a.compare("ENGINEER_01", True, "ADMIN_01", True)["counts"]["only_a"] == 0  # an admin reaches everything
    assert a.compare("ENGINEER_01", True, "ANALYST_01", True, "db", "HR")["rows"][0]["diff"] == "only_a"
    assert a.sees_text(F + "ANALYST", o) == "BIRTH_DATE clear · EMAIL masked · PHONE clear"


def test_plan():  # screens 5 and 11: every finding's fix as What if changes simulates and fixes that finding
    rows = a.rule_rows()
    for x in rows:
        ch = a.fix_changes(x["edges"])
        assert len(ch) == len({str(c) for c in ch}) and (bool(ch) == bool(x["edges"])), x["num"]
        if ch:
            r = a.what_if(ch)
            assert any(f["num"] == x["num"] and f["grantee"] == x["grantee"] and f["status"] == "fixed" for f in r["findings"]), x
    assert a.fix_changes([a.role_edge("U1", "R", True), a.role_edge("U1", "R", True), a.role_edge("R2", "R"),
                          a.priv_edge("R", "SELECT", "TABLE", "DB.S.T")]) == [
        dict(op="revoke_role_from_user", role="R", user="U1"), dict(op="revoke_role_from_role", role="R", grantee="R2"),
        dict(op="revoke_priv", role="R", privilege="SELECT", object="DB.S.T")]
    nine = next(x for x in rows if x["num"] == "9")
    assert a.finding_objects(nine) == ["WH_SALES_XS"]
    six = next(x for x in rows if x["num"] == "6")
    assert a.finding_objects(six) == [six["grantee"]] and not a.fix_changes(six["edges"])
    before = len(a.granted)
    a.what_if(a.fix_changes(nine["edges"]))
    assert len(a.granted) == before and any(pv == "USAGE" for pv, _, o in a.granted["PUBLIC"] if o == "WH_SALES_XS")


def test_review_catalog_flow():  # screens 6, 8, 16: review grid, sensitive catalog, sensitive data flow
    cat = {r["object"]: r for r in a.catalog()}
    # a whole object is protected only by a row policy (TBL_REVENUE's RAP_REGION); without one nothing protects it
    assert [r["status"] for r in a.catalog()] == ["not", "whole", "partly", "protected", "protected"]
    c = cat["SALES.CORE.TBL_CUSTOMER"]
    assert c["unmasked"] == 2 and c["groups"] == ["pii"] and [x["column"] for x in c["columns"] if x["masked"]] == ["EMAIL"]
    assert cat["FINANCE.REPORT.TBL_REVENUE"]["groups"] == ["confidential"] and a.protection([], 0) == "whole" and a.protection([], 0, ["P"]) == "protected"
    g = a.review_grid()
    assert {x["id"] for x in g["columns"]} == set(a.sensitive()) and g["total"] == 5
    rows = {r["user"]: r for r in g["rows"]}
    assert rows["ADMIN_01"]["admin"] and all(x["level"] == "admin" for x in rows["ADMIN_01"]["cells"].values())
    assert {q[1] for q in a.admin_paths("ADMIN_01", True)} <= set(rows["ADMIN_01"]["roles"])
    assert g["rows"][0]["admin"] and rows["FIN_14"]["status"] == "disabled" and "GRP_EMEA_ALL" in rows["FIN_14"]["roles"]
    cell = rows["ANALYST_01"]["cells"]["SALES.CORE.TBL_CUSTOMER"]
    assert cell["level"] == "read" and cell["path"][0] == "ANALYST_01" and cell["path"][-1] == "SALES.CORE.TBL_CUSTOMER"
    assert "PUBLIC" not in {r for x in g["rows"] for r in x["roles"]}
    al = a.review_grid("all", cap=10)
    assert len(al["columns"]) == 10 < al["total"] and al["columns"][0]["sensitive"]
    assert all(x["level"] != "names" for r in al["rows"] for x in r["cells"].values())
    assert any(x["level"] == "names" for r in a.review_grid("db", "HR", hide_usage=False)["rows"] for x in r["cells"].values())
    o = a.review_grid(obj="SALES.CORE.TBL_CUSTOMER")
    assert o["columns"][0]["id"] == "OWNERSHIP" and {x["id"] for x in o["columns"]} >= {"SELECT", "INSERT"}
    assert all(list(x["cells"]) for x in o["rows"])
    f = a.sens_flow()
    grp = {x["id"]: a.flow_follow(x["id"])["users"] for x in f["groups"]}
    assert set(grp["risky"]) == {"ANALYST_02", "FIN_12", "FIN_13", "FIN_14"} and grp["admin"] == ["ADMIN_01", "OPS_01"]
    assert grp["service"] == ["SVC_DEPLOY"] and f["roles"][0]["id"] == a.ADMIN_BOX
    assert all(x["count"] == len(grp[x["id"]]) for x in f["groups"])
    ids = {x["id"] for x in f["groups"] + f["roles"] + f["objects"]}
    assert all(l["source"] in ids and l["target"] in ids and l["count"] for l in f["links"])
    risky = {l["target"] for l in f["links"] if l["source"] == "risky"}
    fr, ev = a.flow_follow("risky"), a.flow_follow(None)
    assert fr["headline"].startswith("4 dormant or disabled people still reach ") and fr["count"] == 4
    assert "active" not in fr["lit"] and "risky" in fr["lit"] and ev["lit"] is None
    assert all(fr["tone"][f"risky>{r}"] == "risky" for r in risky) and not any(k.startswith("active>") for k in fr["width"])
    assert ev["headline"] == f"{ev['count']} people reach {len(f['objects'])} sensitive objects through {len(f['roles'])} roles."
    cust = a.flow_follow("SALES.CORE.TBL_CUSTOMER")
    assert cust["headline"].startswith("TBL_CUSTOMER: reached by ") and cust["count"] == next(
        x["count"] for x in f["objects"] if x["id"] == "SALES.CORE.TBL_CUSTOMER")
    assert all(w == next(l["count"] for l in f["links"] if f"{l['source']}>{l['target']}" == k) for k, w in ev["width"].items())
    assert risky == {"GRP_EMEA_ALL", "GRP_ANALYSTS", a.TECH + "SALES_MART_READ"}  # ANALYST_02 holds it straight (rule 1)
    cu = next(x for x in f["objects"] if x["id"] == "SALES.CORE.TBL_CUSTOMER")
    assert cu["unmasked"] == ["BIRTH_DATE", "PHONE"] and cu["masked"] == ["EMAIL"]
    small = a.sens_flow(max_roles=3)
    assert len(small["roles"]) == 4 and small["roles"][-1]["kind"] == "fold" and small["roles"][-1]["id"].startswith("Other roles")
    assert len(small["every"]) > 4 and a.flow_follow(None, max_roles=3)["headline"].endswith(f"through {len(small['every'])} roles.")
    assert all(x["roles"] >= 1 for x in small["objects"])  # real roles per object, not boxes
    fo = a.sens_flow(max_objects=2)  # the least read objects fold into one box, its people each once
    box = fo["objects"][-1]
    assert len(fo["objects"]) == 3 and box["kind"] == "fold" and box["id"] == f"Other objects ({len(f['objects']) - 2})"
    assert box["count"] == a.flow_follow(box["id"], max_objects=2)["count"] <= sum(x["count"] for x in f["objects"][2:])
    assert {l["target"] for l in fo["links"] if l["target"] in {x["id"] for x in f["objects"][2:]}} == set()


def test_usage_changes():  # screens 13, 14: granted vs used (ACCESS_HISTORY), what changed between two snapshots
    assert a.use_state() == (True, None) and a.monday("2026-11-04 10:00").isoformat() == "2026-11-02"
    g = a.granted_used("ENGINEER_01", True, 90)
    rows = {r["object"]: r for r in g["rows"]}
    assert len(g["weeks"]) == 13 == len(rows["SALES.CORE.TBL_CUSTOMER"]["weeks"]) and g["weeks"][-1] == "2026-11-02"
    emp, log = rows["HR.PEOPLE.TBL_EMPLOYEE"], rows["SHARED.LOGGING.TBL_LOGGING"]
    assert emp["used"] is None and emp["suggest"] == "check" and not emp["changes"] and "Activity shows 9 queries" in emp["text"]  # two sources disagree
    assert log["used"] == "read" and log["unused"] == ["INSERT"] and log["changes"] == [
        dict(op="revoke_priv", role=T + "SHARED_LOGGING_READ", privilege="INSERT", object="SHARED.LOGGING.TBL_LOGGING")]
    vw = rows["SALES.MART.VW_CUSTOMER"]
    assert vw["level"] == "own" and vw["suggest"] == "trim" and not vw["changes"]  # ownership is transferred, not revoked
    assert rows["SALES.CORE.TBL_CUSTOMER"]["suggest"] == "keep" and g["rows"][0]["suggest"] == "check"
    assert g["counts"]["changes"] == len(g["changes"]) == 1 and g["counts"]["write_unused"] == 1
    assert {r["object"]: r["used"] for r in a.granted_used("ENGINEER_01", True, 180)["rows"]}["HR.PEOPLE.TBL_EMPLOYEE"] == "read"
    rp = {r["object"]: r for r in a.granted_used("REPORT_01")["rows"]}["SALES.CORE.TBL_CUSTOMER"]  # read through a view
    assert a.base_read() and rp["through"] and rp["suggest"] == "keep" and not rp["unused"]
    a.what_if(g["changes"])  # the trim simulates
    r = a.granted_used(F + "ANALYST", False, 30)
    assert r["people"] == 3 and {x["used"] for x in r["rows"]} == {"read"}
    d = a.diff(a.fake_previous())
    assert a.run["RUN_ID"] == "fake" and len(a.findings()) == len(a.cached("findings", a.findings))  # put back after
    ev = {e["text"]: e for e in d["events"]}
    ins = ev[f"{T}SHARED_LOGGING_READ was granted INSERT on SHARED.LOGGING.TBL_LOGGING"]
    assert ins["kind"] == "gain" and ins["by"] == F + "DEPLOY" and "17" in {f["num"] for f in ins["findings"]} and ins["sensitive"]
    grp = ev[f"GRP_ANALYSTS was granted role {F}ANALYST"]
    assert grp["people"] == ["ANALYST_01", "ANALYST_02"] and "can now read" in grp["impact"]
    lost = ev[f"Role {T}SALES_CORE_WRITE was revoked from {F}MARKETING"]
    assert lost["kind"] == "lose" and lost["impact"] == "MARKETING_01 can no longer change SALES.CORE.TBL_CUSTOMER"
    own = ev[f"Role {T}SALES_MART_OWNER was revoked from {F}ANALYST"]
    assert own["impact"].startswith("Nobody loses") and own["findings"][0] | dict() == dict(num="4", severity="High",
                                                                                         title=a.RULES["4"][0], fixed=True)
    assert ev["ANALYST_02 became dormant (no login for 90 days)"]["kind"] == "user"
    assert any(e["kind"] == "risk" and "#7" in e["text"] and "ANALYST_02" in e["subjects"] for e in d["events"])
    assert d["counts"]["all"] == len(d["events"]) and d["counts"]["gain"] == 2 and d["counts"]["lose"] == 3 and d["high"] >= 1
    assert ev["Role " + T + "SALES_CLEAN_READ was revoked from ANALYST_01"]["impact"] == "ANALYST_01 can no longer read SALES.CLEAN.TBL_ORDER"
    assert ("ANALYST_01", "SALES.MART.VW_CUSTOMER") in d["gained"] and ("MARKETING_01", "SALES.CORE.TBL_CUSTOMER") in d["lost"]
    assert not a.diff(a.fake())["events"]  # the same data: nothing changed
    a.build(a.only(a.fake(), "ENGINEER_01"))
    assert a.use_state()[0] and a.granted_used("ENGINEER_01")["rows"]
    a.build(dict(a.fake(), OBJECT_USE=None))
    assert a.use_state()[0] is False


def test_object_activity():  # every object by last use: age buckets, read / write patterns, new, no-data types
    x = a.object_activity()
    r = {o: dict(type=k, last_read=lr, last_write=lw, days=d, bucket=b, new=n, use=dict(zip(a.PERIODS, u)), history=h)
         for o, k, lr, lw, d, b, n, u, h in x["rows"]}
    pat = lambda o, days: a.pattern(r[o]["use"][days])  # noqa: E731
    assert {v["bucket"] for v in r.values()} == set(a.BUCKETS)  # the demo has every bucket
    assert pat("SALES.CORE.TBL_CUSTOMER", 90) == "both" and r["SALES.CORE.TBL_CUSTOMER"]["new"]  # altered in the window
    assert pat("SALES.RAW.TBL_ORDER_RAW", 90) == "read_only" and pat("SALES.CLEAN.TBL_ORDER", 90) == "write_only"
    ch = r["SALES.PIPELINE.TBL_CUSTOMER_CHANGES"]
    assert ch["bucket"] == "180" and pat("SALES.PIPELINE.TBL_CUSTOMER_CHANGES", 90) == "none" == pat("SALES.PIPELINE.TBL_CUSTOMER_CHANGES", 30)
    assert pat("SALES.PIPELINE.TBL_CUSTOMER_CHANGES", 180) == "write_only" and ch["last_read"] == "" and ch["days"] > 90
    assert r["SALES.PIPELINE.DT_CUSTOMER_DAILY"]["bucket"] == "90" and r["HR.PAYROLL.TBL_PAY_01"]["bucket"] == "none"
    assert r["HR.PAYROLL.TBL_PAY_01"]["days"] is None and not r["HR.PAYROLL.TBL_PAY_01"]["new"]
    assert {r[o]["bucket"] for o in r if r[o]["type"] in a.NO_USE} == {"nodata"}  # procedures, functions, tasks: no data
    assert r["WH_SALES_XS"]["bucket"] == "30" and r["WH_SALES_XS"]["use"][30][2] == 2  # warehouses: QUERY_HISTORY
    assert (r["WH_SALES_XS"]["history"], r["SALES.MART.ST_CUSTOMER_LOOKUP"]["history"], r["HR.PAYROLL.TBL_PAY_01"]["history"]) == (30, 60, 180)
    assert r["SALES.MART.ST_CUSTOMER_LOOKUP"]["bucket"] == "30" and r["SALES.MART.ST_CUSTOMER_LOOKUP"]["use"][30][2] == 1
    assert x["patterns"][90] == dict(read_only=5, write_only=1, both=1, none=29) and x["new"] == 1 and not x["notes"]
    assert sum(sum(b.values()) for b in x["types"].values()) == len(x["rows"]) and "STREAM" not in x["types"]
    d = a.fake()  # only a BASE read (through a view) on a table: read, not unused; a built-in is never listed
    d["OBJECT_USE"] = [dict(USER_NAME="REPORT_01", OBJECT_NAME="HR.PAYROLL.TBL_PAY_01", WEEK="2026-10-26", ACTION="BASE",
                            QUERIES=4, LAST_USED="2026-10-28 10:00")]
    d["GRANT"].append(dict(GRANTEE_ROLE="PUBLIC", PRIVILEGE="SELECT", GRANTED_ON="VIEW", IS_FUTURE=False,
                           OBJECT_NAME="SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY"))
    a.build(d)
    y = {o: (b, u) for o, _, _, _, _, b, _, u, _ in a.object_activity()["rows"]}
    assert y["HR.PAYROLL.TBL_PAY_01"] == ("30", ((4, 0, 1, 0),) * 3) and a.pattern(y["HR.PAYROLL.TBL_PAY_01"][1][0]) == "read_only"
    assert "SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY" not in y
    snap = a.day(a.ref_time())  # windows count days like days_since: a read 29 days back is in the 30-day window, 31 is not
    assert snap.weekday() == 0
    for back, b, n30 in ((29, "30", 1), (31, "90", 0), (89, "90", 0), (92, "180", 0)):
        lu = snap - a.timedelta(days=back)
        d = a.fake()
        d["OBJECT_USE"] = [dict(USER_NAME="REPORT_01", OBJECT_NAME="HR.PAYROLL.TBL_PAY_01", WEEK=str(a.monday(lu)), ACTION="READ",
                                QUERIES=3, LAST_USED=f"{lu} 10:00")]
        d["USAGE"] = [u for u in d["USAGE"] if u["NAME"] != "WH_FINANCE_XS"]  # a warehouse idle over its 30 days of history
        a.build(d)
        w = {x[0]: x for x in a.object_activity()["rows"]}
        p = w["HR.PAYROLL.TBL_PAY_01"]
        assert (p[4], p[5], p[7][0][2], a.pattern(p[7][1])) == (back, b, n30, "read_only" if back <= 90 else "none"), back
        assert w["WH_FINANCE_XS"][4:6] == (None, "nodata") and w["WH_FINANCE_XS"][8] == 30  # older use unknown: not "not used"
    a.build(dict(a.fake(), OBJECT_USE=None))  # ACCESS_HISTORY not read: "no data", never "not used"; the note says why
    z = a.object_activity()
    assert z["types"]["TABLE"]["nodata"] == sum(z["types"]["TABLE"].values()) and z["notes"]
    assert z["types"]["WAREHOUSE"]["30"] == 2 and z["patterns"][90] == dict(read_only=0, write_only=0, both=0, none=0)


def test_diff_kept():  # What changed made at refresh time, from the replaced data set still kept built, equals a.diff
    prev, now = a.fake_previous(), a.fake()
    a.build(now)
    want = json.dumps(a.diff(prev), default=str, sort_keys=True)
    a.build(prev, "prev")
    a.cached("findings", a.findings)
    a.build(now, "now")
    a.cached("findings", a.findings)
    findings = a.findings

    def boom():
        raise AssertionError("prev checked again")
    try:
        a.findings = boom  # now's are in memo, prev's kept with its built set
        got = a.diff(prev, None, "prev")
    finally:
        a.findings = findings
    assert json.dumps(got, default=str, sort_keys=True) == want and a.run["RUN_ID"] == "fake" and ("prev", False) in a.built


def test_used_anyway():  # use without a grant: evidence beside a No, never a grant
    view, app, own = "SALES.MART.VW_CUSTOMER", "SALES.MART.ST_CUSTOMER_LOOKUP", T + "SALES_MART_OWNER"
    key = lambda xs: [(x["app"], x["role"], x["how"], x["queries"]) for x in xs]
    hit = [(app, own, "app", 42)]
    for o, pv in ((view, None), (view, "SELECT"), (view, "USAGE"), ("SALES.MART", None), ("SALES", "USAGE"), (app, "USAGE"), (app, None)):
        assert key(a.used_anyway("SUPPORT_01", True, o, pv)) == hit, (o, pv)
    for o, pv in ((view, "DELETE"), (view, "OWNERSHIP"), (view, "REFERENCES"), (app, "OWNERSHIP"), ("SALES.CORE.TBL_CUSTOMER", None),
                  ("SALES.MART", "CREATE TABLE"), ("WH_SALES_XS", None)):
        assert a.used_anyway("SUPPORT_01", True, o, pv) == [], (o, pv)
    assert key(a.used_anyway(own, False, view)) == hit and a.used_anyway("NOBODY", True, view) == []
    tbl = "SALES.CORE.TBL_CUSTOMER"
    ins = a.used_anyway("ENGINEER_01", True, tbl, "INSERT")  # an INSERT is no DELETE; a MERGE may be either
    assert ins and ins[0]["how"] == "role" and not a.used_anyway("ENGINEER_01", True, tbl, "DELETE")
    assert a.used_anyway("SVC_DEPLOY", True, tbl, "DELETE") and a.used_anyway("ENGINEER_01", True, tbl, "OWNERSHIP")
    reach = {x["name"] for x in a.who_has(view)["people"]}
    assert [x["user"] for x in a.used_by(view, reach)] == ["SUPPORT_01"] and "SUPPORT_01" not in reach
    assert a.used_by(app, {x["name"] for x in a.who_has(app)["people"]}) == []  # SUPPORT_01 holds USAGE on the app
    d = a.fake()  # the query names no app, and nobody is granted the app
    d["ACTIVITY"] = [dict(x, APP=None) for x in d["ACTIVITY"]]
    d["GRANT"] = [g for g in d["GRANT"] if not (g["OBJECT_NAME"] == app and g["PRIVILEGE"] == "USAGE")]
    d["ACTIVITY"].append(dict(d["ACTIVITY"][0], USER_NAME="SYSTEM", ROLE_NAME=own, OBJECT_NAME=view))
    a.build(d)
    assert key(a.used_anyway("SUPPORT_01", True, app)) == [(None, own, "owner", 42)] == key(a.used_anyway("SUPPORT_01", True, view))
    assert [(x["user"], x["how"]) for x in a.used_by(app, set())] == [("SUPPORT_01", "owner")]
    assert "SYSTEM" not in {x["user"] for x in a.used_by(view, set())}
    x = a.activity(app, "app", "SUPPORT_01")
    assert x["likely"] == 42 == sum(x["daily"]) and all(r["likely"] for r in x["rows"])
    u = a.app_use(app, x["rows"])
    assert u["opened"]["SUPPORT_01"]["likely"] and not u["can"] and not u["saw"]
    # a container-runtime app runs as Snowflake's own user: the app, not a viewer; its reads of itself are housekeeping
    base = next(r for r in d["ACTIVITY"] if r["USER_NAME"] == "SUPPORT_01")
    rt = dict(base, USER_NAME="STPLATSTREAMLIT1", ACTION="WRITE", QUERY_TYPE="INSERT")
    a.build(dict(d, ACTIVITY=d["ACTIVITY"] + [rt, dict(rt, OBJECT_NAME=app, ACTION="READ", QUERY_TYPE="DESCRIBE", QUERIES=1000)]))
    x = a.activity(app, "app")
    assert x["housekeeping"] == 1000 and app not in {r["object"] for r in x["rows"]}
    assert {r["user"]: r["kind"] for r in x["rows"]}["STPLATSTREAMLIT1"] == "app"
    u = a.app_use(app, x["rows"], a.day(x["first"]))
    assert "STPLATSTREAMLIT1" not in u["opened"] and u["runtime"]["STPLATSTREAMLIT1"]["roles"] == [own]
    assert u["runtime"]["STPLATSTREAMLIT1"]["people"] == ["SUPPORT_01"]  # opened the app in the same hour
    assert not [c for c in a.checks() if c[0] == "24" and "STPLATSTREAMLIT1" in str(c)]
    a.build(d)
    held = [dict(r, USER_NAME="ENGINEER_01") for r in d["ACTIVITY"] if r["USER_NAME"] == "SUPPORT_01"]
    d["USER_ROLE"].append(dict(USER_NAME="ENGINEER_01", ROLE_NAME=own))
    a.build(dict(d, ACTIVITY=held))  # the same use by a holder of the owner role is their own, not the app's
    assert a.activity(app, "app")["rows"] == [] == a.used_anyway("ENGINEER_01", True, app)
    a.build(dict(d, ACTIVITY=[dict(r, APP=app, OBJECT_NAME="HR.PEOPLE.TBL_EMPLOYEE") for r in held]))
    # an app of the schema that reads elsewhere is use of the schema
    assert {b["key"] for b in a.activity("SALES.MART", "scope")["by"]["object"]} == {"HR.PEOPLE.TBL_EMPLOYEE"}
    assert a.used_anyway("ENGINEER_01", True, "SALES.MART")[0]["how"] == "app" and not a.activity("SALES.CORE", "scope")["rows"]
    n = dict.fromkeys(("ROLE_NAME", "APP", "LAST_USED", "QUERY_TYPE", "QUERIES", "CLIENT", "HOURS"))
    a.build(dict(a.fake(), ACTIVITY=[dict(r, **n) for r in a.fake()["ACTIVITY"]]))
    assert key(a.used_anyway("SUPPORT_01", True, view)) == [(None, None, "owner", 0)] and a.used_by(view, set())
    assert a.activity(app, "app")["rows"] == [] and a.activity("SALES.MART", "scope")["rows"]
    a.build(dict(a.fake(), ACTIVITY=None))
    assert a.used_anyway("SUPPORT_01", True, view) == [] == a.used_by(view, set())
    a.build(a.fake())


def test_activity():  # Activity tabs and rules 24-28: ACCESS_HISTORY per day, user, role, client and statement
    assert a.act_state() == (True, None)
    x = a.activity("SALES.CORE.TBL_CUSTOMER", "object")
    assert len(x["daily"]) == a.ACTIVITY_DAYS and x["last"] == "2026-11-02" and sum(x["daily"]) == sum(r["queries"] for r in x["rows"])
    assert {b["key"] for b in x["by"]["client"]} == {"Python", "JDBC", "Snowsight"}
    assert [(r["user"], r["type"]) for r in x["ddl"]] == [("ENGINEER_01", "ALTER_TABLE_ADD_COLUMN")]
    assert [b["key"] for b in a.activity("SYSADMIN", "role")["by"]["user"]] == ["OPS_01"]
    assert a.activity("NOBODY", "user")["rows"] == []
    f = {c[0]: c for c in a.checks() if int(c[0]) >= 24}
    assert f["24"][4] == ["ENGINEER_01", F + "ENGINEER", "SALES.CORE.TBL_CUSTOMER"]  # SVC_DEPLOY's MERGE: a service user
    assert f["25"][2] == "SVC_DEPLOY" and f["26"][4] == ["OPS_01", "SYSADMIN"]
    assert f["27"][4] == ["ENGINEER_01", "HR.PEOPLE.TBL_EMPLOYEE"] and "400 queries" in f["28"][3] and "19x the usual day" in f["28"][3]
    for r in x["rows"]:  # hours of day (UTC, weekdays) plus weekend queries add up to the row's queries
        assert sum(r["hours"]) + r["weekend"] == r["queries"] and r["first_day"] <= r["last"][:10]
    ins = next(r for r in x["rows"] if r["type"] == "INSERT")
    assert [h for h, v in enumerate(ins["hours"]) if v] == [13, 22]  # Snowsight use partly at 22:00 UTC: off-hours
    assert {(r["user"], r["kind"]) for r in x["rows"] if r["interactive"]} == {("ENGINEER_01", "person"), ("SVC_DEPLOY", "service")}
    h = a.history_sql("2026-05-04", "2026-09-04", False)  # both reads in one ACCESS_HISTORY scan, each with its own cut
    for part in (a.use_sql("2026-05-04"), a.activity_sql("2026-09-04", False)):
        assert part.replace(f"FROM {a.AU}.ACCESS_HISTORY WHERE", "FROM A0 WHERE") in h
    assert h.count(f"{a.AU}.ACCESS_HISTORY") == 1 and h.count("FROM A0 WHERE") == 2
    use, act = dict(zip(a.USE_COLS, "UOWAQL")), dict(zip(a.ACT_COLS, "DURCOAYQLHPSWIJXNMBKTZ"))
    assert a.history_rows([dict(dict.fromkeys(a.ACT_COLS), **use, PART="USE"),
                           dict(dict.fromkeys(a.USE_COLS), **act, PART="ACT")]) == ([use], [act])
    sql = a.activity_sql("2026-01-01")
    assert "CONVERT_TIMEZONE('UTC'" in sql and "OBJECT_AGG(HR::STRING, N::VARIANT) AS HOURS" in sql and "StreamlitName" in sql
    # a query without a QUERY_HISTORY row is kept with the role unknown; the app's own queries still left out
    assert f"COALESCE(Q.ROLE_NAME, '{a.UNKNOWN_ROLE}') AS ROLE_NAME" in sql and "H LEFT JOIN Q ON Q.QUERY_ID = H.QUERY_ID" in sql
    assert " JOIN Q ON" not in sql.replace("LEFT JOIN Q ON", "") and "NOT COALESCE(Q.OWN, FALSE)" in sql and "AS OWN" in sql
    unk = [x for x in a.acts if x["ROLE_NAME"] == a.UNKNOWN_ROLE]  # the fake one: counted as a read, no rule finding
    assert unk and unk[0]["QUERY_TYPE"] is None and unk[0]["WAREHOUSE_NAME"] is None
    assert a.readers_of(unk[0]["OBJECT_NAME"])["rows"] and not any(a.UNKNOWN_ROLE in str(c) for c in a.checks())
    assert a.activity("SALES.CORE", "scope")["by"]["object"][0]["key"].startswith("SALES.CORE.")  # a schema: all in it
    assert "LIKE 'SALES.CORE.%'" in a.query_sql("SALES.CORE", "scope", "2026-09-04", "2026-11-02")
    assert "O'BRIEN" not in a.query_sql("O'BRIEN", "user", "2026-09-04", "2026-11-02").replace("O''BRIEN", "")  # quoted
    for what in a.ACT_FILTER:  # X is not in scope inside its own CTE: its WHERE uses H. / Q. columns
        sql = a.activity_section_sql("SALES.CORE", what, "2026-09-04", "2026-11-02", "tiles")["sql"]
        inside = sql[sql.index("X AS ("):sql.index("-- not the app's own")]
        assert not re.search(r"\bX\.", inside) and "S.CREATED_ON < DATEADD(DAY, 1, ($TO_DAY" in inside, what
        assert "Q.START_TIME < DATEADD(DAY, 1, ($TO_DAY" in inside, what
    once = a.activity_once_sql("SALES.CORE", "scope", "2026-09-04", "2026-11-02", list(a.ACT_SECTIONS))["sql"]  # base read once
    base, rest = once.split("SET BASE_ID = LAST_QUERY_ID();")
    assert base.rstrip().endswith("SELECT * FROM X;") and "ACCOUNT_USAGE" not in rest and "SET IN_SCOPE = 'SALES.CORE';" in base
    assert rest.count("WITH X AS (SELECT * FROM TABLE(RESULT_SCAN($BASE_ID)))") == len(a.ACT_SECTIONS)
    assert all(s[2] in rest for s in a.ACT_SECTIONS.values()) and "SET WORK_START = " in base
    assert a.page_sql("access", {"user": "ENGINEER_01", "show": "activity"})[0]["title"].startswith("Every section from one read")
    sql = a.query_sql("SALES.CORE", "scope", "2026-09-04", "2026-11-02")
    assert "Q.START_TIME < DATEADD(DAY, 1, '2026-11-02" in sql and "S.CREATED_ON >= " not in sql
    w = a.warehouse_use("WH_SALES_XS")
    assert w["used"] and w["used"][0]["queries"] >= w["used"][-1]["queries"] and not {r["user"] for r in w["used"]} & set(w["unused"])
    g, gone = a.activity_graph("SALES.CORE.TBL_CUSTOMER", "object", x["rows"])  # the grant path behind each use
    assert not gone and g[0][0] == ("Users", ["ANALYST_01", "ENGINEER_01", "SVC_DEPLOY"]) and g[0][-1][1] == ["SALES.CORE.TBL_CUSTOMER"]
    assert ("ANALYST_01", "GRP_ANALYSTS") in g[1]
    assert a.used_path("ENGINEER_01", F + "ENGINEER", "SALES.CORE.TBL_CUSTOMER", "WRITE")[1] in a.WRITE_PRIVS
    g, gone = a.activity_graph("SYSADMIN", "role", a.activity("SYSADMIN", "role")["rows"])
    assert g is None and gone == [dict(user="OPS_01", role="SYSADMIN", object="FINANCE.REPORT.TBL_REVENUE", action="READ")]
    s = a.activity_sensitive("SALES.CORE.TBL_CUSTOMER", "object", x["rows"])[0]  # what each role used sees
    who = {(p["user"], p["role"]): p for p in s["people"]}
    assert s["columns"] == ["BIRTH_DATE", "EMAIL", "PHONE"] and list(s["masking"]) == ["EMAIL"]
    assert who[("ENGINEER_01", F + "ENGINEER")]["clear"] == ["BIRTH_DATE", "EMAIL", "PHONE"]
    assert who[("ANALYST_01", "GRP_ANALYSTS")]["masked"] == ["EMAIL"]
    m = a.mark_sensitive("SALES.CLEAN.TBL_ORDER")  # text only: an existing tag of the account, never run
    assert "ALTER TABLE SALES.CLEAN.TBL_ORDER SET TAG SHARED.GOVERNANCE.SENSITIVITY = 'CONFIDENTIAL';" in m["sql"]
    assert 'object_identifiers = ["\\"SALES\\".\\"CLEAN\\".\\"TBL_ORDER\\""]' in m["tf"] and "SYSTEM$CLASSIFY" in m["sql"]
    app = "SALES.MART.ST_CUSTOMER_LOOKUP"  # a Streamlit app: who opened it, and its owner's data it shows (rule 29)
    x = a.app_exposure(app)
    assert x["owner"] == [T + "SALES_MART_OWNER"] and x["exposed"] == {"SUPPORT_01": ["SALES.MART.VW_CUSTOMER"]}
    assert (x["runs"]["pool"], x["runs"]["warehouse"], x["runs"]["missing"]) == ("SYSTEM_COMPUTE_POOL_CPU", "WH_SALES_XS", [])
    assert a.app_exposure("SALES.PIPELINE.ST_ORDER_BOARD")["runs"]["missing"] == ["WH_FINANCE_XS"]  # its owner lacks USAGE
    d = a.fake()  # the warehouse through a role below the owner: usable; a pool of its own nobody granted: missing
    d["GRANT"].append(dict(GRANTEE_ROLE=T + "SALES_PIPELINE_OWNER", PRIVILEGE="USAGE", GRANTED_ON="ROLE",
                           OBJECT_NAME=T + "WAREHOUSE_OWNER", IS_FUTURE=False))  # that role owns WH_FINANCE_XS
    d["APP"][1] |= dict(COMPUTE_POOL="POOL_APPS")
    a.build(d)
    assert a.app_exposure("SALES.PIPELINE.ST_ORDER_BOARD")["runs"]["missing"] == ["POOL_APPS"]
    got, _, _ = a.app_info(["D.S.APP"], lambda s: [[{"query_warehouse": '"wh x"', "compute_pool": None}]], str)
    assert (got[0]["QUERY_WAREHOUSE"], got[0]["COMPUTE_POOL"]) == ("wh x", None)  # quotes off, as the grants name it
    a.build(dict(a.fake(), APP=None))  # a setup from before TBL_ACCESS_APP: nothing said about where it runs
    assert a.app_exposure(app)["runs"] is None
    a.build(a.fake())
    assert [b["key"] for b in a.activity(app, "app")["by"]["user"]] == ["SUPPORT_01"]
    r29 = [c for c in a.checks() if c[0] == "29"]
    assert [(c[2], c[4]) for c in r29] == [(T + "SALES_MART_EXECUTE", [T + "SALES_MART_EXECUTE", app])]
    w = a.what_if([dict(op="revoke_priv", role=T + "SALES_MART_EXECUTE", privilege="USAGE", object=app)])  # its fix
    assert ("29", "fixed") in {(f["num"], f["status"]) for f in w["findings"]}, w["findings"]
    a.build(a.fake())
    d = a.fake()  # the same changes through a role that owns the table: not rule 24
    d["ACTIVITY"] = [dict(x, ROLE_NAME=T + "SALES_CORE_OWNER") if x["USER_NAME"] == "ENGINEER_01" and x["ACTION"] != "READ"
                     else x for x in d["ACTIVITY"]]
    a.build(d)
    assert "24" not in {c[0] for c in a.checks()}
    a.build(dict(a.fake(), ACTIVITY=None))
    assert a.act_state()[0] is False and "TBL_ACCESS_ACTIVITY" in a.act_state()[1] and not a.rules_activity()
    old = [dict(DAY="2026-08-01"), dict(DAY="2026-10-20"), dict(DAY="2026-10-30"), dict(DAY="2026-10-31", ACTION="JOIN")]
    keep, since = a.activity_start(old, "2026-11-02 07:00", a.BASE_SINCE)[:2]  # kept up to the day before the last, older than 60 days dropped
    assert keep == old[1:2] and since.isoformat() == "2026-10-30"
    assert a.activity_start(None, "2026-11-02", None) == ([], a.day("2026-09-03"), a.day("2026-09-03"), None)
    assert a.activity_start(old[:1], "2026-11-02", a.BASE_SINCE)[1] == a.day("2026-09-03")  # a read older than the window: all again
    assert a.activity_start(old, "2026-11-02 07:00", "2026-12-03")[:2] == ([], a.day("2026-09-03"))  # before BASE_SINCE: no BASE rows, all again


def test_through():  # reads through a view (BASE rows) apart from direct use; a view in the middle inferred from the dependencies
    d = a.fake()
    a.build(dict(d, ACTIVITY=[x for x in d["ACTIVITY"] if x["ACTION"] != "BASE"]))
    without = sorted(map(repr, a.checks()))
    direct = a.activity("SALES.CORE.TBL_CUSTOMER", "object")
    a.build(d)
    assert a.thru and all(x["ACTION"] == "BASE" for x in a.thru) and not [x for x in a.acts if x["ACTION"] == "BASE"]
    assert sorted(map(repr, a.checks())) == without  # rules 24-28 count direct use only: BASE rows add no finding
    assert a.activity("SALES.CORE.TBL_CUSTOMER", "object") == direct  # the direct counts stay as they were
    t = a.through("SALES.CORE.TBL_CUSTOMER", "object")
    assert t["via"] == [dict(key="SALES.MART.VW_CUSTOMER", n=t["queries"])] and t["queries"] == sum(
        int(x["QUERIES"]) for x in d["ACTIVITY"] if x["OBJECT_NAME"] == "SALES.MART.VW_CUSTOMER" and x["ACTION"] == "READ")
    assert {r["user"] for r in t["rows"]} == {"REPORT_01", "ANALYST_01", "SUPPORT_01"} and len(t["rows"][0]["daily"]) == a.ACTIVITY_DAYS
    assert a.through("SALES.CORE.TBL_CUSTOMER", "object", "REPORT_01")["n"] == 1
    assert a.through("SALES.CORE.TBL_CUSTOMER", "object", kinds={"dml"})["n"] == 0  # a read through a view is a read
    assert a.through("HR_01", "user")["rows"][0]["object"] == "HR.PAYROLL.TBL_PAY_00"
    assert a.through("", "all", days=7)["queries"] < a.through("", "all")["queries"]
    m = a.used_through("HR.PAYROLL.VW_PAY_MONTH")  # between VW_PAY_YEAR (read) and TBL_PAY_00: no row of its own
    assert [(x["object"], x["path"]) for x in m["tops"]] == [("HR.PAYROLL.VW_PAY_YEAR", ["HR.PAYROLL.VW_PAY_MONTH", "HR.PAYROLL.VW_PAY_YEAR"])]
    assert m["tops"][0]["queries"] == a.through("HR.PAYROLL.TBL_PAY_00", "object")["queries"] and not m["capped"]
    assert a.used_through("HR.PAYROLL.VW_PAY_YEAR") is None and a.used_through("HR.PAYROLL.TBL_PAY_00") is None  # used directly
    a.dep_of["HR.PAYROLL.VW_PAY_YEAR"] = {"HR.PAYROLL.VW_PAY_MONTH": "VIEW"}  # a cycle ends the walk
    try:
        assert len(a.used_through("HR.PAYROLL.VW_PAY_MONTH")["tops"]) == 1
    finally:
        a.dep_of.pop("HR.PAYROLL.VW_PAY_YEAR")
    a.build(d)


def test_review_fixes():  # service users are never dormant on the new screens, search answers, row policies, subjects
    d = a.fake()
    for x in d["USER"]:
        if x["USER_NAME"] == "SVC_DEPLOY":
            x["LAST_SUCCESS_LOGIN"] = None
    a.build(d)
    assert a.status("SVC_DEPLOY") == "never" and not a.stale("SVC_DEPLOY") and a.stale("FIN_14") and a.stale("ANALYST_02")
    assert a.flow_group("SVC_DEPLOY", a.admin_users()) == "service"
    assert "SVC_DEPLOY" not in {f["grantee"] for f in a.rules_users()}  # the same test as rule 16
    a.build(a.fake())
    for n, u in [(x, True) for x in a.users] + [(r, False) for r in a.roles]:
        full = a.ladder_counts(a.access_objects(a.grants(n, u), u))
        assert a.reach_counts(n, u) == {k: full[k] for k in ("read", "change", "own")}, n
    assert list(a.row_tables()) == sorted(a.row_tables()) and len(a.row_tables()) == a.governance_kpis()["row_tables"] == 3
    assert a.row_tables()["FINANCE.REPORT.TBL_REVENUE"] == ["SHARED.GOVERNANCE.RAP_REGION"]
    prev, now = a.fake_previous(), a.fake()  # a new user named like a role: its events never match the role's subject
    r = F + "ANALYST"
    now["USER"].append(dict(now["USER"][0], USER_NAME=r, LAST_SUCCESS_LOGIN="2026-11-01 08:00"))
    now["USER_ROLE"].append(dict(USER_NAME=r, ROLE_NAME=F + "MARKETING", GRANTED_BY="SECURITYADMIN"))
    a.build(now)
    ev = a.diff(prev)["events"]
    mine = [e for e in ev if r + a.UTAG in e["subjects"]]
    assert mine and all(r not in e["subjects"] for e in mine if e["kind"] == "user")
    assert any(e["text"] == f"New user {r}" for e in mine) and any(r in e["subjects"] and r + a.UTAG not in e["subjects"] for e in ev)


def test_readme_rules():  # docs/make_readme.py fills README.html's rule table from access.py and server.RULE_INFO
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_readme", os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "make_readme.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    t = m.rules()
    assert t.count('<td class="num">') == len(a.RULES) and t.count('class="grp"') == len({v[1] for v in m.server.RULE_INFO.values()})
    html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "README.html"), encoding="utf-8").read()
    for name, body in (("rules", t), ("overview", m.canvas("overview", 1080, 440, m.OVERVIEW, m.OVERVIEW_ARROWS)),
                       ("flow", m.canvas("flow", 1080, 640, m.FLOW, m.FLOW_ARROWS, m.LANES))):
        assert m.inject(html, name, body) == html, f"README.html {name} is out of date: python docs/make_readme.py"


def test_with_sql():  # Compare / Request / Granted vs used SQL comes from access.py, role kinds from the grant data
    g = lambda **c: a.with_sql(dict(op="grant", toUser=False) | c)
    odd = a.FUNC + ".SPECIAL"  # an account role with a dot: not a database role
    x = g(role=odd, to=a.FUNC + "X")
    assert x["sql"].startswith(f'GRANT ROLE "{odd}" TO ROLE {a.FUNC}X;') and not x["roleDb"] and not x["toDb"], x
    y = g(role="DW.SC_C_CORE", to="DW.SC_C_MART")
    assert y["sql"] == ("GRANT DATABASE ROLE DW.SC_C_CORE TO DATABASE ROLE DW.SC_C_MART;\n"
                        "-- undo: REVOKE DATABASE ROLE DW.SC_C_CORE FROM DATABASE ROLE DW.SC_C_MART;") and y["roleDb"] and y["toDb"]
    assert g(role="F_X", to="JOHN.DOE", toUser=True)["sql"].startswith('GRANT ROLE F_X TO USER "JOHN.DOE";')
    assert g(privilege="SELECT", objectType="TABLE", object="DB.S.a.b", to="F_X")["sql"] == 'GRANT SELECT ON TABLE DB.S."a.b" TO ROLE F_X;'
    r = a.with_sql(dict(op="revoke", privilege="OWNERSHIP", objectType="TABLE", object="SALES.RAW.T", to="F_X", toUser=False))
    assert "COPY CURRENT GRANTS" in r["sql"] and "REVOKE OWNERSHIP" not in r["sql"]
    c = a.compare("ENGINEER_01", True, "ANALYST_01", True, "all")
    assert c["match"] and c["extras"] and all(ch["sql"].endswith(";") or "-- undo" in ch["sql"] for ch in c["match"] + c["extras"])
    u = a.granted_used("ENGINEER_01", True, 90)
    assert u["sql"] and u["sql"] == a.what_if(u["changes"])["sql"]  # the trim reads as What if writes it


def test_describe_not_ddl():
    """ACCESS_HISTORY logs the object of a DESCRIBE as modified by DDL: the app counts it as a look (READ), so it is
    no DDL change and no rule 24 finding."""
    d = a.fake()
    ddl = next(r for r in d["ACTIVITY"] if r["ACTION"] == "DDL")
    d["ACTIVITY"].append(dict(ddl, ACTION="DDL", QUERY_TYPE="DESCRIBE", USER_NAME="ANALYST_01"))
    a.build(d)
    looks = [r for r in d["ACTIVITY"] if r["QUERY_TYPE"] == "DESCRIBE"]
    assert looks and all(r["ACTION"] == "READ" for r in looks)
    assert not any(c[0] == "24" and "DESCRIBE" in str(c) for c in a.checks())
    assert "LIKE 'DESCRIBE%'" in a.ACT_BASE


def test_tag_settings():
    """QUERY_TAG and STREAMLIT_APP come from the environment; a quote in them cannot end the SQL strings."""
    env = dict(os.environ, QUERY_TAG="it's", STREAMLIT_APP="ST_OTHER")
    out = subprocess.run([sys.executable, "-c", "import access as a; print(a.QUERY_TAG, a.APP_ST); "
                          "print(a.activity_sql('2026-01-01'))"], env=env, capture_output=True, text=True, check=True).stdout
    assert out.startswith("it's ST_OTHER") and "= 'it''s' OR" in out and "LIKE '%.ST_OTHER%' AS OWN" in out


def test_progress():
    """live() and the waves report what they do (a.progress): the same data with and without it, a worker number on
    the heavy reads when WORKERS > 1, a count on the SHOW waves, a timeout on its own line with the longer setting."""
    d = a.fake()
    plain, lines = a.live(fake_snowflake(d, False)[0]), []  # SHOW: ACCOUNT_USAGE not readable (no pandas needed)
    with a.progress(lines.append):
        assert a.live(fake_snowflake(d, False)[0]) == plain
    assert lines[-1].startswith("done in ") and any(x.startswith("SHOW GRANTS TO / OF ROLE: ") and " of " in x
                                                    for x in lines), lines

    def snap(sql):  # the snapshot tables: their heavy reads go WORKERS at a time
        if ".TBL_ACCESS_RUN " in sql:
            return [{"RUN_ID": "r1", "FINISHED_AT": "2026-11-03 10:00", "SOURCES": "{}", "NOTES": "{}"}]
        return [dict(x) for x in d.get(re.search(r"TBL_ACCESS_(\w+) WHERE", sql)[1]) or []]
    plain, lines, w = a.snapshot(snap, "D.S"), [], a.WORKERS
    try:
        a.WORKERS = 3
        with a.progress(lines.append):
            assert a.snapshot(snap, "D.S") == plain
    finally:
        a.WORKERS = w
    assert any(re.match(r"\[w[123]\] TBL_ACCESS_GRANT: [\d,]+ rows in \d+ s$", x) for x in lines), lines
    assert lines[-1].startswith("done in "), lines
    lines, n = [], a.STATEMENT_TIMEOUT

    def slow(sql):
        raise TimeoutError(f"{a.step_name(sql)}: {a.timeout_hint()}")
    with a.progress(lines.append):
        got = a.each(slow, ["SHOW GRANTS TO ROLE X", "SHOW GRANTS TO ROLE Y"], what="SHOW GRANTS TO ROLE")
    assert all(isinstance(g, TimeoutError) for g in got)
    assert sum(f"STATEMENT_TIMEOUT={2 * n}" in x for x in lines) == 2 and lines[-1] == "SHOW GRANTS TO ROLE: 2 of 2", lines
    a.each(slow, ["A"], what="no sink")  # outside progress(): nothing to report to, no error


def test_twin():
    """The synthetic twin (twin.py, FAKE=twin) at a fiftieth: same every run, a finding for each rule, and about the
    profile's users, roles and objects times the scale."""
    import twin
    s = 0.02
    assert twin.twin(s) == twin.twin(s)
    a.build(twin.twin(s))
    got = {c[0] for c in a.checks()}
    assert got == {str(i) for i in range(1, 31)}, sorted(set(map(str, range(1, 31))) - got, key=int)
    for n, want in ((len(a.users), twin.USERS), (len(a.roles), 4237), (len(a.objects), twin.OBJECTS)):
        assert abs(n - want * s) <= 0.3 * want * s, (n, want * s)


if __name__ == "__main__":
    import traceback
    again = "ROLE_PREFIXES" in os.environ  # the rerun with another naming
    skip = {"test_perf", "test_pages", "test_live"} if again else set()  # they name no role: once is enough
    tests = [fn for n, fn in globals().items() if n.startswith("test_") and callable(fn) and n not in skip]
    failed = []
    for t in sorted(tests, key=lambda fn: fn.__name__ != "test_cache"):  # every test_ function, test_cache first
        a.build(a.fake())
        try:
            t()
        except Exception:
            failed.append(t.__name__)
            print(f"FAIL {t.__name__}\n{traceback.format_exc()}")
    if not again:  # again with another naming: nothing may depend on F_/T_ literals
        env = {k: v for k, v in os.environ.items() if k != "BUILD_ROLES"} | {"ROLE_PREFIXES": "ZF_,ZT_"}
        if subprocess.run([sys.executable, __file__], env=env).returncode:
            failed.append("rerun with ROLE_PREFIXES=ZF_,ZT_")
    if failed:
        sys.exit(f"FAILED {os.environ.get('ROLE_PREFIXES', 'F_,T_')}: {', '.join(failed)}")
    print(f"ok {os.environ.get('ROLE_PREFIXES', 'F_,T_')} ({len(tests)} tests)")
