-- =============================================================================
-- sql/analysis_queries.sql
-- SQL scripts for database analysis, used by the reliability platform.
-- Compatible with PostgreSQL (with MySQL alternatives noted).
-- =============================================================================


-- ── 1. Top 10 Slowest Queries (PostgreSQL pg_stat_statements) ────────────────
-- Requires pg_stat_statements extension: CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SELECT
    LEFT(query, 200)                                      AS query_snippet,
    calls,
    ROUND((total_exec_time / 1000)::numeric, 2)           AS total_time_sec,
    ROUND((mean_exec_time  / 1000)::numeric, 4)           AS avg_time_sec,
    ROUND((max_exec_time   / 1000)::numeric, 4)           AS max_time_sec,
    ROUND((stddev_exec_time/ 1000)::numeric, 4)           AS stddev_sec,
    rows,
    ROUND(rows::numeric / NULLIF(calls, 0), 2)            AS avg_rows
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 10;


-- ── 2. Active Connections by State ───────────────────────────────────────────
SELECT
    state,
    COUNT(*)                                              AS connection_count,
    MAX(EXTRACT(EPOCH FROM (now() - state_change)))       AS max_duration_sec
FROM pg_stat_activity
WHERE pid <> pg_backend_pid()
GROUP BY state
ORDER BY connection_count DESC;


-- ── 3. Long-Running Queries (>30 seconds) ────────────────────────────────────
SELECT
    pid,
    usename,
    application_name,
    client_addr,
    state,
    ROUND(EXTRACT(EPOCH FROM (now() - query_start))::numeric, 1) AS running_sec,
    LEFT(query, 300)                                      AS query_snippet
FROM pg_stat_activity
WHERE state != 'idle'
  AND query_start < now() - INTERVAL '30 seconds'
  AND pid <> pg_backend_pid()
ORDER BY running_sec DESC;


-- ── 4. Table Bloat Estimate ───────────────────────────────────────────────────
SELECT
    schemaname,
    relname                                               AS table_name,
    n_dead_tup                                            AS dead_rows,
    n_live_tup                                            AS live_rows,
    ROUND(100.0 * n_dead_tup / NULLIF(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
    last_vacuum,
    last_autovacuum,
    last_analyze
FROM pg_stat_user_tables
WHERE n_dead_tup > 1000
ORDER BY dead_pct DESC NULLS LAST
LIMIT 20;


-- ── 5. Index Usage Stats ──────────────────────────────────────────────────────
SELECT
    schemaname,
    relname                                               AS table_name,
    indexrelname                                          AS index_name,
    idx_scan                                              AS index_scans,
    idx_tup_read,
    idx_tup_fetch,
    pg_size_pretty(pg_relation_size(indexrelid))          AS index_size
FROM pg_stat_user_indexes
ORDER BY idx_scan ASC
LIMIT 20;


-- ── 6. Unused Indexes (candidates for removal) ───────────────────────────────
SELECT
    s.schemaname,
    s.relname                                             AS table_name,
    s.indexrelname                                        AS index_name,
    pg_size_pretty(pg_relation_size(s.indexrelid))        AS index_size,
    s.idx_scan
FROM pg_stat_user_indexes s
JOIN pg_index i ON s.indexrelid = i.indexrelid
WHERE s.idx_scan = 0
  AND NOT i.indisprimary
  AND NOT i.indisunique
ORDER BY pg_relation_size(s.indexrelid) DESC
LIMIT 20;


-- ── 7. Cache Hit Ratio ────────────────────────────────────────────────────────
SELECT
    SUM(heap_blks_read)                                   AS heap_read,
    SUM(heap_blks_hit)                                    AS heap_hit,
    ROUND(
        100.0 * SUM(heap_blks_hit) /
        NULLIF(SUM(heap_blks_hit) + SUM(heap_blks_read), 0), 2
    )                                                     AS cache_hit_pct
FROM pg_statio_user_tables;


-- ── 8. Lock Waits ────────────────────────────────────────────────────────────
SELECT
    bl.pid                                                AS blocked_pid,
    ba.usename                                            AS blocked_user,
    kl.pid                                                AS blocking_pid,
    ka.usename                                            AS blocking_user,
    LEFT(ba.query, 200)                                   AS blocked_query,
    LEFT(ka.query, 200)                                   AS blocking_query,
    ROUND(EXTRACT(EPOCH FROM (now() - ba.query_start))::numeric, 1) AS wait_sec
FROM pg_catalog.pg_locks bl
JOIN pg_catalog.pg_stat_activity ba ON bl.pid = ba.pid
JOIN pg_catalog.pg_locks kl
  ON kl.transactionid = bl.transactionid AND kl.pid != bl.pid
JOIN pg_catalog.pg_stat_activity ka ON kl.pid = ka.pid
WHERE NOT bl.granted
ORDER BY wait_sec DESC;


-- ── 9. Database Size Overview ────────────────────────────────────────────────
SELECT
    datname                                               AS database_name,
    pg_size_pretty(pg_database_size(datname))             AS size,
    pg_database_size(datname)                             AS size_bytes
FROM pg_database
ORDER BY size_bytes DESC;


-- ── 10. Replication Lag (Primary) ────────────────────────────────────────────
SELECT
    client_addr,
    usename,
    application_name,
    state,
    sent_lsn,
    write_lsn,
    flush_lsn,
    replay_lsn,
    ROUND(EXTRACT(EPOCH FROM write_lag)::numeric, 2)      AS write_lag_sec,
    ROUND(EXTRACT(EPOCH FROM flush_lag)::numeric, 2)      AS flush_lag_sec,
    ROUND(EXTRACT(EPOCH FROM replay_lag)::numeric, 2)     AS replay_lag_sec,
    sync_state
FROM pg_stat_replication
ORDER BY replay_lag DESC NULLS LAST;
