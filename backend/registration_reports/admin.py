from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.urls import path, reverse
from django.utils.html import format_html
from .models import MarketingPermission, RegistrationReport
from .reports import workbook, MIME

class PrivateAdmin(admin.ModelAdmin):
    actions=None
    def has_module_permission(self,request): return bool(request.user.is_active and request.user.is_superuser)
    def has_view_permission(self,request,obj=None): return self.has_module_permission(request)
    def has_delete_permission(self,request,obj=None): return False
    def has_change_permission(self,request,obj=None): return False

@admin.register(MarketingPermission)
class MarketingPermissionAdmin(PrivateAdmin):
    list_display=("account_id","channel","granted","adult_verified","recorded_at")
    list_filter=("channel","granted","adult_verified")
    readonly_fields=("recorded_by","recorded_at")
    def has_add_permission(self,request): return self.has_module_permission(request)
    def save_model(self,request,obj,form,change):
        if change: raise PermissionDenied
        obj.recorded_by=request.user
        obj.full_clean()
        super().save_model(request,obj,form,change)

@admin.register(RegistrationReport)
class RegistrationReportAdmin(PrivateAdmin):
    list_display=("kind","period_start","period_end","delivery_status","smtp_accepted_at","excel")
    list_filter=("kind","delivery_status")
    readonly_fields=("kind","period_start","period_end","created_at","summary","delivery_status","recipient","smtp_accepted_at","excel")
    fields=readonly_fields
    def has_add_permission(self,request): return False
    @admin.display(description="Excel folder")
    def excel(self,obj):
        return format_html('<a href="{}">Download current Excel</a>',reverse("admin:registration_report_excel",args=[obj.pk]))
    def get_urls(self):
        return [path("<int:pk>/excel/",self.admin_site.admin_view(self.download),name="registration_report_excel")]+super().get_urls()
    def download(self,request,pk):
        if not self.has_view_permission(request): raise PermissionDenied
        from django.shortcuts import get_object_or_404
        row=get_object_or_404(RegistrationReport,pk=pk)
        response=HttpResponse(workbook(row),content_type=MIME)
        response["Content-Disposition"]=f'attachment; filename="Amaris_{row.kind}_{row.period_end}.xlsx"'
        response["Cache-Control"]="private, no-store"
        return response
