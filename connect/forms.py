from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm

from .models import Report, User, email_lookup_for, normalize_email


class StyledFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field-input")


class SignupForm(StyledFormMixin, UserCreationForm):
    class Meta:
        model = User
        fields = ("display_name", "email", "gender")

    def clean_email(self):
        email = normalize_email(self.cleaned_data["email"])
        domain = email.rsplit("@", 1)[-1]
        if domain not in settings.GIM_ALLOWED_EMAIL_DOMAINS:
            raise forms.ValidationError("Use your GIM institutional email address.")
        if User.objects.filter(email_lookup=email_lookup_for(email)).exists():
            raise forms.ValidationError("An account with this GIM email already exists.")
        return email



class OTPForm(StyledFormMixin, forms.Form):
    code = forms.CharField(min_length=6, max_length=6, label="Six-digit code")


class LoginForm(StyledFormMixin, AuthenticationForm):
    username = forms.EmailField(label="GIM email")


class EncryptedPasswordResetForm(PasswordResetForm):
    def get_users(self, email):
        users = User._default_manager.filter(
            email_lookup=email_lookup_for(email),
            is_active=True,
        )
        return (user for user in users if user.has_usable_password())


class MessageForm(StyledFormMixin, forms.Form):
    body = forms.CharField(
        max_length=2000,
        label="",
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Write a message..."}),
    )
    reply_to = forms.IntegerField(required=False, widget=forms.HiddenInput)


class ReportForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Report
        fields = ("severity", "reason")
        widgets = {"reason": forms.Textarea(attrs={"rows": 5, "placeholder": "Describe what happened."})}


class SettingsForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["display_name", "mockup_fun_name", "anonymous_intro", "photo"]
        labels = {
            "display_name": "Your name (private until reveal)",
            "mockup_fun_name": "Anonymous nickname (optional)",
            "anonymous_intro": "Short intro (optional)",
            "photo": "Profile photo (optional)",
        }
        help_texts = {
            "display_name": "Your match sees your name only after you both agree and the photo review is confirmed.",
            "mockup_fun_name": "Your match sees this nickname in chat while your real name stays hidden.",
            "anonymous_intro": "Up to 60 words. Give your match an easy conversation starter.",
            "photo": "It may be shared during the reveal flow.",
        }
        widgets = {
            "anonymous_intro": forms.Textarea(attrs={"rows": 4, "placeholder": "A tiny anonymous intro, if you want one."}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["photo"].widget.attrs.update({
            "accept": "image/*",
        })

    def clean_mockup_fun_name(self):
        return self.cleaned_data.get("mockup_fun_name", "").strip()

    def clean_anonymous_intro(self):
        value = self.cleaned_data.get("anonymous_intro", "").strip()
        if len(value.split()) > 60:
            raise forms.ValidationError("Keep your anonymous intro to 60 words or fewer.")
        return value
