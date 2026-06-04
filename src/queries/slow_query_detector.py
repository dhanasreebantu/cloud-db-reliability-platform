"""
queries/slow_query_detector.py
Parses RDS slow query logs from CloudWatch Logs.
Detects queries exceeding the configured threshold and reports them.
"""

import os
import re
import json
import time
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from src.utils.aws_clients import get_cloudwatch_logs_client, get_s3_client, get_logger

logger = get_logger(__name__)

DB_INSTANCE_ID = os.environ.get("DB_INSTANCE_ID", "my-rds-instance")
SLOW_QUERY_THRESHOLD = float(os.getenv("SLOW_QUERY_THRESHOLD", "2.0"))   # seconds
LOG_LOOKBACK_MINUTES = int(os.getenv("LOG_LOOKBACK_MINUTES", "15"))
S3_BUCKET = os.environ.get("S3_BUCKET", "db-reliability-reports")
MAX_QUERIES = int(os.getenv("MAX_SLOW_QUERIES", "100"))

# Regex patterns for PostgreSQL and MySQL slow query logs
PATTERNS = {
    "postgresql": re.compile(
        r"duration: (?P<duration>[\d.]+) ms\s+(?:statement|execute [^:]+):\s+(?P<query>.+)",
        re.DOTALL,
    ),
    "mysql": re.compile(
        r"# Query_time: (?P<duration>[\d.]+)\s+Lock_time: [\d.]+\s+Rows_sent: \d+\s+Rows_examined: \d+\n(?P<query>[\s\S]+?)(?=\n#|\Z)",
    ),
}


class SlowQueryDetector:
    """Detects and analyzes slow queries from RDS CloudWatch Logs."""

    def __init__(self, engine: str = "postgresql"):
        self.logs = get_cloudwatch_logs_client()
        self.s3 = get_s3_client()
        self.engine = engine
        self.pattern = PATTERNS.get(engine, PATTERNS["postgresql"])

    # ── Log Group Discovery ───────────────────────────────────────────────────
    def _get_log_group(self) -> str:
        """Construct the CloudWatch log group name for the RDS instance."""
        if self.engine == "postgresql":
            return f"/aws/rds/instance/{DB_INSTANCE_ID}/postgresql"
        return f"/aws/rds/instance/{DB_INSTANCE_ID}/slowquery"

    # ── Fetch Log Events ──────────────────────────────────────────────────────
    def fetch_log_events(self) -> list[str]:
        """Retrieve recent log events from CloudWatch Logs."""
        log_group = self._get_log_group()
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - (LOG_LOOKBACK_MINUTES * 60 * 1000)

        events = []
        try:
            paginator = self.logs.get_paginator("filter_log_events")
            pages = paginator.paginate(
                logGroupName=log_group,
                startTime=start_ms,
                endTime=end_ms,
            )
            for page in pages:
                for event in page.get("events", []):
                    events.append(event["message"])
        except self.logs.exceptions.ResourceNotFoundException:
            logger.warning(f"Log group not found: {log_group}")
        except Exception as e:
            logger.error(f"Error fetching logs: {e}")

        logger.info(f"Fetched {len(events)} log events from {log_group}")
        return events

    # ── Parse Slow Queries ────────────────────────────────────────────────────
    def parse_slow_queries(self, log_lines: list[str]) -> list[dict]:
        """Extract slow queries that exceed the threshold."""
        slow_queries = []
        full_text = "\n".join(log_lines)

        for match in self.pattern.finditer(full_text):
            duration_raw = float(match.group("duration"))
            # PostgreSQL logs in ms, MySQL in seconds
            duration_sec = duration_raw / 1000 if self.engine == "postgresql" else duration_raw

            if duration_sec >= SLOW_QUERY_THRESHOLD:
                query_text = match.group("query").strip()
                slow_queries.append({
                    "duration_sec": round(duration_sec, 3),
                    "query": query_text[:500],  # truncate very long queries
                    "query_type": self._classify_query(query_text),
                    "normalized": self._normalize_query(query_text),
                })

        # Sort by duration descending, cap at MAX_QUERIES
        slow_queries.sort(key=lambda q: q["duration_sec"], reverse=True)
        return slow_queries[:MAX_QUERIES]

    # ── Query Classification ──────────────────────────────────────────────────
    def _classify_query(self, query: str) -> str:
        q = query.strip().upper()
        for qtype in ("SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "EXPLAIN"):
            if q.startswith(qtype):
                return qtype
        return "OTHER"

    def _normalize_query(self, query: str) -> str:
        """Replace literals with placeholders for grouping duplicate patterns."""
        normalized = re.sub(r"'[^']*'", "?", query)
        normalized = re.sub(r"\b\d+\b", "?", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        return normalized[:200]

    # ── Aggregation ───────────────────────────────────────────────────────────
    def aggregate(self, slow_queries: list[dict]) -> dict:
        """Group queries by normalized pattern and compute stats."""
        groups = defaultdict(list)
        for q in slow_queries:
            groups[q["normalized"]].append(q["duration_sec"])

        summary = []
        for pattern, durations in groups.items():
            summary.append({
                "pattern": pattern,
                "count": len(durations),
                "max_duration_sec": round(max(durations), 3),
                "avg_duration_sec": round(sum(durations) / len(durations), 3),
                "total_duration_sec": round(sum(durations), 3),
            })
        summary.sort(key=lambda x: x["total_duration_sec"], reverse=True)
        return {
            "total_slow_queries": len(slow_queries),
            "unique_patterns": len(summary),
            "top_patterns": summary[:10],
        }

    # ── Upload to S3 ──────────────────────────────────────────────────────────
    def upload_report(self, report: dict):
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        key = f"slow-queries/{DB_INSTANCE_ID}/{ts}.json"
        self.s3.put_object(
            Bucket=S3_BUCKET,
            Key=key,
            Body=json.dumps(report, indent=2),
            ContentType="application/json",
        )
        logger.info(f"Slow query report uploaded to s3://{S3_BUCKET}/{key}")

    # ── Main Entrypoint ───────────────────────────────────────────────────────
    def run(self) -> dict:
        """Full slow query detection pipeline."""
        logger.info(f"Running slow query detection (threshold: {SLOW_QUERY_THRESHOLD}s)")

        log_events = self.fetch_log_events()
        slow_queries = self.parse_slow_queries(log_events)
        aggregation = self.aggregate(slow_queries)

        report = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "db_instance": DB_INSTANCE_ID,
            "engine": self.engine,
            "lookback_minutes": LOG_LOOKBACK_MINUTES,
            "threshold_sec": SLOW_QUERY_THRESHOLD,
            "aggregation": aggregation,
            "slow_queries": slow_queries,
        }

        logger.info(
            f"Slow query detection complete: "
            f"{aggregation['total_slow_queries']} slow queries, "
            f"{aggregation['unique_patterns']} unique patterns"
        )

        self.upload_report(report)
        return report
