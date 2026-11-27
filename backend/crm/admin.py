from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models import F
from .models import Customer, Store, StoreMembership, Vehicle
from .inventory.image_operations import write_transaction


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    readonly_fields = ("images_version",)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "store") if obj and obj.images.exists() else fields

    def save_model(self, request, obj, form, change):
        if not change:
            return super().save_model(request, obj, form, change)

        def save():
            Vehicle.objects.filter(pk=obj.pk).update(images_version=F("images_version"))
            if Vehicle.objects.filter(pk=obj.pk, images__isnull=False).exclude(store_id=obj.store_id).exists():
                raise PermissionDenied("Veículos com imagens não podem ser transferidos entre lojas.")
            fields = [field.name for field in obj._meta.concrete_fields if not field.primary_key and field.name != "images_version"]
            obj.save(update_fields=fields)
        write_transaction(save)

    def delete_queryset(self, request, queryset):
        write_transaction(queryset.delete)


@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    readonly_fields = ("image_bytes_used", "image_usage_version")

    def save_model(self, request, obj, form, change):
        if not change:
            return super().save_model(request, obj, form, change)
        fields = [field.name for field in obj._meta.concrete_fields
                  if not field.primary_key and field.name not in self.readonly_fields]
        write_transaction(lambda: obj.save(update_fields=fields))


# Gallery mutation remains exclusive to the authorized image API/services.
admin.site.register([Customer, StoreMembership])
