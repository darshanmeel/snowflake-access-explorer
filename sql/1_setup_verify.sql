-- Verification of 1_setup.sql: each "-- name:" check prints OK, MISSING, WRONG (row count, "(expect N)") or SKIPPED ("(may fail)"),
-- then VERIFIED or NOT VERIFIED. SnowSQL: !source sql/1_setup_verify.sql (shows the rows; no verdict).

-- name: TABLES (expect 16)
SHOW TABLES LIKE 'TBL_ACCESS_%' IN SCHEMA &DB.&SCHEMA;

-- name: PROCEDURE
DESCRIBE PROCEDURE &DB.&SCHEMA.SP_ACCESS_SNAPSHOT(VARCHAR);

-- name: PROCEDURE_FINDINGS
DESCRIBE PROCEDURE &DB.&SCHEMA.SP_ACCESS_FINDINGS(VARCHAR);

-- name: FUNCTION_ACCESS_OF
DESCRIBE FUNCTION &DB.&SCHEMA.TF_ACCESS_OF(VARCHAR, NUMBER);

-- name: FUNCTION_WHO_CAN
DESCRIBE FUNCTION &DB.&SCHEMA.TF_WHO_CAN(VARCHAR, VARCHAR, NUMBER);

-- name: FUNCTION_CAN
DESCRIBE FUNCTION &DB.&SCHEMA.TF_CAN(VARCHAR, VARCHAR, VARCHAR);

-- name: STAGE_CODE (expect 1)
LIST @&DB.&SCHEMA.STG_ACCESS_CODE;

-- the table functions compile and run, N = 0 before the first snapshot
-- name: CALL_ACCESS_OF
SELECT COUNT(*) AS N FROM TABLE(&DB.&SCHEMA.TF_ACCESS_OF('PUBLIC', 2));

-- name: CALL_WHO_CAN
SELECT COUNT(*) AS N FROM TABLE(&DB.&SCHEMA.TF_WHO_CAN('&DB', NULL, 2));

-- name: CALL_CAN
SELECT COUNT(*) AS N FROM TABLE(&DB.&SCHEMA.TF_CAN('NO_SUCH_USER', 'USAGE', '&DB'));

-- which sources the procedure can use: an error here = that dataset uses the SHOW fallback
-- name: ACCOUNT_USAGE_GRANTS_TO_ROLES (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES WHERE DELETED_ON IS NULL;

-- name: ACCOUNT_USAGE_GRANTS_TO_USERS (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_USERS WHERE DELETED_ON IS NULL;

-- name: ACCOUNT_USAGE_USERS (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.USERS WHERE DELETED_ON IS NULL;

-- name: ACCOUNT_USAGE_QUERY_HISTORY (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY WHERE START_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP());

-- tags and policies: an error here = per-object INFORMATION_SCHEMA fallback (max 300 tables/views), 0 rows on Standard edition
-- name: ACCOUNT_USAGE_TAG_REFERENCES (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.TAG_REFERENCES WHERE OBJECT_DELETED IS NULL;

-- name: ACCOUNT_USAGE_POLICY_REFERENCES (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.POLICY_REFERENCES;

-- lineage and rule 30: OBJECT_DEPENDENCIES; an error here = the Lineage tab says why
-- name: ACCOUNT_USAGE_OBJECT_DEPENDENCIES (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.OBJECT_DEPENDENCIES;

-- object usage (Granted vs used): ACCESS_HISTORY, Enterprise edition; an error here = that screen stays empty
-- name: ACCOUNT_USAGE_ACCESS_HISTORY (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY WHERE QUERY_START_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP());

-- who ran a change (Activity > Changed by): TASK_HISTORY; an error here = no task names, the rest of the activity reads
-- name: ACCOUNT_USAGE_TASK_HISTORY (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.TASK_HISTORY WHERE QUERY_START_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP());

-- Files: loads, pipes, external tables and stages; each may fail alone, the page's note then says why
-- name: ACCOUNT_USAGE_COPY_HISTORY (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY WHERE LAST_LOAD_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP());

-- name: ACCOUNT_USAGE_PIPE_USAGE_HISTORY (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.PIPE_USAGE_HISTORY WHERE START_TIME >= DATEADD(DAY, -1, CURRENT_TIMESTAMP());

-- name: ACCOUNT_USAGE_PIPES (may fail)
SELECT COUNT(*) AS N FROM SNOWFLAKE.ACCOUNT_USAGE.PIPES WHERE DELETED IS NULL;

-- name: SHOW_EXTERNAL_TABLES (may fail)
SHOW EXTERNAL TABLES IN ACCOUNT;

-- name: SHOW_STAGES (may fail)
SHOW STAGES IN ACCOUNT;

-- the pipe's stage and table, cut from its COPY inside Snowflake (flow operator ->>): an error here = no pipe links
-- name: SHOW_PIPES (may fail)
SHOW PIPES IN ACCOUNT ->> SELECT "database_name", "schema_name", "name" FROM $1;

-- streams (rule 22): SHOW only, the streams the developer role can see
-- name: SHOW_STREAMS (may fail)
SHOW STREAMS IN ACCOUNT;

-- account privileges of the developer role: MANAGE GRANTS here = the SHOW fallback sees every grant
-- name: DEV_ROLE_GRANTS (may fail)
SHOW GRANTS TO ROLE &DEV_ROLE;
