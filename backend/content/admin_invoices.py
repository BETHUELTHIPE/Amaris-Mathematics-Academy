from botocore.exceptions import BotoCoreError, ClientError
from django.contrib import admin
from django.contrib.admin.utils import quote, unquote
from django.core.exceptions import PermissionDenied
from django.core.files.storage import storages
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotAllowed
from django.urls import path, reverse
from django.utils.html import format_html

from .models import LiveClassBooking, Payment
from .payment_models import Invoice
from .services.invoices import invoice_storage_path, student_invoice_key


class ArchivedInvoiceAdminMixin:
    @property
    def _invoice_url_name(self):
        opts = self.model._meta
        return f"{opts.app_label}_{opts.model_name}_archived_invoice"

    def get_urls(self):
        return [
            path(
                "<path:object_id>/archived-invoice/",
                self.admin_site.admin_view(self.download_archived_invoice),
                name=self._invoice_url_name,
            ),
            *super().get_urls(),
        ]

    @staticmethod
    def _has_issued_invoice(obj):
        if not obj or not obj.invoice_number:
            return False
        if isinstance(obj, Invoice):
            return bool(obj.payment.gateway_verified_at and obj.payment.status == Payment.Status.PAID)
        if isinstance(obj, LiveClassBooking) and obj.status not in (
            LiveClassBooking.Status.CONFIRMED,
            LiveClassBooking.Status.COMPLETED,
        ):
            return False
        return bool(obj.gateway_verified_at and obj.paid_at)

    @admin.display(description="Archived invoice PDF")
    def archived_invoice(self, obj):
        if not self._has_issued_invoice(obj):
            return "Available after verified payment and invoice issuance"
        url = reverse(f"admin:{self._invoice_url_name}", args=(quote(obj.pk),), current_app=self.admin_site.name)
        return format_html('<a href="{}">Download archived PDF</a>', url)

    def download_archived_invoice(self, request, object_id):
        if request.method != "GET":
            return HttpResponseNotAllowed(("GET",))
        if not self.has_view_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, unquote(object_id))
        if obj is None:
            raise Http404
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        if not self._has_issued_invoice(obj):
            raise Http404("No verified invoice has been issued.")

        try:
            key = (
                invoice_storage_path(obj)
                if isinstance(obj, Invoice)
                else student_invoice_key(obj.student.supabase_user_id, obj.invoice_number)
            )
            document = storages["student_private"].open(key, "rb")
        except FileNotFoundError as exc:
            raise Http404("The invoice PDF has not been archived.") from exc
        except (BotoCoreError, ClientError, OSError, ValueError):
            return HttpResponse("The private invoice archive is temporarily unavailable.", status=503)

        response = FileResponse(
            document, as_attachment=True, filename=f"{obj.invoice_number}.pdf", content_type="application/pdf"
        )
        response["Cache-Control"] = "private, no-store"
        return response
