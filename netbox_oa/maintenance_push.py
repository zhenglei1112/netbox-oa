"""Push notification scheduling and delivery for maintenance tasks."""

import json
import logging
from datetime import datetime, timedelta
from http.client import HTTPException
from math import isfinite
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .hotify import PrivateAddressError, PublicHTTPSHandler, hotify_server_urls
from .models import (
    MaintenanceOrder,
    MaintenancePushDelivery,
    MaintenancePushPreference,
    MaintenanceTask,
)

logger = logging.getLogger(__name__)

DEFAULT_BARK_SERVER_URL = "https://api.day.app"
DEFAULT_PUSH_TIMEOUT = 5

REASON_LABELS = {
    "assigned": "待办",
    "returned": "退回补正",
    "transferred": "转办待办",
}


class PushError(RuntimeError):
    """Safe to display and log without exposing credentials."""


class BarkPushError(PushError):
    """Raised when the Bark server rejects or fails a push request."""


def _plugin_settings():
    return getattr(settings, "PLUGINS_CONFIG", {}).get("netbox_oa", {})


def bark_server_url():
    raw = (_plugin_settings().get("bark_server_url") or DEFAULT_BARK_SERVER_URL).strip()
    return raw.rstrip("/")


def push_timeout(provider):
    value = _plugin_settings().get(f"{provider}_timeout", DEFAULT_PUSH_TIMEOUT)
    try:
        timeout = float(value)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_PUSH_TIMEOUT
    return timeout if isfinite(timeout) and timeout > 0 else DEFAULT_PUSH_TIMEOUT


def site_base_url():
    return (_plugin_settings().get("site_base_url") or "").strip().rstrip("/")


def in_push_window(preference, now=None):
    if not preference.window_enabled or preference.window_start == preference.window_end:
        return True
    current = timezone.localtime(now or timezone.now()).time()
    start, end = preference.window_start, preference.window_end
    if start < end:
        return start <= current < end
    return current >= start or current < end


def next_window_start(preference, now=None):
    local_now = timezone.localtime(now or timezone.now())
    tz = timezone.get_current_timezone()
    target_date = local_now.date()
    if local_now.time() >= preference.window_start:
        target_date = target_date + timedelta(days=1)
    return timezone.make_aware(datetime.combine(target_date, preference.window_start), tz)


def user_can_handle_task(task, user):
    if not user or not user.is_active:
        return False
    order = task.order
    if (
        task.status != "pending"
        or order.status != "active"
        or task.position != order.current_position
    ):
        return False
    if task.kind in {"approval", "countersign"} and order.requester_id == user.pk:
        return False
    if not MaintenanceOrder.objects.restrict(user, "view").filter(pk=order.pk).exists():
        return False
    if not MaintenanceTask.objects.restrict(user, "change").filter(pk=task.pk).exists():
        return False
    if task.assigned_user_id:
        return task.assigned_user_id == user.pk
    if task.assigned_group_id:
        return user.groups.filter(pk=task.assigned_group_id).exists()
    return False


def eligible_preferences(task, *, actor_id=None, target_user_ids=None):
    queryset = MaintenancePushPreference.objects.select_related("user").filter(
        enabled=True,
        user__is_active=True,
    )
    if target_user_ids is not None:
        queryset = queryset.filter(user_id__in=target_user_ids)
    elif task.assigned_user_id:
        queryset = queryset.filter(user_id=task.assigned_user_id)
    elif task.assigned_group_id:
        queryset = queryset.filter(user__groups=task.assigned_group_id)
    else:
        return []
    if actor_id is not None:
        queryset = queryset.exclude(user_id=actor_id)
    return [
        pref
        for pref in queryset.distinct()
        if pref.push_ready and user_can_handle_task(task, pref.user)
    ]


def build_push_payload(task, reason):
    order = task.order
    label = REASON_LABELS.get(reason, "待办")
    title = f"维护工单{label} · {task.name}"[:200]
    requester = order.requester.get_full_name() or order.requester.get_username()
    lines = [
        f"工单编号：{order.number}",
        f"当前阶段：{order.get_stage_display()} - {task.name}",
        f"服务单位：{order.supplier or '—'}",
        f"发起人：{requester}",
    ]
    body = "\n".join(lines)
    base = site_base_url()
    url = f"{base}{order.get_absolute_url()}" if base else ""
    return title, body, url


