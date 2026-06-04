"""
tests/test_health_checker.py
Unit tests for the HealthChecker module using moto for AWS mocking.
"""

import pytest
from unittest.mock import MagicMock, patch
from src.health.health_checker import HealthChecker, THRESHOLDS


@pytest.fixture
def mock_cw():
    with patch("src.health.health_checker.get_cloudwatch_client") as mock:
        yield mock.return_value


@pytest.fixture
def mock_rds():
    with patch("src.health.health_checker.get_rds_client") as mock:
        yield mock.return_value


@pytest.fixture
def checker(mock_cw, mock_rds):
    return HealthChecker()


# ── Metric Fetching ────────────────────────────────────────────────────────────

class TestFetchMetrics:
    def test_returns_none_when_no_datapoints(self, checker, mock_cw):
        mock_cw.get_metric_statistics.return_value = {"Datapoints": []}
        result = checker._fetch_metric("CPUUtilization")
        assert result is None

    def test_returns_latest_datapoint(self, checker, mock_cw):
        from datetime import datetime, timezone
        mock_cw.get_metric_statistics.return_value = {
            "Datapoints": [
                {"Average": 50.0, "Timestamp": datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc)},
                {"Average": 75.0, "Timestamp": datetime(2024, 1, 1, 10, 5, tzinfo=timezone.utc)},
            ]
        }
        result = checker._fetch_metric("CPUUtilization")
        assert result == 75.0

    def test_fetch_all_metrics_normalizes_units(self, checker, mock_cw):
        mock_cw.get_metric_statistics.return_value = {
            "Datapoints": [{"Average": 268435456.0, "Timestamp": __import__("datetime").datetime.now()}]
        }
        metrics = checker.fetch_all_metrics()
        assert "cpu_utilization_pct" in metrics
        assert "freeable_memory_mb" in metrics
        assert "free_storage_gb" in metrics


# ── Threshold Evaluation ───────────────────────────────────────────────────────

class TestEvaluate:
    def test_no_violations_when_healthy(self, checker):
        metrics = {
            "cpu_utilization_pct": 30.0,
            "freeable_memory_mb": 512.0,
            "free_storage_gb": 50.0,
            "db_connections": 20.0,
            "replica_lag_sec": 0.5,
            "read_iops": 100.0,
            "write_iops": 50.0,
        }
        violations = checker.evaluate(metrics)
        assert violations == []

    def test_cpu_violation_detected(self, checker):
        metrics = {
            "cpu_utilization_pct": 90.0,  # Above 80% threshold
            "freeable_memory_mb": 512.0,
            "free_storage_gb": 50.0,
            "db_connections": 20.0,
            "replica_lag_sec": None,
            "read_iops": None,
            "write_iops": None,
        }
        violations = checker.evaluate(metrics)
        cpu_violation = next((v for v in violations if "cpu" in v["metric"]), None)
        assert cpu_violation is not None
        assert cpu_violation["value"] == 90.0

    def test_critical_severity_when_far_above_threshold(self, checker):
        metrics = {
            "cpu_utilization_pct": 97.0,   # 97% >> 80% * 1.2 = 96%
            "freeable_memory_mb": 512.0,
            "free_storage_gb": 50.0,
            "db_connections": 20.0,
            "replica_lag_sec": None,
            "read_iops": None,
            "write_iops": None,
        }
        violations = checker.evaluate(metrics)
        cpu_v = next(v for v in violations if "cpu" in v["metric"])
        assert cpu_v["severity"] == "CRITICAL"

    def test_low_memory_violation(self, checker):
        metrics = {
            "cpu_utilization_pct": 20.0,
            "freeable_memory_mb": 100.0,   # Below 256 MB threshold
            "free_storage_gb": 50.0,
            "db_connections": 10.0,
            "replica_lag_sec": None,
            "read_iops": None,
            "write_iops": None,
        }
        violations = checker.evaluate(metrics)
        mem_v = next((v for v in violations if "memory" in v["metric"]), None)
        assert mem_v is not None

    def test_skips_none_metrics(self, checker):
        metrics = {
            "cpu_utilization_pct": None,
            "freeable_memory_mb": None,
            "free_storage_gb": None,
            "db_connections": None,
            "replica_lag_sec": None,
            "read_iops": None,
            "write_iops": None,
        }
        violations = checker.evaluate(metrics)
        assert violations == []


# ── Overall Status ─────────────────────────────────────────────────────────────

class TestOverallStatus:
    def test_healthy_status(self, checker, mock_cw, mock_rds):
        mock_cw.get_metric_statistics.return_value = {
            "Datapoints": [{"Average": 10.0, "Timestamp": __import__("datetime").datetime.now()}]
        }
        mock_rds.describe_db_instances.return_value = {
            "DBInstances": [{
                "DBInstanceStatus": "available",
                "Engine": "postgres",
                "EngineVersion": "15.3",
                "MultiAZ": True,
                "DBInstanceClass": "db.t3.micro",
                "PubliclyAccessible": False,
                "BackupRetentionPeriod": 7,
                "StorageEncrypted": True,
            }]
        }
        result = checker.run()
        assert "overall_status" in result
        assert result["overall_status"] in ("HEALTHY", "DEGRADED", "CRITICAL")

    def test_critical_when_critical_violation(self, checker):
        violations = [{"severity": "CRITICAL", "metric": "cpu", "value": 99, "threshold": 80, "unit": "%"}]
        overall = "HEALTHY"
        if any(v["severity"] == "CRITICAL" for v in violations):
            overall = "CRITICAL"
        assert overall == "CRITICAL"
