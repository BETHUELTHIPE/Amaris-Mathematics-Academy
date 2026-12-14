import hashlib

from django import forms
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils.cache import add_never_cache_headers
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .activity import ActivityLogger
from .billing import current_paid_seat
from .learner_setup import InvalidSetupLink, enabled, redeem
from .models import LearnerEnrollment
from .views import _limit

BACKEND = "school_portal.learner_auth.SchoolLearnerBackend"


class ClaimForm(forms.Form):
    setup_token = forms.CharField(min_length=43, max_length=43, strip=False, widget=forms.HiddenInput)
    password = forms.CharField(
        min_length=14, max_length=128, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )
    repeat_password = forms.CharField(
        min_length=14, max_length=128, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )
    accept_terms = forms.BooleanField(required=False, label="If I am an adult, I accept the learner access terms.")

    def clean(self):
        data = super().clean()
        if data.get("password") and data.get("repeat_password") and data["password"] != data["repeat_password"]:
            self.add_error("repeat_password", "The passwords did not match.")
        return data


class LearnerSignInForm(forms.Form):
    username = forms.CharField(
        label="Learner email or username", max_length=254, widget=forms.TextInput(attrs={"autocomplete": "username"})
    )
    password = forms.CharField(
        max_length=128, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )


def _private(request, template, **context):
    response = render(request, f"school_portal/{template}.html", context)
    add_never_cache_headers(response)
    response["Referrer-Policy"] = "same-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _enabled():
    if not enabled():
        raise Http404


@sensitive_post_parameters("setup_token", "password", "repeat_password")
@require_http_methods(["GET", "POST"])
def setup(request):
    _enabled()
    if request.method == "POST" and not _limit(request, "learner-setup", 120):
        return HttpResponse("Please try again later.", status=429)
    form = ClaimForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            account = redeem(
                raw=form.cleaned_data["setup_token"],
                password=form.cleaned_data["password"],
                accept_terms=form.cleaned_data["accept_terms"],
            )
        except InvalidSetupLink:
            form.add_error(None, "This link is invalid, expired, or already used. Ask your school for a fresh link.")
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return _private(request, "learner_setup_done", username=account.username)
    return _private(request, "learner_setup", form=form)


@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def sign_in(request):
    _enabled()
    form = LearnerSignInForm(request.POST or None)
    if request.method == "POST":
        if not _limit(request, "learner-login", 120):
            return HttpResponse("Please try again later.", status=429)
        if form.is_valid():
            values = form.cleaned_data
            identity = hashlib.sha256(values["username"].casefold().encode()).hexdigest()[:24]
            if not _limit(request, f"learner-login-{identity}", 8):
                return HttpResponse("Please try again later.", status=429)
            user = authenticate(request, school_learner=True, **values)
            if user is not None and getattr(user, "backend", None) == BACKEND:
                login(request, user)
                ActivityLogger.learner_session(user=user, event_type="login")
                return redirect("school_portal:learner-home")
            form.add_error(None, "Could not sign in. Check your details and ask your school about access.")
    return _private(request, "learner_login", form=form)


@require_http_methods(["GET"])
def home(request):
    _enabled()
    if not request.user.is_authenticated or request.session.get("_auth_user_backend") != BACKEND:
        return redirect("school_portal:learner-login")
    learner = LearnerEnrollment.objects.filter(account=request.user).select_related("school", "grade").first()
    if not learner:
        raise Http404
    from .school_academy_views import academy_visible

    paid = current_paid_seat(learner)
    return _private(request, "learner_home", learner=learner, paid=paid, show_academy=paid and academy_visible(learner))


@require_http_methods(["POST"])
def sign_out(request):
    _enabled()
    if request.session.get("_auth_user_backend") == BACKEND:
        ActivityLogger.learner_session(user=request.user, event_type="logout")
        logout(request)
    return redirect("school_portal:learner-login")