def send_bark_message(*, device_key, title, body, url="", group="netbox-oa"):
    endpoint = f"{bark_server_url()}/push"
    payload = {
        "device_key": device_key,
        "title": title,
        "body": body,
        "group": group,
    }
    if url:
        payload["url"] = url
    req = urllib_request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib_request.urlopen(req, timeout=push_timeout("bark")) as resp:
            status_code = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib_error.HTTPError as exc:
        raise BarkPushError(f"Bark 服务返回错误（HTTP {exc.code}）。") from None
    except (OSError, HTTPException):
        raise BarkPushError("无法连接 Bark 服务。") from None

    if status_code >= 400:
        raise BarkPushError(f"Bark 服务返回异常状态（HTTP {status_code}）。")
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("code") not in (None, 200):
            raise BarkPushError("Bark 推送失败，请检查设备 Key。")


class _NoRedirect(urllib_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PushError("Hotify 服务不允许重定向。")


def send_hotify_message(*, preference, title, body, url=""):
    if preference.push_provider != "hotify":
        raise PushError("未选择 Hotify 推送。")
    channel = preference.validate_channel()
    params = {"title": title, "body": body, "group": "netbox-oa"}
    if url:
        params["url"] = url
    endpoint = f"{channel['hotify_server_url']}/{channel['hotify_device_uuid']}"
    req = urllib_request.Request(
        f"{endpoint}?{urlencode(params)}", method="POST", headers={"Content-Length": "0"}
    )
    handlers = [_NoRedirect]
    if hotify_server_urls() is None:
        handlers.extend([urllib_request.ProxyHandler({}), PublicHTTPSHandler])
    opener = urllib_request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=push_timeout("hotify")) as resp:
            if resp.status != 200:
                raise PushError(f"Hotify 服务返回异常状态（HTTP {resp.status}）。")
            result = json.loads(resp.read(65536))
    except urllib_error.HTTPError as exc:
        raise PushError(f"Hotify 服务返回错误（HTTP {exc.code}）。") from None
    except PrivateAddressError:
        raise PushError("Hotify 地址未解析到公网，内网服务需管理员配置。") from None
    except (ValueError, HTTPException):
        raise PushError("Hotify 服务响应无效。") from None
    except OSError:
        raise PushError("无法连接 Hotify 服务或请求超时。") from None
    if not isinstance(result, dict) or result.get("code") != 200:
        raise PushError("Hotify 推送失败，请检查服务器和设备 UUID 或别名。")
    message = str(result.get("message", "")).strip().lower()
    if "saved but push failed" in message:
        raise PushError("Hotify 已保存消息，但离线推送失败。")
    if message != "success":
        raise PushError("Hotify 未确认推送成功。")


def send_push(preference, *, title, body, url=""):
    if preference.push_provider == "hotify":
        send_hotify_message(preference=preference, title=title, body=body, url=url)
    else:
        channel = preference.validate_channel()
        send_bark_message(device_key=channel["bark_device_key"], title=title, body=body, url=url)


def send_test_push(user, preference):
    username = user.get_full_name() or user.get_username()
    provider = "Hotify" if preference.push_provider == "hotify" else "Bark"
    send_push(
        preference,
        title="NetBox OA 消息推送测试",
        body=f"账号 {username} 已成功连通 {provider} 推送服务。",
        url=site_base_url(),
    )
    return provider


def _get_rq_queue():
    if not getattr(settings, "RQ_QUEUES", None):
        return None
    try:
        import django_rq
    except ImportError:
        return None
    try:
        return django_rq.get_queue("default")
    except Exception:
        logger.warning("Failed to acquire django-rq default queue", exc_info=True)
        return None


def _enqueue_delivery(delivery, *, immediate):
    queue = _get_rq_queue()
    if queue is not None:
        try:
            if immediate:
                queue.enqueue("netbox_oa.maintenance_push.deliver_push", delivery.pk)
            else:
                queue.enqueue_at(
                    delivery.scheduled_for,
                    "netbox_oa.maintenance_push.deliver_push",
                    delivery.pk,
                )
            return
        except Exception:
            logger.warning(
                "Failed to schedule push delivery %s via django-rq",
                delivery.pk,
                exc_info=True,
            )
    if immediate:
        deliver_push(delivery.pk)


