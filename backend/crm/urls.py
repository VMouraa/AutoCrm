from rest_framework.routers import DefaultRouter
from django.urls import path
from .auth_views import login_view, logout_view, session_view
from .views import CustomerViewSet
from .inventory.views import StoreListView, VehicleViewSet
from .inventory.image_views import VehicleImagesView, VehicleImageView, VehicleImageOrderView, VehicleImageContentView
router = DefaultRouter()
router.register("customers", CustomerViewSet, basename="customer")
router.register("vehicles", VehicleViewSet, basename="vehicle")
urlpatterns = [
    path("vehicles/<int:vehicle_id>/images/", VehicleImagesView.as_view(), name="vehicle-images"),
    path("vehicles/<int:vehicle_id>/images/order/", VehicleImageOrderView.as_view(), name="vehicle-image-order"),
    path("vehicles/<int:vehicle_id>/images/<uuid:image_id>/", VehicleImageView.as_view(), name="vehicle-image"),
    path("vehicles/<int:vehicle_id>/images/<uuid:image_id>/content/", VehicleImageContentView.as_view(), name="vehicle-image-content"),
    path("stores/", StoreListView.as_view(), name="store-list"),
    path("auth/session/", session_view, name="auth-session"),
    path("auth/login/", login_view, name="auth-login"),
    path("auth/logout/", logout_view, name="auth-logout"),
] + router.urls
