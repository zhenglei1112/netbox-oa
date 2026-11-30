from datetime import datetime, time
from io import StringIO
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from users.models import Group

from netbox_oa import maintenance_push as push
from netbox_oa import maintenance_services as services
from netbox_oa.models import (
    MaintenancePushDelivery,
    MaintenancePushPreference,
)
from netbox_oa.tests.test_maintenance import sign_draft, sign_task
from tests.support.contracts.models import Contract, ContractType, ServiceProvider
from tests.support.dcim.models import Region


def _grant(user, app_label, *codenames):
    perms = Permission.objects.filter(
        content_type__app_label=app_label, codename__in=codenames
    )
    user.user_permissions.add(*perms)


def _aware(year, month, day, hour, minute):
    return timezone.make_aware(
        datetime(year, month, day, hour, minute),
        timezone.get_current_timezone(),
    )


class PushWindowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="window_user", password="p")

    def test_disabled_window_allows_any_time(self):
        pref = MaintenancePushPreference(
            user=self.user, enabled=True, bark_device_key="key1", window_enabled=False
        )
        self.assertTrue(push.in_push_window(pref, now=_aware(2026, 11, 27, 3, 0)))

    def test_daytime_window_and_next_start(self):
        pref = MaintenancePushPreference(
            user=self.user,
            enabled=True,
            bark_device_key="key1",
            window_enabled=True,
            window_start=time(8, 30),
            window_end=time(18, 0),
        )
        self.assertTrue(push.in_push_window(pref, now=_aware(2026, 11, 27, 8, 30)))
        self.assertTrue(push.in_push_window(pref, now=_aware(2026, 11, 27, 17, 59)))
        self.assertFalse(push.in_push_window(pref, now=_aware(2026, 11, 27, 18, 0)))
        self.assertFalse(push.in_push_window(pref, now=_aware(2026, 11, 27, 7, 15)))

        self.assertEqual(
            push.next_window_start(pref, now=_aware(2026, 11, 27, 7, 15)),
            _aware(2026, 11, 27, 8, 30),
        )
        self.assertEqual(
            push.next_window_start(pref, now=_aware(2026, 11, 27, 19, 45)),
            _aware(2026, 11, 28, 8, 30),
        )

    def test_overnight_window_and_next_start(self):
        pref = MaintenancePushPreference(
            user=self.user,
            enabled=True,
            bark_device_key="key1",
            window_enabled=True,
            window_start=time(20, 0),
            window_end=time(8, 0),
        )
        self.assertTrue(push.in_push_window(pref, now=_aware(2026, 11, 27, 23, 0)))
        self.assertTrue(push.in_push_window(pref, now=_aware(2026, 11, 28, 2, 0)))
        self.assertFalse(push.in_push_window(pref, now=_aware(2026, 11, 27, 10, 0)))
        self.assertEqual(
            push.next_window_start(pref, now=_aware(2026, 11, 27, 10, 0)),
            _aware(2026, 11, 27, 20, 0),
        )


class MaintenancePushWorkflowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.requester = User.objects.create_user(
            username="req", first_name="张", last_name="三", password="p"
        )
        self.reviewer_a = User.objects.create_user(username="rev_a", password="p")
        self.reviewer_b = User.objects.create_user(username="rev_b", password="p")
        self.dept_approver = User.objects.create_user(username="dept", password="p")
        self.admin = User.objects.create_superuser(username="admin", email="a@test", password="p")

        self.reviewer_group = Group.objects.create(name="复核组")
        self.dept_group = Group.objects.create(name="部门审核组")
        self.senior_group = Group.objects.create(name="公司审批组")
        # Include requester in reviewer_group to ensure self-approval exclusion works.
        self.requester.groups.add(self.reviewer_group)
        self.reviewer_a.groups.add(self.reviewer_group)
        self.reviewer_b.groups.add(self.reviewer_group)
        self.dept_approver.groups.add(self.dept_group)

        for user in (self.requester, self.reviewer_a, self.reviewer_b, self.dept_approver):
            _grant(
                user,
                "netbox_oa",
                "view_maintenancepolicy",
                "add_maintenanceorder",
                "view_maintenanceorder",
                "change_maintenanceorder",
                "view_maintenancetask",
                "change_maintenancetask",
                "add_maintenancedocument",
                "view_maintenancedocument",
            )
            _grant(user, "netbox_contract", "view_contract")
            _grant(user, "dcim", "view_region")

        self.policy = services.save_policy(
            actor=self.admin,
            name="测试维护流程",
            groups={
                "reviewer": self.reviewer_group.pk,
                "department": self.dept_group.pk,
                "senior": self.senior_group.pk,
            },
            is_default=True,
        )
        provider = ServiceProvider.objects.create(name="华光代维")
        ctype = ContractType.objects.create(name="维护")
        region = Region.objects.create(name="北京")
        self.contract = Contract.objects.create(
            name="2026维护合同",
            number="HT-2026-001",
            external_party_object=provider,
            contract_type=ctype,
            custom_field_data={"ProvincesOfResources": [region.pk]},
        )

    def _create_draft_order(self):
        order = services.create_order(
            actor=self.requester,
            policy=self.policy,
            contract_id=self.contract.pk,
            service_type=["fiber"],
            service_location="北京机房",
            requirements="巡检维护",
        )
        sign_draft(order, self.requester)
        return order

    @patch("netbox_oa.maintenance_push.send_bark_message")
    def test_start_complete_return_and_transfer_trigger_bark_push(self, mock_send):
        MaintenancePushPreference.objects.create(
            user=self.requester, enabled=True, bark_device_key="req_key"
        )
        MaintenancePushPreference.objects.create(
            user=self.reviewer_a, enabled=True, bark_device_key="rev_a_key"
        )
        MaintenancePushPreference.objects.create(
            user=self.reviewer_b, enabled=False, bark_device_key="rev_b_key"
        )
        MaintenancePushPreference.objects.create(
            user=self.dept_approver, enabled=True, bark_device_key="dept_key"
        )

        order = self._create_draft_order()
        with self.captureOnCommitCallbacks(execute=True):
            services.start_order(pk=order.pk, actor=self.requester)

        # Only reviewer_a should receive push (requester is excluded, reviewer_b disabled).
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(mock_send.call_args.kwargs["device_key"], "rev_a_key")
        self.assertIn("工单复核", mock_send.call_args.kwargs["title"])
        self.assertIn(order.number, mock_send.call_args.kwargs["body"])

        # Enable reviewer_b and transfer task from reviewer_a to reviewer_b.
        MaintenancePushPreference.objects.filter(user=self.reviewer_b).update(enabled=True)
        task = order.tasks.get(status="pending")
        mock_send.reset_mock()
        with self.captureOnCommitCallbacks(execute=True):
            services.transfer_task(
                pk=task.pk,
                actor=self.reviewer_a,
                user_id=self.reviewer_b.pk,
                comment="请协助复核",
            )
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(mock_send.call_args.kwargs["device_key"], "rev_b_key")
        self.assertIn("转办待办", mock_send.call_args.kwargs["title"])

        # Return task sends push back to requester.
        mock_send.reset_mock()
        with self.captureOnCommitCallbacks(execute=True):
            services.return_task(pk=task.pk, actor=self.reviewer_b, comment="请补充材料")
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(mock_send.call_args.kwargs["device_key"], "req_key")
        self.assertIn("退回补正", mock_send.call_args.kwargs["title"])

        # Next node after order_review approval notifies dept_approver.
        mock_send.reset_mock()
        order2 = self._create_draft_order()
        with self.captureOnCommitCallbacks(execute=True):
            services.start_order(pk=order2.pk, actor=self.requester)
        mock_send.reset_mock()
        review_task = order2.tasks.get(status="pending")
        sign_task(review_task, signer=self.reviewer_a)
        with self.captureOnCommitCallbacks(execute=True):
            services.complete_task(pk=review_task.pk, actor=self.reviewer_a, comment="同意")
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(mock_send.call_args.kwargs["device_key"], "dept_key")
        self.assertIn("工单部门审核", mock_send.call_args.kwargs["title"])

    @patch("netbox_oa.maintenance_push.send_bark_message")
    def test_delay_outside_window_and_flush_when_due(self, mock_send):
        MaintenancePushPreference.objects.create(
            user=self.reviewer_a,
            enabled=True,
            bark_device_key="rev_a_key",
            window_enabled=True,
            window_start=time(9, 0),
            window_end=time(18, 0),
            delay_outside_window=True,
        )
        MaintenancePushPreference.objects.create(
            user=self.reviewer_b,
            enabled=True,
            bark_device_key="rev_b_key",
            window_enabled=True,
            window_start=time(9, 0),
            window_end=time(18, 0),
            delay_outside_window=False,
        )
        order = self._create_draft_order()
        services.start_order(pk=order.pk, actor=self.requester)
        task = order.tasks.get(status="pending")

        quiet_time = _aware(2026, 11, 27, 22, 30)
        deliveries = push.schedule_task_notifications(
            task.pk, actor_id=self.requester.pk, reason="assigned", now=quiet_time
        )
        # reviewer_b has delay disabled, so only reviewer_a is queued.
        self.assertEqual(len(deliveries), 1)
        delivery = deliveries[0]
        self.assertEqual(delivery.user, self.reviewer_a)
        self.assertEqual(delivery.status, "pending")
        self.assertEqual(delivery.scheduled_for, _aware(2026, 11, 28, 9, 0))
        mock_send.assert_not_called()

        # Before 09:00 nothing is sent.
        early = push.flush_due_deliveries(now=_aware(2026, 11, 28, 8, 59))
        self.assertEqual(early["sent"], 0)
        mock_send.assert_not_called()

        # At 09:00 management command flushes the delayed push.
        out = StringIO()
        with patch(
            "netbox_oa.maintenance_push.timezone.now",
            return_value=_aware(2026, 11, 28, 9, 0),
        ):
            call_command("flush_oa_push_notifications", stdout=out)
        self.assertIn("已发送 1", out.getvalue())
        self.assertEqual(mock_send.call_count, 1)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "sent")
        self.assertIsNotNone(delivery.sent_at)

    @patch("netbox_oa.maintenance_push.send_bark_message")
    def test_delayed_push_skips_when_task_already_completed(self, mock_send):
        MaintenancePushPreference.objects.create(
            user=self.reviewer_a,
            enabled=True,
            bark_device_key="rev_a_key",
            window_enabled=True,
            window_start=time(9, 0),
            window_end=time(18, 0),
            delay_outside_window=True,
        )
        order = self._create_draft_order()
        services.start_order(pk=order.pk, actor=self.requester)
        task = order.tasks.get(status="pending")

        deliveries = push.schedule_task_notifications(
            task.pk,
            actor_id=self.requester.pk,
            reason="assigned",
            now=_aware(2026, 11, 27, 21, 0),
        )
        # Another group member handles the task before the push window opens.
        sign_task(task, signer=self.reviewer_b)
        services.complete_task(pk=task.pk, actor=self.reviewer_b, comment="已处理")

        summary = push.flush_due_deliveries(now=_aware(2026, 11, 28, 9, 0))
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["sent"], 0)
        mock_send.assert_not_called()
        delivery = MaintenancePushDelivery.objects.get(pk=deliveries[0].pk)
        self.assertEqual(delivery.status, "skipped")

    def test_rq_queue_uses_enqueue_and_enqueue_at_when_available(self):
        MaintenancePushPreference.objects.create(
            user=self.reviewer_a,
            enabled=True,
            bark_device_key="rev_a_key",
            window_enabled=True,
            window_start=time(9, 0),
            window_end=time(18, 0),
            delay_outside_window=True,
        )
        order = self._create_draft_order()
        services.start_order(pk=order.pk, actor=self.requester)
        task = order.tasks.get(status="pending")

        fake_queue = MagicMock()
        with patch("netbox_oa.maintenance_push._get_rq_queue", return_value=fake_queue):
            push.schedule_task_notifications(
                task.pk,
                actor_id=self.requester.pk,
                reason="assigned",
                now=_aware(2026, 11, 27, 10, 0),
            )
            fake_queue.enqueue.assert_called_once()

            fake_queue.reset_mock()
            push.schedule_task_notifications(
                task.pk,
                actor_id=self.requester.pk,
                reason="assigned",
                now=_aware(2026, 11, 27, 22, 0),
            )
            fake_queue.enqueue_at.assert_called_once()
            scheduled_arg = fake_queue.enqueue_at.call_args.args[0]
            self.assertEqual(scheduled_arg, _aware(2026, 11, 28, 9, 0))


class PushPreferenceViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="pref_user", password="p")
        _grant(self.user, "netbox_oa", "view_maintenanceorder")
        self.client = Client()
        self.client.force_login(self.user)
        self.url = reverse("plugins:netbox_oa:maintenance_push_preference")

    @override_settings(
        PLUGINS_CONFIG={"netbox_oa": {"bark_server_url": "https://bark.example.com"}}
    )
    def test_get_and_save_preference(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "消息推送设置（Bark，仅支持IOS系统）")
        for text in (
            "https://bark.example.com",
            "系统将通过 Bark 推送提醒",
            "在 Bark App 首页",
            "开启后仅在下方允许时段内",
            "在禁止推送时段产生的待办",
        ):
            self.assertNotContains(resp, text)

        # Missing key when enabled fails validation.
        bad = self.client.post(
            self.url,
            {
                "action": "save",
                "enabled": "on",
                "bark_device_key": "",
                "window_start": "08:30",
                "window_end": "18:00",
            },
        )
        self.assertEqual(bad.status_code, 400)
        self.assertContains(bad, "启用消息推送时请填写 Bark 设备 Key", status_code=400)

        # Valid save persists preference.
        ok = self.client.post(
            self.url,
            {
                "action": "save",
                "enabled": "on",
                "bark_device_key": "MyBarkKey123",
                "window_enabled": "on",
                "window_start": "09:00",
                "window_end": "21:30",
                "delay_outside_window": "on",
            },
        )
        self.assertRedirects(ok, self.url)
        pref = MaintenancePushPreference.objects.get(user=self.user)
        self.assertTrue(pref.enabled)
        self.assertEqual(pref.bark_device_key, "MyBarkKey123")
        self.assertTrue(pref.window_enabled)
        self.assertEqual(pref.window_start, time(9, 0))
        self.assertEqual(pref.window_end, time(21, 30))
        self.assertTrue(pref.delay_outside_window)

        # Workbench header shows standard-sized push settings button.
        wb = self.client.get(reverse("plugins:netbox_oa:maintenance_workbench_v2"))
        self.assertEqual(wb.status_code, 200)
        self.assertContains(wb, f'href="{self.url}"')
        self.assertContains(wb, "mdi-bell-ring-outline")

    @patch("netbox_oa.maintenance_push.send_bark_message")
    def test_send_test_push_action(self, mock_send):
        resp = self.client.post(
            self.url,
            {
                "action": "test",
                "bark_device_key": "TestKey999",
                "window_start": "08:30",
                "window_end": "18:00",
            },
        )
        self.assertEqual(resp.status_code, 200)
        mock_send.assert_called_once()
        self.assertEqual(mock_send.call_args.kwargs["device_key"], "TestKey999")
        self.assertContains(resp, "测试推送已发送")

        # Invalid device key returns 400.
        mock_send.reset_mock()
        bad = self.client.post(
            self.url,
            {
                "action": "test",
                "bark_device_key": "https://api.day.app/TestKey999",
                "window_start": "08:30",
                "window_end": "18:00",
            },
        )
        self.assertEqual(bad.status_code, 400)
        mock_send.assert_not_called()
