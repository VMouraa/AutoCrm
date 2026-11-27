from decimal import Decimal

import pytest
from django.db import connection, IntegrityError, transaction
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_image_migration_preserves_existing_records_and_installs_constraints():
    """Exercise 0001 -> 0002 on pytest's isolated DB, never the development DB."""
    before = [("crm", "0001_initial")]
    after = [("crm", "0002_vehicle_image_foundation")]
    executor = MigrationExecutor(connection)
    final_targets = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        user = old.get_model("auth", "User").objects.create(username="legacy-owner")
        store = old.get_model("crm", "Store").objects.create(name="Loja existente", slug="legacy-store")
        membership = old.get_model("crm", "StoreMembership").objects.create(user_id=user.pk, store_id=store.pk, role="manager")
        customer = old.get_model("crm", "Customer").objects.create(owner_id=user.pk, name="Cliente existente", phone="123")
        vehicle = old.get_model("crm", "Vehicle").objects.create(
            store_id=store.pk, brand="Toyota", model="Corolla", trim="XEi", year=2022,
            mileage=45000, transmission="Automático", fuel="Flex", price="119900.50",
            status="reserved", stock_type="consignment", source="partner", external_id="legacy-1")
        original = old.get_model("crm", "Vehicle").objects.values().get(pk=vehicle.pk)

        executor = MigrationExecutor(connection)
        executor.migrate(after)
        new = executor.loader.project_state(after).apps
        migrated = new.get_model("crm", "Vehicle").objects.values().get(pk=vehicle.pk)
        assert migrated.pop("images_version") == 0
        assert migrated == original
        assert migrated["price"] == Decimal("119900.50")
        assert new.get_model("crm", "Store").objects.get(pk=store.pk).name == "Loja existente"
        assert new.get_model("crm", "StoreMembership").objects.get(pk=membership.pk).role == "manager"
        assert new.get_model("crm", "Customer").objects.get(pk=customer.pk).name == "Cliente existente"
        assert new.get_model("auth", "User").objects.get(pk=user.pk).username == "legacy-owner"

        images = new.get_model("crm", "VehicleImage")
        values = dict(vehicle_id=vehicle.pk, image="private/master.jpg", thumbnail="private/thumb.jpg",
                      is_cover=True, position=0, width=100, height=100, byte_size=1000,
                      content_type="image/jpeg", sha256="a" * 64)
        images.objects.create(**values)
        with pytest.raises(IntegrityError), transaction.atomic():
            images.objects.create(**{**values, "position": 1})
        with pytest.raises(IntegrityError), transaction.atomic():
            images.objects.create(**{**values, "is_cover": False})
        with pytest.raises(IntegrityError), transaction.atomic():
            images.objects.create(**{**values, "is_cover": False, "position": 1, "width": 0})
        for field in ("image", "thumbnail", "sha256"):
            with pytest.raises(IntegrityError), transaction.atomic():
                images.objects.create(**{**values, "is_cover": False, "position": 1, field: ""})
    finally:
        # Restore the schema for later tests, even when an assertion fails.
        MigrationExecutor(connection).migrate(final_targets)
