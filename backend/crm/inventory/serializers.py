from datetime import date
from rest_framework import serializers
from django.urls import reverse
from .models import StoreMembership, Vehicle


class StoreAccessSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(source="store_id", read_only=True)
    name = serializers.CharField(source="store.name", read_only=True)

    class Meta:
        model = StoreMembership
        fields = ["id", "name", "role"]
        read_only_fields = ["id", "name", "role"]


class VehicleSerializer(serializers.ModelSerializer):
    images_count = serializers.SerializerMethodField()
    cover_image = serializers.SerializerMethodField()

    class Meta:
        model = Vehicle
        fields = ["id", "store", "brand", "model", "trim", "year", "mileage", "transmission", "fuel", "price", "status", "stock_type", "source", "external_id", "created_at", "updated_at", "images_count", "cover_image"]
        read_only_fields = ["id", "store", "source", "external_id", "created_at", "updated_at"]

    def get_images_count(self, instance):
        return getattr(instance, "_images_count", None) if hasattr(instance, "_images_count") else instance.images.count()

    def get_cover_image(self, instance):
        covers = instance.cover_images if hasattr(instance, "cover_images") else list(instance.images.filter(is_cover=True)[:1])
        if not covers:
            return None
        image = covers[0]
        return {"id": str(image.pk), "thumbnail_url": reverse("vehicle-image-content", args=[instance.pk, image.pk]) + "?variant=thumbnail",
                "width": image.width, "height": image.height}

    def update(self, instance, validated_data):
        # Commercial edits must never write a stale in-memory gallery revision.
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save(update_fields=[*validated_data, "updated_at"])
        return instance

    def validate_year(self, value):
        if not 1900 <= value <= date.today().year + 1:
            raise serializers.ValidationError("Ano inválido.")
        return value

    def validate_price(self, value):
        if value <= 0:
            raise serializers.ValidationError("Preço deve ser positivo.")
        return value
