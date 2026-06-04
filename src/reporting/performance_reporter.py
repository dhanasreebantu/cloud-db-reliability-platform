"""
reporting/performance_reporter.py
Generates an HTML performance report from collected metrics and uploads it to S3.
"""

import os
import json
from datetime import datetime, timedelta, timezone
from jinja2 import Template
from src.utils.aws_clients import get_cloudwatch_client, get_s3_client, get_logger

logger = get_logger(__name__)

DB_INSTANCE_ID = os.environ.get("DB_INSTANCE_ID", "my-rds-instance")
S3_BUCKET = os.environ.get("S3_BUCKET", "db-reliability-reports")
REPORT_DAYS = int(os.getenv("REPORT_DAYS", "7"))

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>DB Reliability Report — {{ db_instance }}</title>
<style>
  :root {
    --bg: #0f1117; --surface: #1a1d2e; --border: #2a2d3e;
    --accent: #4f8ef7; --green: #34d399; --yellow: #fbbf24; --red: #f87171;
    --text: #e2e8f0; --muted: #94a3b8;
  }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { background: var(--bg); color: var(--text); font-family: 'Segoe UI', system-ui, sans-serif; padding: 2rem; }
  h1 { font-size: 1.8rem; color: var(--accent); margin-bottom: 0.25rem; }
  .subtitle { color: var(--muted); margin-bottom: 2rem; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 1rem; margin-bottom: 2rem; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1.25rem; }
  .card-label { color: var(--muted); font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.08em; }
  .card-value { font-size: 1.75rem; font-weight: 700; margin-top: 0.25rem; }
  .card-value.ok { color: var(--green); }
  .card-value.warn { color: var(--yellow); }
  .card-value.crit { color: var(--red); }
  table { width: 100%; border-collapse: collapse; margin-top: 1rem; }
  th { color: var(--muted); font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.08em; padding: 0.75rem; text-align: left; border-bottom: 1px solid var(--border); }
  td { padding: 0.75rem; border-bottom: 1px solid var(--border); font-size: 0.875rem; }
  tr:hover td { background: rgba(79,142,247,0.05); }
  .badge { display: inline-block; padding: 0.15rem 0.6rem; border-radius: 9999px; font-size: 0.75rem; font-weight: 600; }
  .badge-green { background: rgba(52,211,153,0.15); color: var(--green); }
  .badge-yellow { background: rgba(251,191,36,0.15); color: var(--yellow); }
  .badge-red { background: rgba(248,113,113,0.15); color: var(--red); }
  section { margin-bottom: 2.5rem; }
  h2 { font-size: 1.1rem; color: var(--text); margin-bottom: 0.75rem; padding-bottom: 0.5rem; border-bottom: 1px solid var(--border); }
  .footer { color: var(--muted); font-size: 0.75rem; margin-top: 3rem; }
</style>
</head>
<body>
<h1>☁️ Cloud DB Reliability Report</h1>
<p class="subtitle">Instance: <strong>{{ db_instance }}</strong> &nbsp;|&nbsp; Period: {{ period_start }} → {{ period_end }} &nbsp;|&nbsp; Generated: {{ generated_at }}</p>

<section>
  <h2>📊 Key Metrics (7-day averages)</h2>
  <div class="grid">
    {% for m in summary_metrics %}
    <div class="card">
      <div class="card-label">{{ m.label }}</div>
      <div class="card-value {{ m.status }}">{{ m.value }}</div>
      <div style="color: var(--muted); font-size:0.75rem; margin-top:0.25rem;">{{ m.unit }}</div>
    </div>
    {% endfor %}
  </div>
</section>

