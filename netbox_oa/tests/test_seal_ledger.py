from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from netbox_oa.models import MaintenanceDocument, MaintenanceSignature, SealLedger
from netbox_oa.tests import test_maintenance


class SealLedgerTests(TestCase):
    setUp = test_maintenance.MaintenanceTests.setUp
    tearDown = test_maintenance.MaintenanceTests.tearDown
    start = test_maintenance.MaintenanceTests.start
    current = test_maintenance.MaintenanceTests.current
    complete = test_maintenance.MaintenanceTests.complete
    upload = test_maintenance.MaintenanceTests.upload

    def url(self):
        return reverse("plugins:netbox_oa:sealledger_list")

    def stamped_document(self, material, version, date, **kwargs):
        return MaintenanceDocument.objects.create(
            order=self.order, material=material, version=version, kind="form",
            uploaded_by=self.actor, electronic_seal={
                "date": date, "approved_by": self.approver.pk, "image": "private-seal-image",
            }, **kwargs,
        )

    def row_ids(self, response):
        self.assertEqual(response.status_code, 200)
        return [row.record.pk for row in response.context["table"].rows]

    def test_company_approval_creates_a_visible_entry_for_the_stamped_version(self):
        self.client.force_login(self.actor)
        self.assertContains(self.client.get(self.url()), "暂无电子公章记录")
        self.start()
        for _ in range(3):
            self.complete()
        document = self.order.documents.get(electronic_seal__date__isnull=False)
        response = self.client.get(self.url())
        self.assertEqual(self.row_ids(response), [document.pk])
        self.assertContains(response, document.get_material_display())
        self.assertContains(response, self.approver.username)
        self.assertContains(response, reverse(
            "plugins:netbox_oa:maintenance_print", args=[document.pk],
        ))
        self.assertNotContains(response, document.electronic_seal["image"])

        filters = QueryDict("material=order&sort=-seal_date&page=1")
        preview_url = reverse(
            "plugins:netbox_oa:maintenance_print", args=[document.pk],
            query={"ledger_query": filters.urlencode()},
        )
        self.assertContains(self.client.get(self.url(), filters), f'href="{preview_url}"')
        return_url = reverse("plugins:netbox_oa:sealledger_list", query=filters)
        preview = self.client.get(preview_url)
        self.assertEqual(preview.context["print_return_url"], return_url)
        self.assertContains(preview, '>关闭</a>')
        self.assertNotContains(preview, "data-close-print-tab")

        direct_preview = self.client.get(reverse(
            "plugins:netbox_oa:maintenance_print", args=[document.pk],
        ))
        self.assertEqual(direct_preview.context["print_return_url"], self.order.get_absolute_url())
        self.assertContains(direct_preview, "data-close-print-tab")

    def test_filters_and_history_exclude_paper_scans_and_unsigned_forms(self):
        older = self.stamped_document("order", 7, "2026-11-01", removed_at=timezone.now())
        newer = self.stamped_document("acceptance", 3, "2026-11-02")
        MaintenanceDocument.objects.create(
            order=self.order, material="order", version=8, kind="scan", is_sealed=True,
            uploaded_by=self.actor,
        )
        self.client.force_login(self.actor)
        response = self.client.get(self.url())
        self.assertEqual(self.row_ids(response), [newer.pk, older.pk])
        self.assertContains(response, "已删除")
        self.assertNotContains(response, "private-seal-image")
        filters = {
            "material": "order", "date_after": "2026-11-01", "date_before": "2026-11-01",
            "q": self.order.contract_number,
        }
        self.assertEqual(self.row_ids(self.client.get(self.url(), filters)), [older.pk])
        self.assertEqual(self.row_ids(self.client.get(self.url(), {"q": "unmatched"})), [])

    def test_stamped_previews_include_published_signatures_without_task_permission(self):
        self.start()
        reader = get_user_model().objects.create_user(username="form_reader")
        reader.user_permissions.set(Permission.objects.filter(codename__in=(
            "view_sealledger", "view_maintenanceorder", "view_maintenancedocument",
        )))
        self.client.force_login(reader)

        for material, approval in (("order", "order_senior_seal"),
                                   ("acceptance", "acceptance_company")):
            with self.subTest(material=material):
                while self.order.steps_snapshot[self.current().position]["key"] != approval:
                    self.complete()
                document = self.order.documents.get(material=material, kind="form")
                url = reverse("plugins:netbox_oa:maintenance_print", args=[document.pk])
                unsigned = self.client.get(url, {"ledger_query": ""})
                self.assertNotContains(unsigned, 'class="handwritten-signature" src="data:')

                self.complete()
                stamped = self.client.get(url, {"ledger_query": ""})
                self.assertContains(stamped, 'class="handwritten-signature" src="data:', count=3)
                self.assertIn("no-store", stamped["Cache-Control"])

                published = MaintenanceSignature.objects.filter(
                    document=document, task__status="completed",
                ).first()
                private_image = reverse(
                    "plugins:netbox_oa:maintenance_signature_image", args=[published.pk],
                )
                self.assertEqual(self.client.get(private_image).status_code, 403)

    def test_separate_permission_and_object_scope_apply_without_granting_detail_access(self):
        document = self.stamped_document("order", 7, "2026-11-01")
        hidden = self.stamped_document("acceptance", 3, "2026-11-02")
        reader = get_user_model().objects.create_user(username="seal_reader")
        self.client.force_login(reader)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        reader.user_permissions.add(Permission.objects.get(codename="view_sealledger"))

        queryset_class = type(SealLedger.objects.all())
        original_restrict = queryset_class.restrict

        def restrict(queryset, user, action):
            visible = original_restrict(queryset, user, action)
            return visible.exclude(pk=hidden.pk) if queryset.model is SealLedger else visible

        with patch.object(queryset_class, "restrict", restrict):
            response = self.client.get(self.url())
        self.assertEqual(self.row_ids(response), [document.pk])
        self.assertContains(response, self.order.number)
        self.assertNotContains(response, self.order.get_absolute_url())
        self.assertNotContains(response, reverse(
            "plugins:netbox_oa:maintenance_print", args=[document.pk],
        ))

        reader.user_permissions.set(Permission.objects.filter(
            codename__in=(
                "view_maintenanceorder", "view_maintenancedocument", "view_workorderledger",
            ),
        ))
        self.assertEqual(self.client.get(self.url()).status_code, 403)
