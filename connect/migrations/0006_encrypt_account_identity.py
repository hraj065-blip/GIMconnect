from django.db import migrations, models

import connect.models


def widen_pii_columns(apps, schema_editor):
    """Make room for encrypted tokens before writing them to the legacy columns."""
    connection = schema_editor.connection
    if connection.vendor == "sqlite":
        # SQLite does not enforce VARCHAR length limits. The AlterField
        # operations below establish the final field metadata.
        return
    if connection.vendor != "postgresql":
        raise RuntimeError(
            "Account identity encryption currently requires PostgreSQL or SQLite."
        )

    quote = schema_editor.quote_name
    widened_columns = {
        "connect_user": (
            "email",
            "display_name",
            "first_name",
            "last_name",
            "mockup_fun_name",
            "photo",
        ),
        "connect_emailotp": ("email",),
    }
    for table_name, column_names in widened_columns.items():
        alterations = ", ".join(
            f"ALTER COLUMN {quote(column_name)} TYPE varchar(512)"
            for column_name in column_names
        )
        schema_editor.execute(
            f"ALTER TABLE {quote(table_name)} {alterations}"
        )


def encrypt_existing_pii(apps, schema_editor):
    User = apps.get_model("connect", "User")
    EmailOTP = apps.get_model("connect", "EmailOTP")
    alias = schema_editor.connection.alias

    # Detect case-insensitive duplicates before changing any rows. The new
    # keyed lookup is canonicalized, so these accounts would otherwise collide.
    seen = {}
    for user in User.objects.using(alias).only("pk", "email").iterator():
        lookup = connect.models.email_lookup_for(user.email)
        if lookup in seen:
            raise RuntimeError(
                "Cannot encrypt account data: duplicate normalized emails exist "
                f"for user IDs {seen[lookup]} and {user.pk}. Resolve the duplicate first."
            )
        seen[lookup] = user.pk

    for user in User.objects.using(alias).all().iterator():
        email = user.email
        photo_path = user.photo.name if user.photo else ""
        User.objects.using(alias).filter(pk=user.pk).update(
            email=connect.models.encrypt_pii(email),
            email_lookup=connect.models.email_lookup_for(email),
            display_name=connect.models.encrypt_pii(user.display_name),
            first_name=connect.models.encrypt_pii(user.first_name),
            last_name=connect.models.encrypt_pii(user.last_name),
            mockup_fun_name=connect.models.encrypt_pii(user.mockup_fun_name),
            anonymous_intro=connect.models.encrypt_pii(user.anonymous_intro),
            photo=connect.models.encrypt_pii(photo_path),
        )

    for otp in EmailOTP.objects.using(alias).all().iterator():
        email = otp.email
        EmailOTP.objects.using(alias).filter(pk=otp.pk).update(
            email=connect.models.encrypt_pii(email),
            email_lookup=connect.models.email_lookup_for(email),
        )


def replace_legacy_verification_session_emails(apps, schema_editor):
    Session = apps.get_model("sessions", "Session")
    from django.contrib.sessions.backends.db import SessionStore

    alias = schema_editor.connection.alias
    session_store = SessionStore()
    for session in Session.objects.using(alias).all().iterator():
        data = session_store.decode(session.session_data)
        email = data.pop("verification_email", None)
        if not email:
            continue
        data["verification_email_lookup"] = connect.models.email_lookup_for(email)
        Session.objects.using(alias).filter(pk=session.pk).update(
            session_data=session_store.encode(data)
        )


class Migration(migrations.Migration):
    # This migration intentionally has no reverse data operation: reversing it
    # would put clear names and email addresses back into the database.
    dependencies = [
        ("connect", "0005_user_anonymous_persona"),
        ("sessions", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="email_lookup",
            field=models.CharField(max_length=64, null=True),
        ),
        migrations.AddField(
            model_name="emailotp",
            name="email_lookup",
            field=models.CharField(max_length=64, null=True),
        ),
        migrations.RemoveIndex(
            model_name="emailotp",
            name="connect_ema_email_9fb5d0_idx",
        ),
        migrations.RunPython(widen_pii_columns, migrations.RunPython.noop),
        migrations.RunPython(encrypt_existing_pii),
        migrations.RunPython(replace_legacy_verification_session_emails),
        migrations.AlterField(
            model_name="user",
            name="email",
            field=connect.models.PIIEncryptedEmailField(max_length=254, unique=True),
        ),
        migrations.AlterField(
            model_name="user",
            name="email_lookup",
            field=models.CharField(editable=False, max_length=64, unique=True),
        ),
        migrations.AlterField(
            model_name="user",
            name="display_name",
            field=connect.models.PIIEncryptedCharField(max_length=80),
        ),
        migrations.AlterField(
            model_name="user",
            name="mockup_fun_name",
            field=connect.models.PIIEncryptedCharField(
                blank=True,
                help_text="Optional anonymous display name shown before identity reveal.",
                max_length=48,
            ),
        ),
        migrations.AlterField(
            model_name="user",
            name="anonymous_intro",
            field=connect.models.PIIEncryptedTextField(
                blank=True,
                help_text="Optional short anonymous intro shown before identity reveal. Maximum 60 words.",
            ),
        ),
        migrations.AlterField(
            model_name="user",
            name="photo",
            field=connect.models.PIIEncryptedImageField(
                blank=True,
                upload_to="verification_photos/%Y/%m/",
            ),
        ),
        migrations.AlterField(
            model_name="user",
            name="first_name",
            field=connect.models.PIIEncryptedCharField(blank=True, max_length=150),
        ),
        migrations.AlterField(
            model_name="user",
            name="last_name",
            field=connect.models.PIIEncryptedCharField(blank=True, max_length=150),
        ),
        migrations.AlterField(
            model_name="emailotp",
            name="email",
            field=connect.models.PIIEncryptedEmailField(max_length=254),
        ),
        migrations.AlterField(
            model_name="emailotp",
            name="email_lookup",
            field=models.CharField(max_length=64),
        ),
        migrations.AddIndex(
            model_name="emailotp",
            index=models.Index(
                fields=["email_lookup", "code"],
                name="connect_otp_hash_code_idx",
            ),
        ),
    ]
