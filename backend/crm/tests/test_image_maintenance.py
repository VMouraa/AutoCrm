import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from io import StringIO
from uuid import uuid4

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import F
from django.utils import timezone

from crm.models import ImageDeletionJob, ImageUploadReceipt, Store, Vehicle, VehicleImage


@pytest.fixture
def storage(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "vehicle_images": {
            "BACKEND": "crm.inventory.image_storage.PrivateFileSystemStorage",
            "OPTIONS": {"location": str(tmp_path)},
        },
    }
    return storages["vehicle_images"]


def store_object(storage):
    key = f"vehicle-images/{uuid4().hex}/{uuid4().hex}/master.jpg"
    return storage.save(key, ContentFile(b"private object"))


def run_report(command, *args):
    output = StringIO()
    call_command(command, *args, stdout=output)
    return json.loads(output.getvalue())


@pytest.mark.django_db
def test_reconciliation_reports_missing_files_and_only_queues_unprotected_orphans(storage, monkeypatch):
    store = Store.objects.create(name="Loja", slug="loja")
    vehicle = Vehicle.objects.create(store=store, brand="VW", model="Gol", year=2019, mileage=0, price=1)
    live_key, inflight_key, orphan_key, young_key, queued_key = [store_object(storage) for _ in range(5)]
    image = VehicleImage.objects.create(
        vehicle=vehicle, image=live_key, thumbnail="vehicle-images/missing/thumbnail.jpg", is_cover=True,
        width=10, height=10, byte_size=128, sha256="f" * 64,
    )
    now = timezone.now()
    ImageUploadReceipt.objects.create(
        vehicle_reference=vehicle.pk, key_digest="a" * 64, input_sha256="b" * 64,
        master_key=inflight_key, lease_until=now + timedelta(minutes=2), expires_at=now + timedelta(days=1),
    )
    ImageDeletionJob.objects.create(keys=[queued_key])
    monkeypatch.setattr(
        storage, "get_modified_time",
        lambda key: now if key == young_key else now - timedelta(days=2),
    )

    report = run_report("reconcile_vehicle_images")
    assert report["missing_image_ids"] == [str(image.pk)]
    assert report["orphan_objects"] == 1
    assert report["quota_mismatches"] == 1
    assert ImageDeletionJob.objects.count() == 1

    applied = run_report("reconcile_vehicle_images", "--apply")
    assert applied["quota_repairs"] == 1
    assert len(applied["queued_job_ids"]) == 1
    assert ImageDeletionJob.objects.get(pk=applied["queued_job_ids"][0]).keys == [orphan_key]
    assert storage.exists(orphan_key)
    assert storage.exists(live_key) and storage.exists(inflight_key) and storage.exists(young_key)
    assert VehicleImage.objects.filter(pk=image.pk).exists()
    store.refresh_from_db()
    assert store.image_bytes_used == 128
    assert store.image_usage_version == 1
    assert run_report("reconcile_vehicle_images", "--apply")["queued_job_ids"] == []


@pytest.mark.django_db
def test_quota_repair_keeps_a_concurrent_quota_update(storage, monkeypatch):
    from crm.management.commands import reconcile_vehicle_images

    store = Store.objects.create(name="Loja", slug="loja", image_bytes_used=200)
    evaluate = reconcile_vehicle_images.logical_image_usage

    def after_update(store_id):
        result = evaluate(store_id)
        Store.objects.filter(pk=store_id).update(
            image_bytes_used=300, image_usage_version=F("image_usage_version") + 1,
        )
        return result

    monkeypatch.setattr(reconcile_vehicle_images, "logical_image_usage", after_update)
    report = run_report("reconcile_vehicle_images", "--apply")
    store.refresh_from_db()
    assert store.image_bytes_used == 300
    assert store.image_usage_version == 1
    assert report["quota_repairs"] == 0
    assert report["quota_conflicts"] == 1


@pytest.mark.django_db
def test_reconciliation_respects_scan_limit_and_grace_period(storage):
    store_object(storage)
    store_object(storage)
    report = run_report("reconcile_vehicle_images", "--limit", "1")
    assert report["scan_truncated"] is True
    assert report["storage_entries_scanned"] == 1
    assert report["queued_job_ids"] == []
    with pytest.raises(CommandError, match="24"):
        run_report("reconcile_vehicle_images", "--grace-hours", "1")


