from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .chat_views import BookingChatMessagesView, ChatMessagesView, ChatRoomsView
from .library_views import (
    LibraryDownloadView,
    LibraryListView,
    TutorLibraryDownloadView,
    TutorLibraryUpdateView,
    TutorLibraryView,
)
from .live_class_views import (
    LiveClassBookingStatusView,
    LiveClassCheckoutView,
    LiveClassInvoiceDownloadView,
    LiveClassSlotView,
)
from .payfast_views import PayFastITNView
from .paystack_views import paystack_webhook
from .rum import collect_web_vitals
from .sponsor_payment_views import (
    SponsorCheckoutView,
    SponsorPaymentStatusView,
    SponsorPaymentVerifyView,
    SponsorPaystackWebhookView,
)
from .sponsor_views import SponsorDashboardView, SponsorStatementView
from .student_views import (
    AcceptancePaymentCompleteView,
    AcceptanceSeedView,
    CheckoutView,
    PaymentStatusView,
    ProgressView,
    ResumeView,
    StudentCourseInvoiceDownloadView,
    StudentCoursesView,
    StudentLessonView,
    StudentNotificationsView,
    StudentOrdersView,
)
from .tutor_application_views import (
    TutorApplicationAcknowledgementView,
    TutorApplicationDocumentView,
    TutorApplicationView,
)
from .tutor_media_views import TutorVideoUploadFinishView, TutorVideoUploadStartView, TutorVideoUploadView
from .subscription_report_views import SubscriptionReportDownloadView, TutorSubscriptionSessionListView, TutorSubscriptionSessionView
from .subscription_views import SubscriptionCheckoutView, SubscriptionInvoiceView, SubscriptionListView, SubscriptionStatusView
from .tutor_contract_views import TutorEmploymentContractPDFView, TutorEmploymentContractsView
from .tutor_personnel_views import TutorPersonnelFormsView, TutorPersonnelPDFView
from .tutor_views import TutorDashboardView, TutorEarningsView, TutorSlotCreateView, TutorSlotUpdateView
from .video_request_views import (
    VideoRequestCheckoutView,
    VideoRequestInvoiceDownloadView,
    VideoRequestListView,
    VideoRequestPackageView,
    VideoRequestStatusView,
    VideoRequestVideoDownloadView,
)
from .views import (
    AmarisAssistantView,
    AnnouncementViewSet,
    ContactEnquiryViewSet,
    CourseCategoryViewSet,
    CourseViewSet,
    FAQViewSet,
    NavigationViewSet,
    PageViewSet,
    PricingPlanViewSet,
    SiteBootstrapView,
    SiteSettingsView,
    TestimonialViewSet,
    public_marketing_media,
)

from .whatsapp_views import StudentWhatsAppPreferenceView, TutorWhatsAppPreferenceView, meta_whatsapp_webhook

router = DefaultRouter()
router.register("navigation", NavigationViewSet, basename="navigation")
router.register("pages", PageViewSet, basename="pages")
router.register("course-categories", CourseCategoryViewSet, basename="course-categories")
router.register("courses", CourseViewSet, basename="courses")
router.register("pricing-plans", PricingPlanViewSet, basename="pricing-plans")
router.register("testimonials", TestimonialViewSet, basename="testimonials")
router.register("faqs", FAQViewSet, basename="faqs")
router.register("announcements", AnnouncementViewSet, basename="announcements")
router.register("enquiries", ContactEnquiryViewSet, basename="enquiries")

