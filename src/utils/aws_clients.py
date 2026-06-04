"""
utils/aws_clients.py
Centralized AWS client factory with retry logic and logging.
"""

import boto3
import logging
import colorlog
import os
from botocore.config import Config

# ── Logger Setup ──────────────────────────────────────────────────────────────
def get_logger(name: str) -> logging.Logger:
    handler = colorlog.StreamHandler()
    handler.setFormatter(colorlog.ColoredFormatter(
        "%(log_color)s%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        log_colors={
            "DEBUG": "cyan",
            "INFO": "green",
            "WARNING": "yellow",
            "ERROR": "red",
            "CRITICAL": "bold_red",
        }
    ))
    logger = logging.getLogger(name)
    logger.addHandler(handler)
    logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    return logger


logger = get_logger(__name__)

# ── Retry Config ──────────────────────────────────────────────────────────────
RETRY_CONFIG = Config(
    retries={"max_attempts": 3, "mode": "adaptive"}
)

REGION = os.getenv("AWS_REGION", "us-east-1")


def get_rds_client():
    """Return a configured boto3 RDS client."""
    return boto3.client("rds", region_name=REGION, config=RETRY_CONFIG)


def get_cloudwatch_client():
    """Return a configured boto3 CloudWatch client."""
    return boto3.client("cloudwatch", region_name=REGION, config=RETRY_CONFIG)


def get_cloudwatch_logs_client():
    """Return a configured boto3 CloudWatch Logs client."""
    return boto3.client("logs", region_name=REGION, config=RETRY_CONFIG)


def get_s3_client():
    """Return a configured boto3 S3 client."""
    return boto3.client("s3", region_name=REGION, config=RETRY_CONFIG)


def get_sns_client():
    """Return a configured boto3 SNS client."""
    return boto3.client("sns", region_name=REGION, config=RETRY_CONFIG)


def get_secrets_client():
    """Return a configured boto3 Secrets Manager client."""
    return boto3.client("secretsmanager", region_name=REGION, config=RETRY_CONFIG)
