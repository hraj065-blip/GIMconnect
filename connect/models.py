import hashlib
import hmac
import secrets
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ImproperlyConfigured
from django.core.validators import MinLengthValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

ENCRYPTED_MESSAGE_PREFIX = "gimenc:v1:"
ENCRYPTED_PII_PREFIX = "gimpii:v1:"


def normalize_email(value):
    return BaseUserManager.normalize_email(value or "").strip().lower()


def email_lookup_for(value):
    """Return a keyed, deterministic lookup token without storing the email."""
    key = getattr(settings, "DJANGO_PII_LOOKUP_KEY", "")
    if not key:
        raise ImproperlyConfigured(
            "DJANGO_PII_LOOKUP_KEY must be set before account data can be read or written."
        )
    normalized = normalize_email(value)
    return hmac.new(key.encode("utf-8"), normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def _pii_fernet():
    key = getattr(settings, "DJANGO_PII_ENCRYPTION_KEY", "")
    if not key:
        raise ImproperlyConfigured(
            "DJANGO_PII_ENCRYPTION_KEY must be set to encrypt account names and email addresses."
        )
    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured(
            "DJANGO_PII_ENCRYPTION_KEY is not a valid Fernet key."
        ) from exc


def encrypt_pii(value):
    if value in (None, ""):
        return value
    value = str(value)
    fernet = _pii_fernet()
    if value.startswith(ENCRYPTED_PII_PREFIX):
        token = value[len(ENCRYPTED_PII_PREFIX):]
        try:
            fernet.decrypt(token.encode("utf-8")).decode("utf-8")
            return value
        except (InvalidToken, UnicodeDecodeError):
            # A user may enter text that resembles our marker. Encrypt it
            # unless it is a valid token created by this encryption key.
            pass
    token = fernet.encrypt(value.encode("utf-8")).decode("utf-8")
    return f"{ENCRYPTED_PII_PREFIX}{token}"


def decrypt_pii(value):
    if value in (None, ""):
        return value
    if not value.startswith(ENCRYPTED_PII_PREFIX):
        raise ImproperlyConfigured(
            "Plaintext account data was found in an encrypted field. Run the account-privacy migration."
        )
    token = value[len(ENCRYPTED_PII_PREFIX):]
    try:
        return _pii_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise ImproperlyConfigured(
            "Account data could not be decrypted. Check DJANGO_PII_ENCRYPTION_KEY."
        ) from exc


class PIIEncryptedFieldMixin:
    """Encrypt a clear value on write and decrypt it after database reads."""

    def db_type(self, connection):
        # Fernet's base64 token is longer than the corresponding clear value.
        return self.pii_db_type

    pii_db_type = "varchar(512)"

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if hasattr(value, "name"):
            value = value.name
        return encrypt_pii(value)

    def from_db_value(self, value, expression, connection):
        return decrypt_pii(value)


class PIIEncryptedCharField(PIIEncryptedFieldMixin, models.CharField):
    pass


class PIIEncryptedEmailField(PIIEncryptedFieldMixin, models.EmailField):
    pass


class PIIEncryptedTextField(PIIEncryptedFieldMixin, models.TextField):
    pii_db_type = "text"


class PIIEncryptedImageField(PIIEncryptedFieldMixin, models.ImageField):
    pass


def _message_fernet():
    key = getattr(settings, "DJANGO_ENCRYPTION_KEY", "")
    if not key:
        raise ImproperlyConfigured("DJANGO_ENCRYPTION_KEY must be set to encrypt chat messages.")
    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured("DJANGO_ENCRYPTION_KEY is not a valid Fernet key.") from exc


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Email is required")
        email = normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("email_verified", True)
        extra_fields.setdefault("onboarding_complete", True)
        if extra_fields.get("is_staff") is not True or extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_staff=True and is_superuser=True")
        return self._create_user(email, password, **extra_fields)

    def get_by_natural_key(self, username):
        return self.get(email_lookup=email_lookup_for(username))


class User(AbstractUser):
    class Gender(models.TextChoices):
        MAN = "M", "Man"
        WOMAN = "F", "Woman"

    username = None
    email = PIIEncryptedEmailField(max_length=254, unique=True)
    email_lookup = models.CharField(max_length=64, unique=True, editable=False)
    display_name = PIIEncryptedCharField(max_length=80)
    first_name = PIIEncryptedCharField(max_length=150, blank=True)
    last_name = PIIEncryptedCharField(max_length=150, blank=True)
    mockup_fun_name = PIIEncryptedCharField(
        max_length=48,
        blank=True,
        help_text="Optional anonymous display name shown before identity reveal.",
    )
    anonymous_intro = PIIEncryptedTextField(
        blank=True,
        help_text="Optional short anonymous intro shown before identity reveal. Maximum 60 words.",
    )
    gender = models.CharField(max_length=1, choices=Gender.choices)
    photo = PIIEncryptedImageField(upload_to="verification_photos/%Y/%m/", blank=True)
    email_verified = models.BooleanField(default=False)
    onboarding_complete = models.BooleanField(default=False)
    request_available_at = models.DateTimeField(default=timezone.now)
    last_active_at = models.DateTimeField(default=timezone.now)
    suspended_until = models.DateTimeField(null=True, blank=True)
    is_blocked = models.BooleanField(default=False)
     
    is_available = models.BooleanField(
        default=True,
        help_text=(
            "User-controlled pause switch. When False the user is excluded from "
            "new matching but existing active connections are unaffected."
        ),
    )
 
# ─────────────────────────────────────────────────────────────────────────────
# is_eligible does NOT change.
#to commmit
# is_available is intentionally separate from is_eligible so that:
#   - The dashboard status pill still reads "Ready to connect" (not
#     "Verification pending") when a verified user voluntarily pauses.
#   - Eligibility = verification status. Availability = user preference.
#
# The services layer enforces is_available explicitly (see services patch).
# ─────────────────────────────────────────────────────────────────────────────
 

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["display_name", "gender"]
    objects = UserManager()

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if update_fields is None or "email" in update_fields:
            self.email = normalize_email(self.email)
            self.email_lookup = email_lookup_for(self.email)
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"email_lookup"}
        super().save(*args, **kwargs)

    def __str__(self):
        return f"GIM member #{self.pk}" if self.pk else "GIM member"

    @property
    def is_suspended(self):
        return bool(self.suspended_until and self.suspended_until > timezone.now())

    @property
    def is_eligible(self):
        """
        Gate that controls whether a user can enter the matching pool.

        Both genders → email verified + onboarding complete + not blocked/suspended.
        Photo is entirely optional for both men and women and never blocks eligibility.
        """
        # Photo is optional for both genders and never blocks eligibility.
        # Men enter the pool on email verification + onboarding, same as women.
        if getattr(settings, "ENABLE_AUTOPAUSE_FEATURE", True):
            inactive_before = timezone.now() - timedelta(days=45)
            if self.last_active_at < inactive_before:
                return False

        return (
            self.email_verified
            and self.onboarding_complete
            and not self.is_blocked
            and not self.is_suspended
        )

    @property
    def connection_cap(self):
        return 2 if self.gender == self.Gender.MAN else 5

    def active_connections(self):
        lookup = Q(man=self) if self.gender == self.Gender.MAN else Q(woman=self)
        return Connection.objects.filter(lookup, status=Connection.Status.ACTIVE)

    @property
    def anonymous_display_name(self):
        return self.mockup_fun_name.strip() or "Anonymous connection"


