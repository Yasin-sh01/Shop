from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from store.admin_i18n import admin_label

admin.site.site_header = admin_label("Morrow Marketplace")
admin.site.site_title = admin_label("Morrow Admin")
admin.site.index_title = admin_label("Store management")

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("store.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
