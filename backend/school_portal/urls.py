from django.contrib.auth.views import LogoutView
from django.urls import path

from . import learner_views, payfast, views

app_name = "school_portal"
urlpatterns = [
    path("", views.home, name="home"),
    path("register/", views.register, name="register"),
    path("directory/", views.directory_search, name="directory-search"),
    path("access-request/", views.member_request, name="member-request"),
    path("<uuid:pk>/approve-member/<int:member_id>/", views.member_approve, name="member-approve"),
    path("learners/setup/", learner_views.setup, name="learner-setup"),
    path("learners/login/", learner_views.sign_in, name="learner-login"),
    path("learners/logout/", learner_views.sign_out, name="learner-logout"),
    path("learners/", learner_views.home, name="learner-home"),
    path("staff/verify/", views.staff_mfa, name="staff-mfa"),
    path("login/", views.SchoolLogin.as_view(), name="login"),
    path("logout/", LogoutView.as_view(next_page="school_portal:login"), name="logout"),
    path("verify/<str:token>/", views.verify, name="verify"),
    path("sponsor/<str:token>/", views.sponsor, name="sponsor"),
    path("payments/payfast/notify/", payfast.itn, name="payfast-itn"),
    path("<uuid:pk>/", views.dashboard, name="dashboard"),
    path("<uuid:pk>/upload-template/", views.csv_template, name="template"),
    path("<uuid:pk>/learners/<uuid:learner_id>/setup-link/", views.learner_reissue, name="learner-reissue"),
    path("<uuid:pk>/uploads/<uuid:job_id>/", views.job_view, name="job"),
    path("<uuid:pk>/billing/", views.payments, name="payments"),
    path("<uuid:pk>/billing/<uuid:invoice_id>/", views.invoice, name="invoice"),
]