class EmailOTP(models.Model):
    email = PIIEncryptedEmailField(max_length=254)
    email_lookup = models.CharField(max_length=64)
    code = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["email_lookup", "code"],
                name="connect_otp_hash_code_idx",
            ),
        ]

    def __str__(self):
        return f"Email verification code #{self.pk}"

    @classmethod
    def issue(cls, email):
        return cls.objects.create(
            email=normalize_email(email),
            email_lookup=email_lookup_for(email),
            code=f"{secrets.randbelow(1_000_000):06d}",
            expires_at=timezone.now() + timedelta(minutes=10),
        )

    @property
    def is_valid(self):
        return not self.used_at and self.expires_at > timezone.now()


class ConnectionRequest(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Waiting in lobby"
        MATCHED = "matched", "Matched"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired and refunded"

    requester = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="connection_requests"
    )
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.QUEUED
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    matched_connection = models.OneToOneField(
        "Connection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_request",
    )

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["requester", "status"]),
        ]

    def __str__(self):
        return f"Request({self.requester} — {self.get_status_display()})"


class Connection(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        ENDED = "ended", "Ended"
        EXPIRED = "expired", "Expired"

    man = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="connections_as_man"
    )
    woman = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="connections_as_woman"
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.ACTIVE
    )
    established_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ended_connections",
    )
    identities_revealed = models.BooleanField(default=False)
    revealed_at = models.DateTimeField(null=True, blank=True)
    reveal_cooldown_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-established_at"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(man=models.F("woman")),
                name="connection_users_must_differ",
            )
        ]
        indexes = [
            models.Index(fields=["man", "status"]),
            models.Index(fields=["woman", "status"]),
        ]

    def __str__(self):
        return f"Connection #{self.pk}: {self.man} / {self.woman} [{self.status}]"

    def other_user(self, user):
        return self.woman if user.pk == self.man_id else self.man

    def includes(self, user):
        return user.pk in {self.man_id, self.woman_id}


