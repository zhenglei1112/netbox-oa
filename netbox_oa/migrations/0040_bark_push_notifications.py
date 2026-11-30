import datetime
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("netbox_oa", "0039_workorderledger"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="MaintenancePushPreference",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("enabled", models.BooleanField(default=False, verbose_name="启用消息推送")),
                (
                    "bark_device_key",
                    models.CharField(blank=True, max_length=255, verbose_name="Bark 设备 Key"),
                ),
                ("window_enabled", models.BooleanField(default=False, verbose_name="限制推送时段")),
                (
                    "window_start",
                    models.TimeField(default=datetime.time(8, 30), verbose_name="允许推送开始时间"),
                ),
                (
                    "window_end",
                    models.TimeField(default=datetime.time(18, 0), verbose_name="允许推送结束时间"),
                ),
                (
                    "delay_outside_window",
                    models.BooleanField(default=True, verbose_name="禁止时段结束后延迟推送"),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="oa_push_preference",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="用户",
                    ),
                ),
            ],
            options={
                "verbose_name": "消息推送设置",
                "verbose_name_plural": "消息推送设置",
            },
        ),
        migrations.CreateModel(
            name="MaintenancePushDelivery",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "reason",
                    models.CharField(
                        choices=[
                            ("assigned", "节点流转"),
                            ("returned", "退回补正"),
                            ("transferred", "任务转办"),
                        ],
                        default="assigned",
                        max_length=20,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "待发送"),
                            ("sent", "已发送"),
                            ("skipped", "已跳过"),
                            ("failed", "发送失败"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=20,
                    ),
                ),
                ("title", models.CharField(max_length=200)),
                ("body", models.TextField()),
                ("url", models.CharField(blank=True, max_length=500)),
                ("scheduled_for", models.DateTimeField(db_index=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "task",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="push_deliveries",
                        to="netbox_oa.maintenancetask",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="oa_push_deliveries",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "消息推送记录",
                "verbose_name_plural": "消息推送记录",
                "ordering": ("scheduled_for", "pk"),
            },
        ),
    ]