def schedule_task_notifications(
    task_id, *, actor_id=None, reason="assigned", target_user_ids=None, now=None
):
    current = now or timezone.now()
    task = (
        MaintenanceTask.objects.select_related("order", "order__requester")
        .filter(pk=task_id)
        .first()
    )
    if not task:
        return []
    preferences = eligible_preferences(task, actor_id=actor_id, target_user_ids=target_user_ids)
    if not preferences:
        return []
    title, body, url = build_push_payload(task, reason)
    deliveries = []
    for pref in preferences:
        if in_push_window(pref, now=current):
            delivery = MaintenancePushDelivery.objects.create(
                user=pref.user,
                task=task,
                reason=reason,
                title=title,
                body=body,
                url=url,
                scheduled_for=current,
            )
            deliveries.append(delivery)
            _enqueue_delivery(delivery, immediate=True)
        elif pref.delay_outside_window:
            scheduled_for = next_window_start(pref, now=current)
            delivery = MaintenancePushDelivery.objects.create(
                user=pref.user,
                task=task,
                reason=reason,
                title=title,
                body=body,
                url=url,
                scheduled_for=scheduled_for,
            )
            deliveries.append(delivery)
            _enqueue_delivery(delivery, immediate=False)
    return deliveries


def schedule_task_notifications_on_commit(
    task_id, *, actor_id=None, reason="assigned", target_user_ids=None
):
    def _callback():
        try:
            schedule_task_notifications(
                task_id,
                actor_id=actor_id,
                reason=reason,
                target_user_ids=target_user_ids,
            )
        except Exception:
            logger.exception("Failed to schedule push notifications for task %s", task_id)

    transaction.on_commit(_callback)


def deliver_push(delivery_id, *, now=None):
    current = now or timezone.now()
    with transaction.atomic():
        delivery = (
            MaintenancePushDelivery.objects.select_for_update()
            .select_related("user", "task", "task__order")
            .filter(pk=delivery_id)
            .first()
        )
        if not delivery:
            return "missing"
        if delivery.status != "pending":
            return delivery.status
        pref = MaintenancePushPreference.objects.filter(user_id=delivery.user_id).first()
        if not pref or not pref.push_ready:
            delivery.status = "skipped"
            delivery.error = "用户已关闭推送或当前推送配置无效。"
            delivery.save(update_fields=["status", "error"])
            return "skipped"
        if not user_can_handle_task(delivery.task, delivery.user):
            delivery.status = "skipped"
            delivery.error = "任务已处理、取消或不再属于当前用户待办。"
            delivery.save(update_fields=["status", "error"])
            return "skipped"
        if not in_push_window(pref, now=current):
            if pref.delay_outside_window:
                delivery.scheduled_for = next_window_start(pref, now=current)
                delivery.save(update_fields=["scheduled_for"])
                rescheduled = delivery
            else:
                delivery.status = "skipped"
                delivery.error = "当前处于禁止推送时段且未启用延迟推送。"
                delivery.save(update_fields=["status", "error"])
                return "skipped"
        else:
            rescheduled = None
            title, body, url = delivery.title, delivery.body, delivery.url

    if rescheduled is not None:
        _enqueue_delivery(rescheduled, immediate=False)
        return "rescheduled"

    try:
        send_push(pref, title=title, body=body, url=url)
    except PushError as exc:
        MaintenancePushDelivery.objects.filter(pk=delivery_id, status="pending").update(
            status="failed",
            error=str(exc)[:1000],
        )
        logger.warning("%s push delivery %s failed: %s", pref.push_provider, delivery_id, exc)
        return "failed"

    MaintenancePushDelivery.objects.filter(pk=delivery_id, status="pending").update(
        status="sent",
        sent_at=current,
        error="",
    )
    return "sent"


def flush_due_deliveries(*, now=None):
    current = now or timezone.now()
    summary = {"sent": 0, "skipped": 0, "failed": 0, "rescheduled": 0}
    due_ids = list(
        MaintenancePushDelivery.objects.filter(
            status="pending", scheduled_for__lte=current
        ).values_list("pk", flat=True)
    )
    for delivery_id in due_ids:
        result = deliver_push(delivery_id, now=current)
        if result in summary:
            summary[result] += 1
    return summary