<section>
  <h2>🐢 Top Slow Queries</h2>
  <table>
    <thead><tr><th>#</th><th>Duration (s)</th><th>Type</th><th>Query Pattern</th></tr></thead>
    <tbody>
    {% for q in slow_queries %}
    <tr>
      <td>{{ loop.index }}</td>
      <td><strong>{{ q.max_duration_sec }}</strong></td>
      <td><span class="badge badge-yellow">{{ q.query_type }}</span></td>
      <td style="font-family: monospace; font-size: 0.8rem; color: var(--muted);">{{ q.pattern[:120] }}…</td>
    </tr>
    {% endfor %}
    {% if not slow_queries %}
    <tr><td colspan="4" style="text-align:center; color: var(--muted);">No slow queries detected ✓</td></tr>
    {% endif %}
    </tbody>
  </table>
</section>

<section>
  <h2>💾 Backup Verification History</h2>
  <table>
    <thead><tr><th>Date</th><th>Snapshot</th><th>Status</th><th>Size</th></tr></thead>
    <tbody>
    {% for b in backup_history %}
    <tr>
      <td>{{ b.date }}</td>
      <td style="font-size:0.8rem; color: var(--muted);">{{ b.snapshot_id }}</td>
      <td><span class="badge {{ 'badge-green' if b.status == 'PASSED' else 'badge-red' }}">{{ b.status }}</span></td>
      <td>{{ b.size_gb }} GB</td>
    </tr>
    {% endfor %}
    </tbody>
  </table>
</section>

<section>
  <h2>🚨 Recent Alerts</h2>
  <table>
    <thead><tr><th>Time</th><th>Metric</th><th>Value</th><th>Severity</th></tr></thead>
    <tbody>
    {% for a in alerts %}
    <tr>
      <td>{{ a.timestamp }}</td>
      <td>{{ a.metric }}</td>
      <td>{{ a.value }} {{ a.unit }}</td>
      <td><span class="badge {{ 'badge-red' if a.severity == 'CRITICAL' else 'badge-yellow' }}">{{ a.severity }}</span></td>
    </tr>
    {% endfor %}
    {% if not alerts %}
    <tr><td colspan="4" style="text-align:center; color: var(--muted);">No alerts in this period ✓</td></tr>
    {% endif %}
    </tbody>
  </table>
</section>

