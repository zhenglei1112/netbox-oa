from django.test import TestCase

from netbox_oa import navigation
from netbox_oa.navigation import menu


class NavigationTests(TestCase):
    def _all_menu_items(self):
        return tuple(item for _, items in menu.groups for item in items)

    def test_top_level_menu_groups_service_orders_and_general_config(self):
        self.assertFalse(hasattr(navigation, "menu_items"))
        self.assertEqual(menu.label, "OA 工作流")
        self.assertEqual([label for label, _ in menu.groups], ["服务工单", "通用配置"])
        service_items = menu.groups[0][1]
        config_items = menu.groups[1][1]
        self.assertEqual(
            [item.link_text for item in config_items],
            ["流程定义", "流程实例", "审批任务"],
        )
        self.assertEqual(
            [item.link_text for item in service_items],
            [
                "工单台账", "用印台账", "维护服务工单", "发起维护工单",
                "维护流程配置", "消息推送设置",
            ],
        )

    def test_maintenance_order_menu_item_points_to_v2(self):
        item = next(m for m in self._all_menu_items() if m.link_text == "维护服务工单")
        self.assertEqual(item.link, "plugins:netbox_oa:maintenance_workbench_v2")

    def test_ledger_menu_requires_ledger_view_permission(self):
        item = next(m for m in self._all_menu_items() if m.link_text == "工单台账")
        self.assertEqual(item.link, "plugins:netbox_oa:workorderledger_list")
        self.assertEqual(item.permissions, ["netbox_oa.view_workorderledger"])

    def test_seal_ledger_menu_requires_seal_ledger_view_permission(self):
        item = next(m for m in self._all_menu_items() if m.link_text == "用印台账")
        self.assertEqual(item.link, "plugins:netbox_oa:sealledger_list")
        self.assertEqual(item.permissions, ["netbox_oa.view_sealledger"])

