from django.conf import settings
from django.db import models
from django.db.models import Q
from django.core.validators import MinValueValidator, RegexValidator
from uuid import uuid4

from .image_storage import vehicle_image_key, vehicle_image_storage, vehicle_thumbnail_key

class Store(models.Model):
    name = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    image_quota_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    image_bytes_used = models.PositiveBigIntegerField(default=0, editable=False)
    image_usage_version = models.PositiveBigIntegerField(default=0, editable=False)
    def __str__(self):
        return self.name

class StoreMembership(models.Model):
    class Role(models.TextChoices):
        MANAGER = "manager", "Gerente"
        SELLER = "seller", "Vendedor"
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="store_memberships")
    role = models.CharField(max_length=12, choices=Role.choices)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["store", "user"], name="unique_store_member")]

class Vehicle(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Disponível"
        RESERVED = "reserved", "Reservado"
        SOLD = "sold", "Vendido"
    class StockType(models.TextChoices):
        OWNED = "owned", "Próprio"
        CONSIGNMENT = "consignment", "Consignado"
        WHOLESALE = "wholesale", "Repasse"
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="vehicles")
    brand = models.CharField(max_length=80)
    model = models.CharField(max_length=100)
    trim = models.CharField(max_length=120, blank=True)
    year = models.PositiveSmallIntegerField()
    mileage = models.PositiveIntegerField()
    transmission = models.CharField(max_length=30, blank=True)
    fuel = models.CharField(max_length=30, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.AVAILABLE)
    stock_type = models.CharField(max_length=12, choices=StockType.choices, default=StockType.OWNED)
    source = models.CharField(max_length=40, default="manual")
    external_id = models.CharField(max_length=120, null=True, blank=True)
    # Future gallery services will increment this independently of vehicle edits.
    images_version = models.PositiveBigIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["store", "source", "external_id"], condition=Q(external_id__isnull=False), name="unique_vehicle_external_reference")]
    def __str__(self):
        return f"{self.brand} {self.model} ({self.year})"


class VehicleImage(models.Model):
    """Metadata for processed assets, not an entry point for untrusted uploads.

    Constraints enforce at most one cover. Exactly one cover in a non-empty
    gallery and contiguous positions belong to the future transactional service.
    Deletion is temporarily blocked by a signal until durable cleanup exists.
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(storage=vehicle_image_storage, upload_to=vehicle_image_key,
                              max_length=255, editable=False)
    thumbnail = models.ImageField(storage=vehicle_image_storage, upload_to=vehicle_thumbnail_key,
                                  max_length=255, editable=False)
    is_cover = models.BooleanField(default=False)
    position = models.PositiveIntegerField(default=0, validators=[MinValueValidator(0)])
    width = models.PositiveIntegerField(validators=[MinValueValidator(1)], editable=False)
    height = models.PositiveIntegerField(validators=[MinValueValidator(1)], editable=False)
    # Total persisted bytes of the processed master and thumbnail, not input bytes.
    byte_size = models.PositiveBigIntegerField(validators=[MinValueValidator(1)], editable=False)
    content_type = models.CharField(max_length=32, default="image/jpeg",
                                   choices=[("image/jpeg", "JPEG")], editable=False,
                                   validators=[RegexValidator(r"\Aimage/jpeg\Z", "A imagem processada deve ser JPEG.")])
    sha256 = models.CharField(max_length=64, editable=False,
                             validators=[RegexValidator(r"\A[0-9a-f]{64}\Z", "Informe um SHA-256 hexadecimal válido.")])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["vehicle"], condition=Q(is_cover=True), name="unique_vehicle_image_cover"),
            models.UniqueConstraint(fields=["vehicle", "position"], name="unique_vehicle_image_position"),
            models.CheckConstraint(condition=Q(position__gte=0), name="vehicle_image_position_nonnegative"),
            models.CheckConstraint(condition=Q(width__gt=0) & Q(height__gt=0) & Q(byte_size__gt=0),
                                   name="vehicle_image_positive_metrics"),
            models.CheckConstraint(condition=Q(content_type="image/jpeg"), name="vehicle_image_jpeg_content_type"),
            models.CheckConstraint(condition=~Q(image="") & ~Q(thumbnail="") & ~Q(sha256=""),
                                   name="vehicle_image_required_assets"),
        ]

    def __str__(self):
        return f"Imagem {self.pk} do veículo #{self.vehicle_id}"
