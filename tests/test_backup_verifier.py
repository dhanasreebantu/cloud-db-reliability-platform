"""
tests/test_backup_verifier.py
Unit tests for the BackupVerifier module.
"""

import pytest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock, call
from src.backup.backup_verifier import BackupVerifier


@pytest.fixture
def mock_rds():
    with patch("src.backup.backup_verifier.get_rds_client") as m:
        yield m.return_value


@pytest.fixture
def mock_s3():
    with patch("src.backup.backup_verifier.get_s3_client") as m:
        yield m.return_value


@pytest.fixture
def verifier(mock_rds, mock_s3):
    return BackupVerifier()


# ── Snapshot Discovery ─────────────────────────────────────────────────────────

class TestGetLatestSnapshot:
    def test_returns_most_recent_snapshot(self, verifier, mock_rds):
        mock_rds.describe_db_snapshots.return_value = {
            "DBSnapshots": [
                {"DBSnapshotIdentifier": "snap-old", "SnapshotCreateTime": datetime(2024, 1, 1, tzinfo=timezone.utc), "Status": "available"},
                {"DBSnapshotIdentifier": "snap-new", "SnapshotCreateTime": datetime(2024, 1, 10, tzinfo=timezone.utc), "Status": "available"},
            ]
        }
        snapshot = verifier.get_latest_snapshot()
        assert snapshot["DBSnapshotIdentifier"] == "snap-new"

    def test_returns_none_when_no_snapshots(self, verifier, mock_rds):
        mock_rds.describe_db_snapshots.return_value = {"DBSnapshots": []}
        result = verifier.get_latest_snapshot()
        assert result is None


# ── Restore ────────────────────────────────────────────────────────────────────

class TestRestoreSnapshot:
    def test_calls_restore_api(self, verifier, mock_rds):
        with patch.object(verifier, "_wait_for_instance"):
            mock_rds.restore_db_instance_from_db_snapshot.return_value = {}
            result = verifier.restore_snapshot("snap-123")
            assert result is True
            mock_rds.restore_db_instance_from_db_snapshot.assert_called_once()

    def test_returns_false_on_api_error(self, verifier, mock_rds):
        mock_rds.restore_db_instance_from_db_snapshot.side_effect = Exception("Restore failed")
        result = verifier.restore_snapshot("snap-123")
        assert result is False


# ── Validation ─────────────────────────────────────────────────────────────────

class TestValidateInstance:
    def test_returns_instance_details(self, verifier, mock_rds):
        mock_rds.describe_db_instances.return_value = {
            "DBInstances": [{
                "DBInstanceStatus": "available",
                "Endpoint": {"Address": "verify-restore-temp.xxxx.rds.amazonaws.com"},
                "Engine": "postgres",
                "EngineVersion": "15.3",
                "AllocatedStorage": 100,
            }]
        }
        details = verifier.validate_instance()
        assert details["status"] == "available"
        assert details["engine"] == "postgres"
        assert details["storage_gb"] == 100


# ── Cleanup ────────────────────────────────────────────────────────────────────

class TestCleanup:
    def test_deletes_temp_instance(self, verifier, mock_rds):
        verifier.cleanup_temp_instance()
        mock_rds.delete_db_instance.assert_called_once_with(
            DBInstanceIdentifier="verify-restore-temp",
            SkipFinalSnapshot=True,
            DeleteAutomatedBackups=True,
        )

    def test_handles_deletion_error_gracefully(self, verifier, mock_rds):
        mock_rds.delete_db_instance.side_effect = Exception("Not found")
        # Should not raise
        verifier.cleanup_temp_instance()


# ── Full Run ───────────────────────────────────────────────────────────────────

class TestRun:
    def test_failed_when_no_snapshots(self, verifier, mock_rds, mock_s3):
        mock_rds.describe_db_snapshots.return_value = {"DBSnapshots": []}
        mock_s3.put_object.return_value = {}
        result = verifier.run()
        assert result["status"] == "FAILED"
        assert "No snapshots found" in result["errors"]

    def test_passed_on_successful_verification(self, verifier, mock_rds, mock_s3):
        mock_rds.describe_db_snapshots.return_value = {
            "DBSnapshots": [{
                "DBSnapshotIdentifier": "snap-latest",
                "SnapshotCreateTime": datetime(2024, 1, 10, tzinfo=timezone.utc),
                "Status": "available",
                "AllocatedStorage": 100,
            }]
        }
        mock_s3.put_object.return_value = {}

        with patch.object(verifier, "restore_snapshot", return_value=True), \
             patch.object(verifier, "validate_instance", return_value={"status": "available", "endpoint": "host", "engine": "postgres", "engine_version": "15", "storage_gb": 100}), \
             patch.object(verifier, "cleanup_temp_instance"):
            result = verifier.run()

        assert result["status"] == "PASSED"
        assert result["snapshot"]["id"] == "snap-latest"
