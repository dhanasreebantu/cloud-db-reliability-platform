"""
alerting/alert_manager.py
Manages CloudWatch alarms and SNS notifications.
Creates/updates alarms, handles incoming CloudWatch alarm events,
and dispatches notifications via SNS (email + Slack webhook).
"""

import os
import json
import time
import requests
from datetime import datetime, timezone
from src.utils.aws_clients import (
    get_cloudwatch_client, get_sns_client, get_s3_client, get_logger
)

logger = get_logger(__name__)

DB_INSTANCE_ID = os.environ.get("DB_INSTANCE_ID", "my-rds-instance")
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")
S3_BUCKET = os.environ.get("S3_BUCKET", "db-reliability-reports")
ALARM_PREFIX = f"DBReliability-{DB_INSTANCE_ID}"

# Alarm definitions: (metric_name, threshold, comparison, period_sec, eval_periods, statistic, description)
ALARM_CONFIGS = [
    {
        "name": f"{ALARM_PREFIX}-HighCPU",
        "metric": "CPUUtilization",
        "threshold": float(os.getenv("ALARM_CPU_THRESHOLD", "80")),
        "comparison": "GreaterThanOrEqualToThreshold",
        "period": 300, "eval_periods": 3, "statistic": "Average",
        "description": "CPU utilization is high",
        "severity": "WARNING",
    },
    {
        "name": f"{ALARM_PREFIX}-CriticalCPU",
        "metric": "CPUUtilization",
        "threshold": float(os.getenv("ALARM_CPU_CRITICAL", "95")),
        "comparison": "GreaterThanOrEqualToThreshold",
        "period": 300, "eval_periods": 2, "statistic": "Average",
        "description": "CPU utilization is critically high",
        "severity": "CRITICAL",
    },
    {
        "name": f"{ALARM_PREFIX}-LowMemory",
        "metric": "FreeableMemory",
        "threshold": float(os.getenv("ALARM_MEMORY_THRESHOLD", "268435456")),  # 256 MB in bytes
        "comparison": "LessThanOrEqualToThreshold",
        "period": 300, "eval_periods": 3, "statistic": "Average",
        "description": "Freeable memory is critically low",
        "severity": "CRITICAL",
    },
    {
        "name": f"{ALARM_PREFIX}-LowStorage",
        "metric": "FreeStorageSpace",
        "threshold": float(os.getenv("ALARM_STORAGE_THRESHOLD", "10737418240")),  # 10 GB in bytes
        "comparison": "LessThanOrEqualToThreshold",
        "period": 300, "eval_periods": 2, "statistic": "Average",
        "description": "Free storage space is critically low",
        "severity": "CRITICAL",
    },
    {
        "name": f"{ALARM_PREFIX}-HighConnections",
        "metric": "DatabaseConnections",
        "threshold": float(os.getenv("ALARM_CONNECTIONS_THRESHOLD", "100")),
        "comparison": "GreaterThanOrEqualToThreshold",
        "period": 300, "eval_periods": 3, "statistic": "Average",
        "description": "Database connections are high",
        "severity": "WARNING",
    },
    {
        "name": f"{ALARM_PREFIX}-ReplicaLag",
        "metric": "ReplicaLag",
        "threshold": float(os.getenv("ALARM_LAG_THRESHOLD", "30")),
        "comparison": "GreaterThanOrEqualToThreshold",
        "period": 60, "eval_periods": 5, "statistic": "Average",
        "description": "Replication lag is high",
        "severity": "WARNING",
    },
]


