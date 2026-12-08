-- For the logged-in operator only. One SELECT, no grant, no secret output.
-- Conservative: checks only direct grants, not roles or mysql.* write privileges.
WITH me AS (
 SELECT CONCAT(QUOTE(SUBSTRING_INDEX(CURRENT_USER(),'@',1)),'@',QUOTE(SUBSTRING_INDEX(CURRENT_USER(),'@',-1))) AS principal
), targets AS (
 SELECT 'isegye_melon_trial_attempt' AS tbl UNION ALL SELECT 'isegye_melon_trial_capture'
), needed AS (SELECT 'SELECT' AS priv UNION ALL SELECT 'INSERT'),
covered AS (
 SELECT t.tbl,n.priv FROM targets t CROSS JOIN needed n CROSS JOIN me m
 WHERE EXISTS (SELECT 1 FROM information_schema.USER_PRIVILEGES u WHERE BINARY u.GRANTEE=BINARY m.principal AND u.PRIVILEGE_TYPE=n.priv AND u.IS_GRANTABLE='YES')
 OR EXISTS (SELECT 1 FROM information_schema.SCHEMA_PRIVILEGES s WHERE BINARY s.GRANTEE=BINARY m.principal AND BINARY s.TABLE_SCHEMA=BINARY 'seirian' AND s.PRIVILEGE_TYPE=n.priv AND s.IS_GRANTABLE='YES')
 OR EXISTS (SELECT 1 FROM information_schema.TABLE_PRIVILEGES p WHERE BINARY p.GRANTEE=BINARY m.principal AND BINARY p.TABLE_SCHEMA=BINARY 'seirian' AND BINARY p.TABLE_NAME=BINARY t.tbl AND p.PRIVILEGE_TYPE=n.priv AND p.IS_GRANTABLE='YES')
)
SELECT CASE WHEN NOT (BINARY DATABASE() <=> BINARY 'seirian') THEN 'WRONG_DB'
 WHEN EXISTS (SELECT 1 FROM information_schema.USER_PRIVILEGES u JOIN me m ON BINARY u.GRANTEE=BINARY m.principal WHERE u.PRIVILEGE_TYPE='CREATE USER')
 AND (SELECT COUNT(*) FROM covered)=4 THEN 'DIRECT_GRANTS_FOUND'
 ELSE 'NO_DIRECT_GRANTS_FOUND' END AS runtime_setup;