@pytest.mark.django_db
def test_cleanup_retries_failed_delete_without_logging_private_key(storage, monkeypatch):
    key = store_object(storage)
    job = ImageDeletionJob.objects.create(keys=[key])
    output = StringIO()
    with monkeypatch.context() as patch:
        def fail(_key):
            raise OSError("private storage details")
        patch.setattr(storage, "delete", fail)
        with pytest.raises(CommandError, match="pendente"):
            call_command("process_image_cleanup", stdout=output)

    report = json.loads(output.getvalue())
    assert report["failed_job_ids"] == [str(job.pk)]
    assert key not in output.getvalue()
    assert storage.exists(key)
    job.refresh_from_db()
    assert job.attempts == 1 and job.completed_at is None

    report = run_report("process_image_cleanup", "--force", "--limit", "1")
    assert report["completed"] == 1
    assert not storage.exists(key)
    assert run_report("process_image_cleanup")["examined"] == 0


@pytest.mark.django_db
def test_cleanup_recovers_expired_receipts_with_bounded_deletion(storage):
    key = store_object(storage)
    now = timezone.now()
    receipt = ImageUploadReceipt.objects.create(
        vehicle_reference=1, key_digest="c" * 64, input_sha256="d" * 64, master_key=key,
        lease_until=now - timedelta(seconds=1), expires_at=now + timedelta(days=1),
    )
    locked = ImageDeletionJob.objects.create(keys=[key], locked_until=now + timedelta(minutes=2))
    report = run_report("process_image_cleanup", "--force", "--limit", "1")
    assert report["recovered_uploads"] == 1
    assert report["examined"] == report["completed"] == 1
    receipt.refresh_from_db()
    locked.refresh_from_db()
    assert receipt.state == "failed"
    assert locked.attempts == 0
    assert not storage.exists(key)


def test_consistent_sqlite_backup_and_preservation_check(tmp_path):
    from crm.inventory.image_maintenance import create_sqlite_backup, verify_preserved_rows

    database = tmp_path / "isolated.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    with closing(sqlite3.connect(database)) as source:
        source.execute("PRAGMA journal_mode=WAL")
        source.execute("CREATE TABLE vehicle (id INTEGER PRIMARY KEY, plate TEXT, raw BLOB)")
        source.execute("INSERT INTO vehicle VALUES (7, 'original', x'00ff')")
        source.execute("CREATE TABLE auth_permission (id INTEGER PRIMARY KEY, name TEXT)")
        source.execute("INSERT INTO auth_permission VALUES (2, 'original permission')")
        source.commit()

        report = create_sqlite_backup(source, backup)
        assert report["integrity"] == "ok"
        assert len(report["sha256"]) == 64
        assert report["tables"]["vehicle"]["rows"] == 1
        assert "original" not in json.dumps(report)
        with closing(sqlite3.connect(backup)) as restored:
            assert restored.execute("SELECT * FROM vehicle").fetchall() == [(7, "original", b"\x00\xff")]
        with pytest.raises(FileExistsError):
            create_sqlite_backup(source, backup)

        source.execute("ALTER TABLE vehicle ADD COLUMN images_version INTEGER NOT NULL DEFAULT 0")
        source.execute("INSERT INTO auth_permission VALUES (1, 'new permission')")
        assert verify_preserved_rows(source, backup, report["tables"]) == {"auth_permission": 1, "vehicle": 1}
        source.execute("UPDATE vehicle SET plate = 'changed' WHERE id = 7")
        with pytest.raises(ValueError, match="vehicle"):
            verify_preserved_rows(source, backup, report["tables"])


def test_sqlite_backup_rejects_foreign_key_violations(tmp_path):
    from crm.inventory.image_maintenance import create_sqlite_backup

    with closing(sqlite3.connect(tmp_path / "isolated.sqlite3")) as source:
        source.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        source.execute("CREATE TABLE child (id INTEGER PRIMARY KEY REFERENCES parent(id))")
        source.execute("INSERT INTO child VALUES (7)")
        source.commit()
        with pytest.raises(ValueError, match="foreign_key_check"):
            create_sqlite_backup(source, tmp_path / "backup.sqlite3")


@pytest.mark.parametrize("flag", ["--confirm-development", "--server-stopped"])
def test_backup_migration_requires_both_explicit_flags(flag, settings):
    settings.DEBUG = True
    with pytest.raises(CommandError, match="--confirm-development.*--server-stopped"):
        call_command("backup_and_migrate_images", flag)
