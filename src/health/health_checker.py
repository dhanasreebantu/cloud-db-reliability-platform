"""
health/health_checker.py
Monitors RDS instance health via CloudWatch metrics and RDS describe APIs.
Checks: CPU, memory, storage, connections, replication lag, IOPS.
"""

import os
from datetime import datetime, timedelta, timezone
from src.utils.aws_clients import get_cloudwatch_client, get_rds_client, get_logger

logger = get_logger(__name__)

DB_INSTANCE_ID = os.environ.get("DB_INSTANCE_ID", "my-rds-instance")

# Alert thresholds (overridable via env vars)
THRESHOLDS = {
    "cpu_utilization": float(os.getenv("THRESHOLD_CPU", "80")),          # %
    "freeable_memory_mb": float(os.getenv("THRESHOLD_MEMORY_MB", "256")), # MB
    "free_storage_gb": float(os.getenv("THRESHOLD_STORAGE_GB", "10")),   # GB
    "db_connections": float(os.getenv("THRESHOLD_CONNECTIONS", "100")),
    "replica_lag_sec": float(os.getenv("THRESHOLD_LAG_SEC", "30")),
    "read_iops": float(os.getenv("THRESHOLD_READ_IOPS", "1000")),
    "write_iops": float(os.getenv("THRESHOLD_WRITE_IOPS", "1000")),
}


class HealthChecker:
    """Pulls CloudWatch metrics and evaluates DB health against thresholds."""

    METRICS = [
        "CPUUtilization",
        "FreeableMemory",
        "FreeStorageSpace",
        "DatabaseConnections",
        "ReplicaLag",
        "ReadIOPS",
        "WriteIOPS",
        "NetworkReceiveThroughput",
        "NetworkTransmitThroughput",
        "DiskQueueDepth",
    ]

    def __init__(self):
        self.cw = get_cloudwatch_client()
        self.rds = get_rds_client()

    # ── CloudWatch Metric Fetch ───────────────────────────────────────────────
    def _fetch_metric(self, metric_name: str, period: int = 300) -> float | None:
        """Fetch the latest average value of a CloudWatch metric."""
        end = datetime.now(timezone.utc)
        start = end - timedelta(seconds=period * 2)

        resp = self.cw.get_metric_statistics(
            Namespace="AWS/RDS",
            MetricName=metric_name,
            Dimensions=[{"Name": "DBInstanceIdentifier", "Value": DB_INSTANCE_ID}],
            StartTime=start,
            EndTime=end,
            Period=period,
            Statistics=["Average"],
        )
        datapoints = sorted(resp.get("Datapoints", []), key=lambda d: d["Timestamp"])
        if not datapoints:
            return None
        return datapoints[-1]["Average"]

    def fetch_all_metrics(self) -> dict:
        """Fetch all monitored metrics and normalize units."""
        raw = {}
        for metric in self.METRICS:
            value = self._fetch_metric(metric)
            raw[metric] = value

        return {
            "cpu_utilization_pct": raw.get("CPUUtilization"),
            "freeable_memory_mb": (raw["FreeableMemory"] / 1024 / 1024) if raw.get("FreeableMemory") else None,
            "free_storage_gb": (raw["FreeStorageSpace"] / 1024 / 1024 / 1024) if raw.get("FreeStorageSpace") else None,
            "db_connections": raw.get("DatabaseConnections"),
            "replica_lag_sec": raw.get("ReplicaLag"),
            "read_iops": raw.get("ReadIOPS"),
            "write_iops": raw.get("WriteIOPS"),
            "network_in_mbps": (raw["NetworkReceiveThroughput"] / 1024 / 1024) if raw.get("NetworkReceiveThroughput") else None,
            "network_out_mbps": (raw["NetworkTransmitThroughput"] / 1024 / 1024) if raw.get("NetworkTransmitThroughput") else None,
            "disk_queue_depth": raw.get("DiskQueueDepth"),
        }

    # ── RDS Instance Status ───────────────────────────────────────────────────
    def get_instance_status(self) -> dict:
        """Get basic RDS instance info."""
        resp = self.rds.describe_db_instances(DBInstanceIdentifier=DB_INSTANCE_ID)
        inst = resp["DBInstances"][0]
        return {
            "status": inst["DBInstanceStatus"],
            "engine": inst["Engine"],
            "engine_version": inst["EngineVersion"],
            "multi_az": inst["MultiAZ"],
            "instance_class": inst["DBInstanceClass"],
            "publicly_accessible": inst["PubliclyAccessible"],
            "backup_retention_days": inst["BackupRetentionPeriod"],
            "storage_encrypted": inst["StorageEncrypted"],
        }

    # ── Threshold Evaluation ──────────────────────────────────────────────────
    def evaluate(self, metrics: dict) -> list[dict]:
        """Return a list of threshold violations."""
        violations = []

        checks = [
            ("cpu_utilization_pct", "cpu_utilization", ">=", "%"),
            ("freeable_memory_mb", "freeable_memory_mb", "<=", "MB"),
            ("free_storage_gb", "free_storage_gb", "<=", "GB"),
            ("db_connections", "db_connections", ">=", "connections"),
            ("replica_lag_sec", "replica_lag_sec", ">=", "seconds"),
            ("read_iops", "read_iops", ">=", "IOPS"),
            ("write_iops", "write_iops", ">=", "IOPS"),
        ]

        for metric_key, threshold_key, operator, unit in checks:
            value = metrics.get(metric_key)
            threshold = THRESHOLDS.get(threshold_key)
            if value is None or threshold is None:
                continue

            breached = (value >= threshold) if operator == ">=" else (value <= threshold)
            if breached:
                violations.append({
                    "metric": metric_key,
                    "value": round(value, 2),
                    "threshold": threshold,
                    "unit": unit,
                    "severity": "CRITICAL" if (
                        (operator == ">=" and value >= threshold * 1.2) or
                        (operator == "<=" and value <= threshold * 0.5)
                    ) else "WARNING",
                })

        return violations

    # ── Main Entrypoint ───────────────────────────────────────────────────────
    def run(self) -> dict:
        """Run a complete health check and return structured results."""
        timestamp = datetime.now(timezone.utc).isoformat()
        logger.info(f"Running health check for {DB_INSTANCE_ID}")

        instance_status = self.get_instance_status()
        metrics = self.fetch_all_metrics()
        violations = self.evaluate(metrics)

        overall = "HEALTHY"
        if any(v["severity"] == "CRITICAL" for v in violations):
            overall = "CRITICAL"
        elif violations:
            overall = "DEGRADED"

        result = {
            "timestamp": timestamp,
            "db_instance": DB_INSTANCE_ID,
            "overall_status": overall,
            "instance_info": instance_status,
            "metrics": metrics,
            "violations": violations,
        }

        if violations:
            logger.warning(f"Health check {overall}: {len(violations)} violation(s) detected")
            for v in violations:
                logger.warning(f"  [{v['severity']}] {v['metric']}: {v['value']} {v['unit']} (threshold: {v['threshold']})")
        else:
            logger.info("Health check HEALTHY ✓ — No violations detected")

        return result
