"""
lambda/handlers.py
AWS Lambda function handlers — one per feature.
Each handler is registered in template.yaml and triggered by EventBridge or SNS.
"""

import json
import os
import sys

# Ensure src is importable within Lambda
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.health.health_checker import HealthChecker
from src.backup.backup_verifier import BackupVerifier
from src.queries.slow_query_detector import SlowQueryDetector
from src.reporting.performance_reporter import PerformanceReporter
from src.alerting.alert_manager import AlertManager
from src.utils.aws_clients import get_logger

logger = get_logger("lambda.handlers")


def _response(status_code: int, body: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=str),
    }


# ── Health Check Handler ───────────────────────────────────────────────────────
def health_check_handler(event, context):
    """
    Triggered every 5 minutes by EventBridge.
    Runs a full DB health check and logs violations.
    """
    logger.info("Lambda: health_check_handler invoked")
    try:
        checker = HealthChecker()
        result = checker.run()
        status = 200 if result["overall_status"] == "HEALTHY" else 207
        return _response(status, result)
    except Exception as e:
        logger.error(f"health_check_handler error: {e}", exc_info=True)
        return _response(500, {"error": str(e)})


# ── Backup Verifier Handler ────────────────────────────────────────────────────
def backup_verifier_handler(event, context):
    """
    Triggered daily at 02:00 UTC by EventBridge.
    Verifies the latest RDS snapshot by restoring it.
    """
    logger.info("Lambda: backup_verifier_handler invoked")
    try:
        verifier = BackupVerifier()
        result = verifier.run()
        status = 200 if result["status"] == "PASSED" else 500
        return _response(status, result)
    except Exception as e:
        logger.error(f"backup_verifier_handler error: {e}", exc_info=True)
        return _response(500, {"error": str(e)})


# ── Slow Query Detector Handler ────────────────────────────────────────────────
def slow_query_detector_handler(event, context):
    """
    Triggered every 15 minutes by EventBridge.
    Parses CloudWatch slow query logs and flags problematic queries.
    """
    logger.info("Lambda: slow_query_detector_handler invoked")
    try:
        engine = os.getenv("DB_ENGINE", "postgresql")
        detector = SlowQueryDetector(engine=engine)
        result = detector.run()
        return _response(200, result)
    except Exception as e:
        logger.error(f"slow_query_detector_handler error: {e}", exc_info=True)
        return _response(500, {"error": str(e)})


# ── Performance Reporter Handler ───────────────────────────────────────────────
def performance_reporter_handler(event, context):
    """
    Triggered weekly (Sunday 00:00 UTC) by EventBridge.
    Generates an HTML performance report and uploads it to S3.
    """
    logger.info("Lambda: performance_reporter_handler invoked")
    try:
        reporter = PerformanceReporter()
        result = reporter.run()
        return _response(200, result)
    except Exception as e:
        logger.error(f"performance_reporter_handler error: {e}", exc_info=True)
        return _response(500, {"error": str(e)})


# ── Alert Manager Handler ──────────────────────────────────────────────────────
def alert_manager_handler(event, context):
    """
    Triggered by SNS when a CloudWatch alarm fires.
    Dispatches notifications and logs alert details to S3.
    """
    logger.info("Lambda: alert_manager_handler invoked")
    try:
        manager = AlertManager()
        result = manager.handle_alarm_event(event)
        return _response(200, result)
    except Exception as e:
        logger.error(f"alert_manager_handler error: {e}", exc_info=True)
        return _response(500, {"error": str(e)})


# ── Alarm Provisioner Handler ──────────────────────────────────────────────────
def alarm_provisioner_handler(event, context):
    """
    One-time or on-deploy handler to create/update all CloudWatch alarms.
    """
    logger.info("Lambda: alarm_provisioner_handler invoked")
    try:
        manager = AlertManager()
        result = manager.run()
        return _response(200, result)
    except Exception as e:
        logger.error(f"alarm_provisioner_handler error: {e}", exc_info=True)
        return _response(500, {"error": str(e)})