class AlertManager:
    """Manages CloudWatch alarms and multi-channel alerting."""

    def __init__(self):
        self.cw = get_cloudwatch_client()
        self.sns = get_sns_client()
        self.s3 = get_s3_client()

    # ── Create/Update CloudWatch Alarms ───────────────────────────────────────
    def provision_alarms(self) -> list[str]:
        """Create or update all defined CloudWatch alarms for the DB instance."""
        created = []
        for cfg in ALARM_CONFIGS:
            try:
                alarm_actions = [SNS_TOPIC_ARN] if SNS_TOPIC_ARN else []
                self.cw.put_metric_alarm(
                    AlarmName=cfg["name"],
                    AlarmDescription=f"[{cfg['severity']}] {cfg['description']} — {DB_INSTANCE_ID}",
                    ActionsEnabled=True,
                    AlarmActions=alarm_actions,
                    OKActions=alarm_actions,
                    MetricName=cfg["metric"],
                    Namespace="AWS/RDS",
                    Statistic=cfg["statistic"],
                    Dimensions=[{"Name": "DBInstanceIdentifier", "Value": DB_INSTANCE_ID}],
                    Period=cfg["period"],
                    EvaluationPeriods=cfg["eval_periods"],
                    Threshold=cfg["threshold"],
                    ComparisonOperator=cfg["comparison"],
                    TreatMissingData="breaching",
                    Tags=[
                        {"Key": "Project", "Value": "db-reliability"},
                        {"Key": "DBInstance", "Value": DB_INSTANCE_ID},
                    ],
                )
                logger.info(f"Alarm provisioned: {cfg['name']}")
                created.append(cfg["name"])
            except Exception as e:
                logger.error(f"Failed to create alarm {cfg['name']}: {e}")

        return created

    # ── List Current Alarm States ─────────────────────────────────────────────
    def get_alarm_states(self) -> list[dict]:
        """Return the current state of all DB reliability alarms."""
        resp = self.cw.describe_alarms(AlarmNamePrefix=ALARM_PREFIX)
        alarms = []
        for alarm in resp.get("MetricAlarms", []):
            alarms.append({
                "name": alarm["AlarmName"],
                "state": alarm["StateValue"],
                "reason": alarm.get("StateReason", ""),
                "metric": alarm["MetricName"],
                "threshold": alarm["Threshold"],
                "updated_at": str(alarm.get("StateUpdatedTimestamp", "")),
            })
        return alarms

    # ── SNS Notification ──────────────────────────────────────────────────────
    def send_sns_notification(self, subject: str, message: str) -> bool:
        """Publish a notification to the SNS topic."""
        if not SNS_TOPIC_ARN:
            logger.warning("SNS_TOPIC_ARN not set — skipping SNS notification")
            return False
        try:
            self.sns.publish(
                TopicArn=SNS_TOPIC_ARN,
                Subject=subject[:100],
                Message=message,
            )
            logger.info(f"SNS notification sent: {subject}")
            return True
        except Exception as e:
            logger.error(f"SNS notification failed: {e}")
            return False

    # ── Slack Notification ────────────────────────────────────────────────────
    def send_slack_notification(self, event: dict) -> bool:
        """Post an alert to Slack via webhook."""
        if not SLACK_WEBHOOK_URL:
            return False

        color = "#FF4444" if event.get("severity") == "CRITICAL" else "#FFA500"
        payload = {
            "attachments": [{
                "color": color,
                "title": f"🚨 DB Alert — {DB_INSTANCE_ID}",
                "fields": [
                    {"title": "Metric", "value": event.get("metric", ""), "short": True},
                    {"title": "Severity", "value": event.get("severity", ""), "short": True},
                    {"title": "Value", "value": str(event.get("value", "")), "short": True},
                    {"title": "Description", "value": event.get("description", ""), "short": False},
                ],
                "footer": "Cloud DB Reliability Platform",
                "ts": int(time.time()),
            }]
        }

        try:
            resp = requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=5)
            resp.raise_for_status()
            logger.info("Slack notification sent")
            return True
        except Exception as e:
            logger.error(f"Slack notification failed: {e}")
            return False

    # ── Handle Incoming CloudWatch Alarm Event ────────────────────────────────
    def handle_alarm_event(self, event: dict) -> dict:
        """
        Process an incoming CloudWatch alarm state change event (from Lambda trigger).
        Parse the alarm, determine severity, and fire notifications.
        """
        try:
            sns_message = json.loads(event.get("Records", [{}])[0].get("Sns", {}).get("Message", "{}"))
        except (json.JSONDecodeError, IndexError, KeyError):
            sns_message = event

        alarm_name = sns_message.get("AlarmName", "Unknown")
        new_state = sns_message.get("NewStateValue", "UNKNOWN")
        reason = sns_message.get("NewStateReason", "")
        metric = sns_message.get("Trigger", {}).get("MetricName", "")

        # Match to known config for severity
        severity = "WARNING"
        for cfg in ALARM_CONFIGS:
            if cfg["name"] == alarm_name:
                severity = cfg["severity"]
                break

        alert_event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "alarm_name": alarm_name,
            "new_state": new_state,
            "reason": reason,
            "metric": metric,
            "severity": severity,
            "db_instance": DB_INSTANCE_ID,
        }

        if new_state == "ALARM":
            subject = f"[{severity}] DB Alert: {alarm_name}"
            message = (
                f"Instance: {DB_INSTANCE_ID}\n"
                f"Alarm: {alarm_name}\n"
                f"Metric: {metric}\n"
                f"Severity: {severity}\n"
                f"Reason: {reason}\n"
                f"Time: {alert_event['timestamp']}"
            )
            self.send_sns_notification(subject, message)
            self.send_slack_notification({**alert_event, "description": reason})

        # Log to S3
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        key = f"alerts/{DB_INSTANCE_ID}/{ts}-{alarm_name}.json"
        try:
            self.s3.put_object(
                Bucket=S3_BUCKET,
                Key=key,
                Body=json.dumps(alert_event, indent=2),
                ContentType="application/json",
            )
        except Exception as e:
            logger.warning(f"Could not save alert to S3: {e}")

        logger.info(f"Alert handled: {alarm_name} → {new_state} [{severity}]")
        return alert_event

    # ── Main Entrypoint ───────────────────────────────────────────────────────
    def run(self) -> dict:
        """Provision all alarms and return their current states."""
        logger.info("Provisioning CloudWatch alarms...")
        created = self.provision_alarms()
        states = self.get_alarm_states()
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "alarms_provisioned": created,
            "alarm_states": states,
        }
