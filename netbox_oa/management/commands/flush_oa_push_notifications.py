from django.core.management.base import BaseCommand

from netbox_oa.maintenance_push import flush_due_deliveries


class Command(BaseCommand):
    help = "发送已到期的维护工单延迟 Bark 消息推送。"

    def handle(self, *args, **options):
        summary = flush_due_deliveries()
        self.stdout.write(
            f"推送完成：已发送 {summary['sent']}，已跳过 {summary['skipped']}，"
            f"顺延 {summary['rescheduled']}，失败 {summary['failed']}。"
        )
