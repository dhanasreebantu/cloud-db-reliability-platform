"""
tests/test_slow_query_detector.py
Unit tests for the SlowQueryDetector module.
"""

import pytest
from unittest.mock import patch, MagicMock
from src.queries.slow_query_detector import SlowQueryDetector


@pytest.fixture
def detector():
    with patch("src.queries.slow_query_detector.get_cloudwatch_logs_client"), \
         patch("src.queries.slow_query_detector.get_s3_client"):
        return SlowQueryDetector(engine="postgresql")


@pytest.fixture
def mysql_detector():
    with patch("src.queries.slow_query_detector.get_cloudwatch_logs_client"), \
         patch("src.queries.slow_query_detector.get_s3_client"):
        return SlowQueryDetector(engine="mysql")


# ── PostgreSQL Log Parsing ─────────────────────────────────────────────────────

class TestPostgresqlParsing:
    SAMPLE_LOGS = [
        "2024-01-15 10:23:01 UTC [1234]: duration: 3500.123 ms  statement: SELECT * FROM orders WHERE status = 'pending' AND created_at > NOW() - INTERVAL '1 day'",
        "2024-01-15 10:23:02 UTC [1235]: duration: 250.5 ms  statement: SELECT id FROM users WHERE email = 'test@test.com'",
        "2024-01-15 10:23:03 UTC [1236]: duration: 8200.0 ms  statement: SELECT o.*, p.name FROM orders o JOIN products p ON o.product_id = p.id WHERE o.total > 1000",
        "2024-01-15 10:23:04 UTC [1237]: duration: 1500.0 ms  execute stmt1: SELECT COUNT(*) FROM events",  # Below 2s threshold
    ]

    def test_detects_slow_queries_above_threshold(self, detector):
        results = detector.parse_slow_queries(self.SAMPLE_LOGS)
        assert len(results) == 2   # 3.5s and 8.2s only (1.5s is below 2s threshold)

    def test_sorted_by_duration_desc(self, detector):
        results = detector.parse_slow_queries(self.SAMPLE_LOGS)
        assert results[0]["duration_sec"] >= results[1]["duration_sec"]

    def test_converts_ms_to_seconds(self, detector):
        results = detector.parse_slow_queries(self.SAMPLE_LOGS)
        durations = [r["duration_sec"] for r in results]
        assert 8.2 in durations or any(abs(d - 8.2) < 0.01 for d in durations)

    def test_query_type_classification(self, detector):
        results = detector.parse_slow_queries(self.SAMPLE_LOGS)
        assert all(r["query_type"] == "SELECT" for r in results)

    def test_query_truncated_to_500_chars(self, detector):
        long_log = [f"duration: 5000.0 ms  statement: SELECT {'x' * 600}"]
        results = detector.parse_slow_queries(long_log)
        if results:
            assert len(results[0]["query"]) <= 500


# ── MySQL Log Parsing ──────────────────────────────────────────────────────────

class TestMysqlParsing:
    SAMPLE_MYSQL_LOGS = [
        "# Query_time: 4.567890  Lock_time: 0.000100  Rows_sent: 1000  Rows_examined: 50000\nSELECT * FROM large_table WHERE id > 100;\n",
        "# Query_time: 0.500000  Lock_time: 0.000010  Rows_sent: 1  Rows_examined: 1\nSELECT 1;\n",
        "# Query_time: 12.345000  Lock_time: 0.001000  Rows_sent: 500  Rows_examined: 1000000\nSELECT u.*, o.total FROM users u JOIN orders o ON u.id = o.user_id;\n",
    ]

    def test_detects_slow_mysql_queries(self, mysql_detector):
        results = mysql_detector.parse_slow_queries(self.SAMPLE_MYSQL_LOGS)
        assert len(results) == 2  # 4.5s and 12.3s (0.5s below threshold)

    def test_does_not_convert_mysql_duration(self, mysql_detector):
        # MySQL logs in seconds, not ms
        results = mysql_detector.parse_slow_queries(self.SAMPLE_MYSQL_LOGS)
        max_dur = max(r["duration_sec"] for r in results)
        assert max_dur > 10


# ── Query Classification ───────────────────────────────────────────────────────

class TestQueryClassification:
    def test_select_classified(self, detector):
        assert detector._classify_query("SELECT * FROM users") == "SELECT"

    def test_insert_classified(self, detector):
        assert detector._classify_query("INSERT INTO events VALUES (1, 2)") == "INSERT"

    def test_update_classified(self, detector):
        assert detector._classify_query("UPDATE users SET active = false") == "UPDATE"

    def test_delete_classified(self, detector):
        assert detector._classify_query("DELETE FROM logs WHERE created_at < '2023-01-01'") == "DELETE"

    def test_unknown_classified_as_other(self, detector):
        assert detector._classify_query("VACUUM ANALYZE users") == "OTHER"


# ── Normalization ──────────────────────────────────────────────────────────────

class TestQueryNormalization:
    def test_replaces_string_literals(self, detector):
        result = detector._normalize_query("SELECT * FROM users WHERE email = 'test@test.com'")
        assert "test@test.com" not in result
        assert "?" in result

    def test_replaces_numeric_literals(self, detector):
        result = detector._normalize_query("SELECT * FROM orders WHERE id = 12345")
        assert "12345" not in result

    def test_same_normalized_form_for_equivalent_queries(self, detector):
        q1 = "SELECT * FROM orders WHERE id = 1"
        q2 = "SELECT * FROM orders WHERE id = 9999"
        assert detector._normalize_query(q1) == detector._normalize_query(q2)


# ── Aggregation ────────────────────────────────────────────────────────────────

class TestAggregation:
    def test_aggregates_same_pattern(self, detector):
        queries = [
            {"duration_sec": 3.0, "query": "SELECT * FROM users WHERE id = 1", "query_type": "SELECT", "normalized": "SELECT * FROM users WHERE id = ?"},
            {"duration_sec": 5.0, "query": "SELECT * FROM users WHERE id = 2", "query_type": "SELECT", "normalized": "SELECT * FROM users WHERE id = ?"},
        ]
        agg = detector.aggregate(queries)
        assert agg["total_slow_queries"] == 2
        assert agg["unique_patterns"] == 1
        assert agg["top_patterns"][0]["count"] == 2
        assert agg["top_patterns"][0]["max_duration_sec"] == 5.0

    def test_returns_top_10_patterns(self, detector):
        queries = [
            {"duration_sec": float(i), "query": f"SELECT {i}", "query_type": "SELECT", "normalized": f"SELECT {i}"}
            for i in range(1, 20)
        ]
        agg = detector.aggregate(queries)
        assert len(agg["top_patterns"]) <= 10