class Message(models.Model):
    connection = models.ForeignKey(
        Connection, on_delete=models.CASCADE, related_name="chat_messages"
    )
    sender = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="sent_messages"
    )
    reply_to = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        related_name="replies",
        null=True,
        blank=True,
    )
    body = models.TextField(validators=[MinLengthValidator(1)], max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["connection", "created_at"]),
            models.Index(fields=["connection", "id"]), # Highly optimized for delta polling logic
        ]

    def __str__(self):
        return f"Msg #{self.pk} in Connection #{self.connection_id} by {self.sender}"

    def save(self, *args, **kwargs):
        if self.body and not self.body.startswith(ENCRYPTED_MESSAGE_PREFIX):
            token = _message_fernet().encrypt(self.body.encode("utf-8")).decode("utf-8")
            self.body = f"{ENCRYPTED_MESSAGE_PREFIX}{token}"
        super().save(*args, **kwargs)

    @property
    def get_body(self):
        if not self.body:
            return ""
        if not self.body.startswith(ENCRYPTED_MESSAGE_PREFIX):
            return self.body

        token = self.body[len(ENCRYPTED_MESSAGE_PREFIX):]
        try:
            return _message_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
        except (InvalidToken, ImproperlyConfigured, UnicodeDecodeError):
            return "[Message unavailable]"


class RevealRequest(models.Model):
    class Status(models.TextChoices):
        PENDING_PARTNER = "pending_partner", "Waiting for partner"
        AWAITING_WOMAN = "awaiting_woman", "Waiting for woman to reconfirm"
        WINDOW_OPEN = "window_open", "Photo review window open"
        REJECTED = "rejected", "Rejected by partner"
        CANCELLED = "cancelled", "Cancelled during photo window"
        REVEALED = "revealed", "Revealed"

    connection = models.ForeignKey(
        Connection, on_delete=models.CASCADE, related_name="reveal_requests"
    )
    requester = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="reveal_requests"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING_PARTNER
    )
    created_at = models.DateTimeField(auto_now_add=True)
    partner_responded_at = models.DateTimeField(null=True, blank=True)
    window_opened_at = models.DateTimeField(null=True, blank=True)
    window_expires_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["connection", "status"]),
        ]

    def __str__(self):
        return f"Reveal #{self.pk} on Connection #{self.connection_id} [{self.status}]"


class Block(models.Model):
    blocker = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="blocks_made"
    )
    blocked = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="blocks_received"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["blocker", "blocked"], name="unique_block_pair"
            ),
        ]

    def __str__(self):
        return f"{self.blocker} blocked {self.blocked}"


class Report(models.Model):
    class Severity(models.TextChoices):
        STANDARD = "standard", "Standard"
        SEVERE = "severe", "Severe / immediate safety concern"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        REVIEWED = "reviewed", "Reviewed"
        DISMISSED = "dismissed", "Dismissed"

    reporter = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="reports_made"
    )
    reported_user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="reports_received"
    )
    connection = models.ForeignKey(
        Connection, on_delete=models.SET_NULL, null=True, related_name="reports"
    )
    reason = models.TextField(max_length=2000)
    severity = models.CharField(
        max_length=10, choices=Severity.choices, default=Severity.STANDARD
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.OPEN
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["reporter", "connection"], name="one_report_per_connection"
            ),
        ]

    def __str__(self):
        return f"Report #{self.pk}: {self.reporter} → {self.reported_user} [{self.severity}]"


class PushDevice(models.Model):
    class Platform(models.TextChoices):
        ANDROID = "android", "Android"

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="push_devices"
    )
    token = models.CharField(max_length=512, unique=True)
    platform = models.CharField(
        max_length=20, choices=Platform.choices, default=Platform.ANDROID
    )
    device_id = models.CharField(max_length=128, blank=True)
    app_version = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [
            models.Index(fields=["user", "is_active"]),
            models.Index(fields=["token"]),
        ]

    def __str__(self):
        return f"{self.get_platform_display()} push device for {self.user}"