<div class="footer">Generated by Cloud DB Reliability Platform &nbsp;|&nbsp; {{ generated_at }}</div>
</body>
</html>
"""


class PerformanceReporter:
    """Builds and uploads HTML performance reports to S3."""

    def __init__(self):
        self.cw = get_cloudwatch_client()
        self.s3 = get_s3_client()

    def _fetch_average(self, metric: str, days: int = REPORT_DAYS) -> float | None:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        resp = self.cw.get_metric_statistics(
            Namespace="AWS/RDS",
            MetricName=metric,
            Dimensions=[{"Name": "DBInstanceIdentifier", "Value": DB_INSTANCE_ID}],
            StartTime=start,
            EndTime=end,
            Period=86400,
            Statistics=["Average"],
        )
        points = resp.get("Datapoints", [])
        if not points:
            return None
        return sum(p["Average"] for p in points) / len(points)

    def _status(self, value, low=None, high=None):
        if value is None:
            return "ok"
        if high and value >= high:
            return "crit"
        if low and value <= low:
            return "crit"
        if high and value >= high * 0.8:
            return "warn"
        return "ok"

    def collect_summary_metrics(self) -> list[dict]:
        cpu = self._fetch_average("CPUUtilization")
        mem_bytes = self._fetch_average("FreeableMemory")
        mem_mb = (mem_bytes / 1024 / 1024) if mem_bytes else None
        stor_bytes = self._fetch_average("FreeStorageSpace")
        stor_gb = (stor_bytes / 1024 / 1024 / 1024) if stor_bytes else None
        conns = self._fetch_average("DatabaseConnections")
        lag = self._fetch_average("ReplicaLag")

        return [
            {"label": "Avg CPU", "value": f"{cpu:.1f}" if cpu else "N/A", "unit": "%", "status": self._status(cpu, high=80)},
            {"label": "Free Memory", "value": f"{mem_mb:.0f}" if mem_mb else "N/A", "unit": "MB", "status": self._status(mem_mb, low=256)},
            {"label": "Free Storage", "value": f"{stor_gb:.1f}" if stor_gb else "N/A", "unit": "GB", "status": self._status(stor_gb, low=10)},
            {"label": "Connections", "value": f"{conns:.0f}" if conns else "N/A", "unit": "active", "status": self._status(conns, high=100)},
            {"label": "Replica Lag", "value": f"{lag:.1f}" if lag else "N/A", "unit": "seconds", "status": self._status(lag, high=30)},
        ]

    def load_s3_json_files(self, prefix: str) -> list[dict]:
        """Load JSON files from an S3 prefix for history."""
        try:
            resp = self.s3.list_objects_v2(Bucket=S3_BUCKET, Prefix=prefix, MaxKeys=20)
            items = []
            for obj in resp.get("Contents", []):
                body = self.s3.get_object(Bucket=S3_BUCKET, Key=obj["Key"])["Body"].read()
                items.append(json.loads(body))
            return sorted(items, key=lambda x: x.get("timestamp", ""), reverse=True)
        except Exception as e:
            logger.warning(f"Could not load S3 history from {prefix}: {e}")
            return []

    def build_backup_history(self) -> list[dict]:
        records = self.load_s3_json_files(f"backup-verification/{DB_INSTANCE_ID}/")
        history = []
        for r in records[:7]:
            snap = r.get("snapshot") or {}
            history.append({
                "date": r.get("timestamp", "")[:10],
                "snapshot_id": snap.get("id", "N/A"),
                "status": r.get("status", "UNKNOWN"),
                "size_gb": snap.get("size_gb", "N/A"),
            })
        return history

    def build_alert_history(self) -> list[dict]:
        records = self.load_s3_json_files(f"alerts/{DB_INSTANCE_ID}/")
        alerts = []
        for r in records[:20]:
            for v in r.get("violations", []):
                alerts.append({
                    "timestamp": r.get("timestamp", "")[:19].replace("T", " "),
                    "metric": v.get("metric", ""),
                    "value": v.get("value", ""),
                    "unit": v.get("unit", ""),
                    "severity": v.get("severity", ""),
                })
        return alerts[:10]

    def build_slow_query_summary(self) -> list[dict]:
        records = self.load_s3_json_files(f"slow-queries/{DB_INSTANCE_ID}/")
        patterns = {}
        for r in records:
            for p in r.get("aggregation", {}).get("top_patterns", []):
                key = p["pattern"]
                if key not in patterns:
                    patterns[key] = {**p, "query_type": "SELECT"}
                else:
                    patterns[key]["count"] += p["count"]
                    patterns[key]["max_duration_sec"] = max(
                        patterns[key]["max_duration_sec"], p["max_duration_sec"]
                    )
        return sorted(patterns.values(), key=lambda x: x["max_duration_sec"], reverse=True)[:10]

    def generate_html(self, data: dict) -> str:
        return Template(HTML_TEMPLATE).render(**data)

    def upload_report(self, html: str) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        key = f"reports/{DB_INSTANCE_ID}/{ts}/performance_report.html"
        self.s3.put_object(
            Bucket=S3_BUCKET,
            Key=key,
            Body=html.encode("utf-8"),
            ContentType="text/html",
        )
        url = f"https://{S3_BUCKET}.s3.amazonaws.com/{key}"
        logger.info(f"Report uploaded: {url}")
        return url

    def run(self) -> dict:
        logger.info("Generating performance report...")
        now = datetime.now(timezone.utc)

        data = {
            "db_instance": DB_INSTANCE_ID,
            "period_start": (now - timedelta(days=REPORT_DAYS)).strftime("%Y-%m-%d"),
            "period_end": now.strftime("%Y-%m-%d"),
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "summary_metrics": self.collect_summary_metrics(),
            "backup_history": self.build_backup_history(),
            "alerts": self.build_alert_history(),
            "slow_queries": self.build_slow_query_summary(),
        }

        html = self.generate_html(data)
        report_url = self.upload_report(html)

        return {"status": "SUCCESS", "report_url": report_url, "generated_at": now.isoformat()}
