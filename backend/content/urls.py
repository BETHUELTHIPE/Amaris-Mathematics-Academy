from django.urls import include, path
from rest_framework.routers import DefaultRouter

from student_support.views import StudentSupportView

from .assistant_views import AmarisAssistantOnboardingView, AmarisAssistantSpeechView, AmarisAssistantView
from .direct_upload_views import DirectUploadFinishView, DirectUploadPartsView, DirectUploadView
from .exam_preparation import ExamPreparationView
from .homework_views import StudentHomeworkView, TutorHomeworkDownloadView
from .library_views import (
    LibraryDownloadView,
    LibraryListView,
    TutorLibraryDownloadView,
    TutorLibraryUpdateView,
    TutorLibraryView,
)
from .live_class_request_views import LiveClassRequestView, TutorBookingAnswerView, TutorBookingZoomLinkView
from .live_class_views import (
    LiveClassBookingStatusView,
    LiveClassCheckoutResumeView,
    LiveClassCheckoutView,
    LiveClassInvoiceDownloadView,
    LiveClassSlotView,
    StudentClassRecordingView,
    StudentUpcomingClassesView,
)
from .math_activity_views import (
    ActivityCorrectionsView,
    ActivityMarkView,
    ActivityPdfView,
    ActivityReviewView,
    ActivitySubmissionView,
    ActivityView,
    ActivityWritingView,
)
from .math_lesson_watch import MathLessonWatchView
from .math_topic_views import TopicLessonStatusView, TopicLessonView
from .math_tutor_guardians import GuardianContactView
from .math_tutor_presence import MathTutorPresenceView
from .math_tutor_vault import MathVaultFinishView, MathVaultPartView, MathVaultPlaybackView, MathVaultView
from .math_tutor_views import MathTutorGenerationView, MathTutorNarrationView, MathTutorView
from .parent_report_views import ParentPageView, StudentParentView
from .payfast_views import PayFastITNView
from .rum import collect_web_vitals
from .school_account_views import (
    SchoolApplyView,
    SchoolInviteView,
    SchoolJoinCodeView,
    SchoolLearnersExcelView,
    SchoolLearnersView,
    SchoolLearnerView,
    SchoolStaffMemberView,
    SchoolStaffView,
    SchoolTutorsView,
    SchoolUploadTemplateView,
    SchoolUploadView,
    SchoolView,
    StudentSchoolCodeView,
    StudentSchoolSharingView,
    WelcomeView,
)
from .school_views import SchoolSearchView, StudentSchoolView
from .student_presence import StudentPresenceView
from .student_reads import StudentReadsView
from .student_textbook_views import StudentTextbookFileView, StudentTextbookListView
from .student_views import (
    AcceptancePaymentCompleteView,
    AcceptanceSeedView,
    CheckoutView,
    PaymentStatusView,
    ProgressView,
    ResumeView,
    StudentCourseFileView,
    StudentCourseInvoiceDownloadView,
    StudentCoursesView,
    StudentCurriculumView,
    StudentLessonView,
    StudentNewYearView,
    StudentNotificationsView,
    StudentNumberView,
    StudentOrdersView,
    TeachingView,
)
from .tutor_application_views import (
    TutorApplicationAcknowledgementView,
    TutorApplicationDocumentView,
    TutorApplicationView,
)
from .tutor_media_views import TutorVideoUploadFinishView, TutorVideoUploadStartView, TutorVideoUploadView
from .tutor_personnel_views import TutorContractAcceptView, TutorPersonnelDownloadView, TutorPersonnelListView
from .tutor_views import (
    TutorAcademicBookingView,
    TutorClassRecordingView,
    TutorDashboardView,
    TutorEarningsView,
    TutorMonthlyReportDownloadView,
    TutorMonthlyReportListView,
    TutorRecordingUploadView,
    TutorSlotCreateView,
    TutorSlotUpdateView,
)
from .video_request_views import (
    VideoRequestCheckoutResumeView,
    VideoRequestCheckoutView,
    VideoRequestInvoiceDownloadView,
    VideoRequestListView,
    VideoRequestPackageView,
    VideoRequestStatusView,
    VideoRequestVideoDownloadView,
)
from .views import (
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
from .zoom_attendance_views import ZoomAttendanceWebhook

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
    path("uploads/<slug:purpose>/", DirectUploadView.as_view(), name="direct-upload"),
    path(
        "uploads/<slug:purpose>/<uuid:upload_id>/parts/<int:first>/",
        DirectUploadPartsView.as_view(),
        name="direct-upload-parts",
    ),
    path(
        "uploads/<slug:purpose>/<uuid:upload_id>/finish/", DirectUploadFinishView.as_view(), name="direct-upload-finish"
    ),
    path("tutor/personnel/", TutorPersonnelListView.as_view(), name="tutor-personnel"),
    path("tutor/personnel/<uuid:record_id>/accept/", TutorContractAcceptView.as_view(), name="tutor-personnel-accept"),
    path(
        "tutor/personnel/<uuid:record_id>/download/",
        TutorPersonnelDownloadView.as_view(),
        name="tutor-personnel-download",
    ),
    path("student/library/textbooks/", StudentTextbookListView.as_view(), name="student-textbooks"),
    path("student/library/textbooks/<slug:book_id>/", StudentTextbookFileView.as_view(), name="student-textbook-file"),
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
    path("assistant/onboarding/", AmarisAssistantOnboardingView.as_view(), name="amaris-assistant-onboarding"),
    path("assistant/speech/", AmarisAssistantSpeechView.as_view(), name="amaris-assistant-speech"),
    path("assistant/", AmarisAssistantView.as_view(), name="amaris-assistant"),
    path("live-classes/slots/", LiveClassSlotView.as_view(), name="live-class-slots"),
    path("tutor/dashboard/", TutorDashboardView.as_view(), name="tutor-dashboard"),
    path(
        "student/live-classes/bookings/<str:reference>/homework/",
        StudentHomeworkView.as_view(),
        name="student-homework",
    ),
    path("tutor/bookings/<str:reference>/homework/", TutorHomeworkDownloadView.as_view(), name="tutor-homework"),
    path(
        "student/live-classes/bookings/<str:reference>/recordings/<int:recording_id>/",
        StudentClassRecordingView.as_view(),
        name="student-class-recording",
    ),
    path(
        "tutor/bookings/<str:reference>/recordings/",
        TutorRecordingUploadView.as_view(),
        name="tutor-class-recording-upload",
    ),
    path(
        "tutor/bookings/<str:reference>/recordings/<int:recording_id>/",
        TutorClassRecordingView.as_view(),
        name="tutor-class-recording",
    ),
    path("webhooks/zoom/attendance/", ZoomAttendanceWebhook.as_view(), name="zoom-attendance-webhook"),
    path("tutor/bookings/<str:reference>/academic/", TutorAcademicBookingView.as_view(), name="tutor-academic-booking"),
    path("tutor/earnings/", TutorEarningsView.as_view(), name="tutor-earnings"),
    path("tutor/reports/", TutorMonthlyReportListView.as_view(), name="tutor-monthly-reports"),
    path(
        "tutor/reports/<int:report_id>/download/",
        TutorMonthlyReportDownloadView.as_view(),
        name="tutor-monthly-report-download",
    ),
    path("tutor/videos/", TutorVideoUploadView.as_view(), name="tutor-video-list"),
    path("tutor/videos/start/", TutorVideoUploadStartView.as_view(), name="tutor-video-start"),
    path("tutor/videos/finish/", TutorVideoUploadFinishView.as_view(), name="tutor-video-finish"),
    path("tutor/slots/", TutorSlotCreateView.as_view(), name="tutor-slot-create"),
    path("tutor/slots/<int:slot_id>/", TutorSlotUpdateView.as_view(), name="tutor-slot-update"),
    path("video-requests/packages/", VideoRequestPackageView.as_view(), name="video-request-packages"),
    path("payfast/itn/", PayFastITNView.as_view(), name="payfast-itn"),
    path("student/acceptance/seed/", AcceptanceSeedView.as_view(), name="student-acceptance-seed"),
    path(
        "student/acceptance/payments/<str:reference>/complete/",
        AcceptancePaymentCompleteView.as_view(),
        name="student-acceptance-payment-complete",
    ),
    path("student/math-tutor/presence/", MathTutorPresenceView.as_view(), name="student-math-tutor-presence"),
    path("student/math-tutor/guardian/", GuardianContactView.as_view(), name="student-math-guardian"),
    path("student/math-tutor/", MathTutorView.as_view(), name="student-math-tutor"),
    path("student/math-tutor/vault/", MathVaultView.as_view(), name="student-math-vault"),
    path(
        "student/math-tutor/vault/<uuid:asset_id>/parts/<int:part>/",
        MathVaultPartView.as_view(),
        name="student-math-vault-part",
    ),
    path(
        "student/math-tutor/vault/<uuid:asset_id>/finish/",
        MathVaultFinishView.as_view(),
        name="student-math-vault-finish",
    ),
    path(
        "student/math-tutor/vault/<uuid:asset_id>/progress/",
        MathLessonWatchView.as_view(),
        name="student-math-lesson-progress",
    ),
    path(
        "student/math-tutor/vault/<uuid:asset_id>/watch/",
        MathVaultPlaybackView.as_view(),
        name="student-math-vault-watch",
    ),
    path("student/math-tutor/activities/", ActivityView.as_view(), name="student-math-activities"),
    path("student/math-tutor/activities/review/", ActivityReviewView.as_view(), name="student-math-activity-review"),
    path("student/math-tutor/activities/writing/", ActivityWritingView.as_view(), name="student-math-activity-writing"),
    path(
        "student/math-tutor/activities/submission/",
        ActivitySubmissionView.as_view(),
        name="student-math-activity-submission",
    ),
    path("student/math-tutor/activities/mark/", ActivityMarkView.as_view(), name="student-math-activity-mark"),
    path(
        "student/math-tutor/activities/corrections/",
        ActivityCorrectionsView.as_view(),
        name="student-math-activity-corrections",
    ),
    path("student/math-tutor/activities/<uuid:pk>/pdf/", ActivityPdfView.as_view(), name="student-math-activity-pdf"),
    path("student/exam-preparations/", ExamPreparationView.as_view(), name="student-exam-preparations"),
    path("student/math-tutor/topics/", TopicLessonView.as_view(), name="student-math-topic-lessons"),
    path(
        "student/math-tutor/topics/<uuid:generation_id>/",
        TopicLessonStatusView.as_view(),
        name="student-math-topic-status",
    ),
    path("student/math-tutor/generation/", MathTutorGenerationView.as_view(), name="student-math-tutor-generation"),
    path("student/math-tutor/narration/", MathTutorNarrationView.as_view(), name="student-math-tutor-narration"),
    path("student/courses/", StudentCoursesView.as_view(), name="student-courses"),
    path("schools/", SchoolSearchView.as_view(), name="school-search"),
    path("school/", SchoolView.as_view(), name="school-account"),
    path("school/apply/", SchoolApplyView.as_view(), name="school-apply"),
    path("school/join-code/", SchoolJoinCodeView.as_view(), name="school-join-code"),
    path("school/learners/", SchoolLearnersView.as_view(), name="school-learners"),
    path("school/learners/excel/", SchoolLearnersExcelView.as_view(), name="school-learners-excel"),
    path("school/tutors/", SchoolTutorsView.as_view(), name="school-tutors"),
    path("school/learners/upload/", SchoolUploadView.as_view(), name="school-upload"),
    path("school/learners/template/", SchoolUploadTemplateView.as_view(), name="school-upload-template"),
    path("school/learners/<int:pk>/invite/", SchoolInviteView.as_view(), name="school-invite"),
    path("student/welcome/<str:token>/", WelcomeView.as_view(), name="student-welcome"),
    path("school/learners/<int:pk>/", SchoolLearnerView.as_view(), name="school-learner"),
    path("school/staff/", SchoolStaffView.as_view(), name="school-staff"),
    path("school/staff/<int:pk>/", SchoolStaffMemberView.as_view(), name="school-staff-member"),
    path("student/school-sharing/", StudentSchoolSharingView.as_view(), name="student-school-sharing"),
    path("student/school-code/", StudentSchoolCodeView.as_view(), name="student-school-code"),
    path("student/school/", StudentSchoolView.as_view(), name="student-school"),
    path("student/new-year/", StudentNewYearView.as_view(), name="student-new-year"),
    path("student/curriculum/", StudentCurriculumView.as_view(), name="student-curriculum"),
    path("student/parent/", StudentParentView.as_view(), name="student-parent"),
    path("parent-reports/<str:token>/", ParentPageView.as_view(), name="parent-page"),
    path("student/reads/", StudentReadsView.as_view(), name="student-reads"),
    path("student/presence/", StudentPresenceView.as_view(), name="student-presence"),
    path("student/number/", StudentNumberView.as_view(), name="student-number"),
    path("student/teaching/", TeachingView.as_view(), name="student-teaching"),
    path("student/orders/", StudentOrdersView.as_view(), name="student-orders"),
    path("student/notifications/", StudentNotificationsView.as_view(), name="student-notifications"),
    path("student/support/", StudentSupportView.as_view(), name="student-support"),
    path(
        "student/orders/<str:reference>/invoice/",
        StudentCourseInvoiceDownloadView.as_view(),
        name="student-course-invoice",
    ),
    path("student/course-files/<int:file_id>/", StudentCourseFileView.as_view(), name="student-course-file"),
    path("student/lessons/<slug:course_slug>/<slug:lesson_slug>/", StudentLessonView.as_view(), name="student-lesson"),
    path("student/checkout/", CheckoutView.as_view(), name="student-checkout"),
    path("student/live-classes/requests/", LiveClassRequestView.as_view(), name="live-class-requests"),
    path("tutor/bookings/<str:reference>/answer/", TutorBookingAnswerView.as_view(), name="tutor-booking-answer"),
    path("student/live-classes/checkout/", LiveClassCheckoutView.as_view(), name="live-class-checkout"),
    path("student/video-requests/", VideoRequestListView.as_view(), name="video-request-list"),
    path("student/video-requests/checkout/", VideoRequestCheckoutView.as_view(), name="video-request-checkout"),
    path(
        "student/video-requests/<str:reference>/",
        VideoRequestStatusView.as_view(),
        name="video-request-status",
    ),
    path(
        "student/video-requests/<str:reference>/checkout/",
        VideoRequestCheckoutResumeView.as_view(),
        name="video-request-checkout-resume",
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
    path("student/live-classes/bookings/", StudentUpcomingClassesView.as_view(), name="student-upcoming-classes"),
    path(
        "tutor/bookings/<str:reference>/zoom-link/",
        TutorBookingZoomLinkView.as_view(),
        name="tutor-booking-zoom-link",
    ),
    path(
        "student/live-classes/bookings/<str:reference>/",
        LiveClassBookingStatusView.as_view(),
        name="live-class-booking-status",
    ),
    path(
        "student/live-classes/bookings/<str:reference>/checkout/",
        LiveClassCheckoutResumeView.as_view(),
        name="live-class-checkout-resume",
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