urlpatterns = [
    path("student/subscriptions/<str:reference>/report/", SubscriptionReportDownloadView.as_view(), name="subscription-report"),
    path("tutor/subscription-sessions/<int:session_id>/attendance/", TutorSubscriptionSessionView.as_view(), name="subscription-attendance"),
    path("tutor/subscription-sessions/", TutorSubscriptionSessionListView.as_view(), name="subscription-tutor-sessions"),
    path("student/subscriptions/", SubscriptionListView.as_view(), name="student-subscriptions"),
    path("student/subscriptions/checkout/", SubscriptionCheckoutView.as_view(), name="subscription-checkout"),
    path("student/subscriptions/<str:reference>/", SubscriptionStatusView.as_view(), name="subscription-status"),
    path("student/subscriptions/<str:reference>/invoice/", SubscriptionInvoiceView.as_view(), name="subscription-invoice"),
    path("tutor/contracts/", TutorEmploymentContractsView.as_view(), name="tutor-employment-contracts"),
    path("tutor/contracts/<uuid:contract_id>/pdf/", TutorEmploymentContractPDFView.as_view(), name="tutor-employment-contract-pdf"),
    path("tutor/forms/", TutorPersonnelFormsView.as_view(), name="tutor-personnel-forms"),
    path("tutor/forms/<uuid:form_id>/pdf/", TutorPersonnelPDFView.as_view(), name="tutor-personnel-pdf"),
    path("sponsor/checkout/", SponsorCheckoutView.as_view(), name="sponsor-checkout"),
    path("sponsor/payments/<str:reference>/", SponsorPaymentStatusView.as_view(), name="sponsor-payment-status"),
    path("sponsor/payments/<str:reference>/verify/", SponsorPaymentVerifyView.as_view(), name="sponsor-payment-verify"),
    path("sponsor/paystack/webhook/", SponsorPaystackWebhookView.as_view(), name="sponsor-paystack-webhook"),
    path("sponsor/dashboard/", SponsorDashboardView.as_view(), name="sponsor-dashboard"),
    path("sponsor/statement/", SponsorStatementView.as_view(), name="sponsor-statement"),
    path("student/whatsapp-preference/", StudentWhatsAppPreferenceView.as_view(), name="student-whatsapp-preference"),
    path("tutor/whatsapp-preference/", TutorWhatsAppPreferenceView.as_view(), name="tutor-whatsapp-preference"),
    path("whatsapp/webhook/", meta_whatsapp_webhook, name="whatsapp-webhook"),
    path("chat/rooms/", ChatRoomsView.as_view(), name="chat-rooms"),
    path("chat/rooms/support/messages/", ChatMessagesView.as_view(), name="chat-support-messages"),
    path("chat/rooms/<uuid:booking_id>/messages/", BookingChatMessagesView.as_view(), name="chat-booking-messages"),
    path("student/library/", LibraryListView.as_view(), name="student-library"),
    path(
        "student/library/<uuid:resource_id>/download/", LibraryDownloadView.as_view(), name="student-library-download"
    ),
    path("tutor/library/", TutorLibraryView.as_view(), name="tutor-library"),
    path("tutor/library/<uuid:resource_id>/", TutorLibraryUpdateView.as_view(), name="tutor-library-update"),
    path(
        "tutor/library/<uuid:resource_id>/download/", TutorLibraryDownloadView.as_view(), name="tutor-library-download"
    ),
    path("rum/", collect_web_vitals, name="anonymous-web-vitals"),
    path("marketing-media/<int:pk>/", public_marketing_media, name="public-marketing-media"),
    path(
        "tutor-applications/acknowledgement/",
        TutorApplicationAcknowledgementView.as_view(),
        name="tutor-application-acknowledgement",
    ),
    path("tutor-applications/", TutorApplicationView.as_view(), name="tutor-applications"),
    path(
        "tutor-applications/documents/<uuid:document_id>/",
        TutorApplicationDocumentView.as_view(),
        name="tutor-application-document",
    ),
    path("assistant/", AmarisAssistantView.as_view(), name="amaris-assistant"),
    path("live-classes/slots/", LiveClassSlotView.as_view(), name="live-class-slots"),
    path("tutor/dashboard/", TutorDashboardView.as_view(), name="tutor-dashboard"),
    path("tutor/earnings/", TutorEarningsView.as_view(), name="tutor-earnings"),
    path("tutor/videos/", TutorVideoUploadView.as_view(), name="tutor-video-list"),
    path("tutor/videos/start/", TutorVideoUploadStartView.as_view(), name="tutor-video-start"),
    path("tutor/videos/finish/", TutorVideoUploadFinishView.as_view(), name="tutor-video-finish"),
    path("tutor/slots/", TutorSlotCreateView.as_view(), name="tutor-slot-create"),
    path("tutor/slots/<int:slot_id>/", TutorSlotUpdateView.as_view(), name="tutor-slot-update"),
    path("video-requests/packages/", VideoRequestPackageView.as_view(), name="video-request-packages"),
    path("payfast/itn/", PayFastITNView.as_view(), name="payfast-itn"),
    path("paystack/webhook/", paystack_webhook, name="paystack-webhook"),
    path("student/acceptance/seed/", AcceptanceSeedView.as_view(), name="student-acceptance-seed"),
    path(
        "student/acceptance/payments/<str:reference>/complete/",
        AcceptancePaymentCompleteView.as_view(),
        name="student-acceptance-payment-complete",
    ),
    path("student/courses/", StudentCoursesView.as_view(), name="student-courses"),
    path("student/orders/", StudentOrdersView.as_view(), name="student-orders"),
    path("student/notifications/", StudentNotificationsView.as_view(), name="student-notifications"),
    path(
        "student/orders/<str:reference>/invoice/",
        StudentCourseInvoiceDownloadView.as_view(),
        name="student-course-invoice",
    ),
    path("student/lessons/<slug:course_slug>/<slug:lesson_slug>/", StudentLessonView.as_view(), name="student-lesson"),
    path("student/checkout/", CheckoutView.as_view(), name="student-checkout"),
    path("student/live-classes/checkout/", LiveClassCheckoutView.as_view(), name="live-class-checkout"),
    path("student/video-requests/", VideoRequestListView.as_view(), name="video-request-list"),
    path("student/video-requests/checkout/", VideoRequestCheckoutView.as_view(), name="video-request-checkout"),
    path(
        "student/video-requests/<str:reference>/",
        VideoRequestStatusView.as_view(),
        name="video-request-status",
    ),
    path(
        "student/video-requests/<str:reference>/invoice/",
        VideoRequestInvoiceDownloadView.as_view(),
        name="video-request-invoice",
    ),
    path(
        "student/video-requests/<str:reference>/video/",
        VideoRequestVideoDownloadView.as_view(),
        name="video-request-video",
    ),
    path(
        "student/live-classes/bookings/<str:reference>/",
        LiveClassBookingStatusView.as_view(),
        name="live-class-booking-status",
    ),
    path(
        "student/live-classes/bookings/<str:reference>/invoice/",
        LiveClassInvoiceDownloadView.as_view(),
        name="live-class-invoice-download",
    ),
    path("student/payments/<str:reference>/", PaymentStatusView.as_view(), name="student-payment-status"),
    path("student/progress/", ProgressView.as_view(), name="student-progress"),
    path("student/resume/<slug:course_slug>/", ResumeView.as_view(), name="student-resume"),
    path("bootstrap/", SiteBootstrapView.as_view(), name="site-bootstrap"),
    path("settings/", SiteSettingsView.as_view(), name="site-settings"),
    path("", include(router.urls)),
]
