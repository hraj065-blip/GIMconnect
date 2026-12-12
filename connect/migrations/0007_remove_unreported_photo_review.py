from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("connect", "0006_encrypt_account_identity")]

    operations = [
        migrations.RemoveField(
            model_name="user",
            name="photo_status",
        ),
    ]
