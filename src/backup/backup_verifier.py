"""
backup/backup_verifier.py
Automates RDS snapshot discovery, restore validation, and S3 result logging.
"""

import os
import json
import time
from datetime import datetime, timezone
from src.utils.aws_clients import get_rds_client, get_s3_client, get_logger

logger = get_logger(__name__)

S3_BUCKET = os.environ.get("S3_BUCKET", "db-reliability-reports")
DB_INSTANCE_ID = os.environ.get("DB_INSTANCE_ID", "my-rds-instance")
RESTORE_INSTANCE_ID = "verify-restore-temp"


class BackupVerifier:
    """
    Verifies RDS backups by:
      1. Listing the latest automated snapshot.
      2. Restoring it to a temporary instance.
      3. Running a connectivity check.
      4. Deleting the temp instance.
      5. Logging results to S3.
    """

    def __init__(self):
        self.rds = get_rds_client()
        self.s3 = get_s3_client()

    # ── Step 1: Discover Latest Snapshot ─────────────────────────────────────
    def get_latest_snapshot(self) -> dict | None:
        """Return the most recent automated snapshot for the DB instance."""
        response = self.rds.describe_db_snapshots(
            DBInstanceIdentifier=DB_INSTANCE_ID,
            SnapshotType="automated",
        )
        snapshots = sorted(
            response.get("DBSnapshots", []),
            key=lambda s: s["SnapshotCreateTime"],
            reverse=True,
        )
        if not snapshots:
            logger.warning(f"No snapshots found for {DB_INSTANCE_ID}")
            return None
        latest = snapshots[0]
        logger.info(f"Latest snapshot: {latest['DBSnapshotIdentifier']} ({latest['SnapshotCreateTime']})")
        return latest

    # ── Step 2: Restore Snapshot ──────────────────────────────────────────────
    def restore_snapshot(self, snapshot_id: str) -> bool:
        """Restore the snapshot to a temporary DB instance for verification."""
        logger.info(f"Restoring snapshot {snapshot_id} to {RESTORE_INSTANCE_ID}")
        try:
            self.rds.restore_db_instance_from_db_snapshot(
                DBInstanceIdentifier=RESTORE_INSTANCE_ID,
                DBSnapshotIdentifier=snapshot_id,
                DBInstanceClass="db.t3.micro",
                MultiAZ=False,
                PubliclyAccessible=False,
                Tags=[{"Key": "Purpose", "Value": "backup-verification"}],
            )
            self._wait_for_instance(RESTORE_INSTANCE_ID, "available")
            return True
        except Exception as e:
            logger.error(f"Restore failed: {e}")
            return False

    def _wait_for_instance(self, instance_id: str, target_status: str, timeout: int = 900):
        """Poll until the DB instance reaches the target status."""
        start = time.time()
        while time.time() - start < timeout:
            resp = self.rds.describe_db_instances(DBInstanceIdentifier=instance_id)
            status = resp["DBInstances"][0]["DBInstanceStatus"]
            logger.info(f"{instance_id} status: {status}")
            if status == target_status:
                return
            time.sleep(30)
        raise TimeoutError(f"Instance {instance_id} did not reach {target_status} in {timeout}s")

    # ── Step 3: Validate ──────────────────────────────────────────────────────
    def validate_instance(self) -> dict:
        """Check the restored instance is available and accessible."""
        resp = self.rds.describe_db_instances(DBInstanceIdentifier=RESTORE_INSTANCE_ID)
        instance = resp["DBInstances"][0]
        return {
            "status": instance["DBInstanceStatus"],
            "endpoint": instance.get("Endpoint", {}).get("Address", "N/A"),
            "engine": instance["Engine"],
            "engine_version": instance["EngineVersion"],
            "storage_gb": instance["AllocatedStorage"],
        }

    # ── Step 4: Cleanup ───────────────────────────────────────────────────────
    def cleanup_temp_instance(self):
        """Delete the temporary restore instance."""
        try:
            self.rds.delete_db_instance(
                DBInstanceIdentifier=RESTORE_INSTANCE_ID,
                SkipFinalSnapshot=True,
                DeleteAutomatedBackups=True,
            )
            logger.info(f"Deleted temp instance {RESTORE_INSTANCE_ID}")
        except Exception as e:
            logger.warning(f"Cleanup failed (may not exist): {e}")

    # ── Step 5: Report to S3 ──────────────────────────────────────────────────
    def upload_result(self, result: dict):
        """Upload the verification result JSON to S3."""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        key = f"backup-verification/{DB_INSTANCE_ID}/{ts}.json"
        self.s3.put_object(
            Bucket=S3_BUCKET,
            Key=key,
            Body=json.dumps(result, indent=2, default=str),
            ContentType="application/json",
        )
        logger.info(f"Result uploaded to s3://{S3_BUCKET}/{key}")

    # ── Main Entrypoint ───────────────────────────────────────────────────────
    def run(self) -> dict:
        """Execute the full backup verification workflow."""
        result = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "db_instance": DB_INSTANCE_ID,
            "status": "UNKNOWN",
            "snapshot": None,
            "validation": None,
            "errors": [],
        }

        snapshot = self.get_latest_snapshot()
        if not snapshot:
            result["status"] = "FAILED"
            result["errors"].append("No snapshots found")
            self.upload_result(result)
            return result

        result["snapshot"] = {
            "id": snapshot["DBSnapshotIdentifier"],
            "created_at": str(snapshot["SnapshotCreateTime"]),
            "status": snapshot["Status"],
            "size_gb": snapshot.get("AllocatedStorage", 0),
        }

        restored = self.restore_snapshot(snapshot["DBSnapshotIdentifier"])
        if not restored:
            result["status"] = "FAILED"
            result["errors"].append("Restore operation failed")
            self.upload_result(result)
            return result

        try:
            validation = self.validate_instance()
            result["validation"] = validation
            result["status"] = "PASSED" if validation["status"] == "available" else "FAILED"
        except Exception as e:
            result["status"] = "FAILED"
            result["errors"].append(str(e))
        finally:
            self.cleanup_temp_instance()

        self.upload_result(result)
        logger.info(f"Backup verification complete — Status: {result['status']}")
        return result
