"""Read-only list of electronically stamped maintenance forms."""

import django_filters
import django_tables2 as tables
from django import forms
from django.contrib.auth import get_user_model
from django.db.models import BigIntegerField, Exists, OuterRef, Q, Subquery, TextField, Value
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce, Concat, NullIf, Trim
from django.urls import reverse
from netbox.filtersets import BaseFilterSet
from netbox.forms import NetBoxModelFilterSetForm
from netbox.tables import NetBoxTable
from netbox.views import generic

from .maintenance_materials import COMPANY_FORMS, PRINTABLE_FORMS
from .models import MaintenanceDocument, MaintenanceOrder, SealLedger


class SealLedgerFilterSet(BaseFilterSet):
    q = django_filters.CharFilter(method="search", label="搜索")
    material = django_filters.ChoiceFilter(choices=tuple(COMPANY_FORMS.items()), label="盖章材料")
    date_after = django_filters.DateFilter(
        field_name="seal_date", lookup_expr="gte", label="盖章起始日期",
    )
    date_before = django_filters.DateFilter(
        field_name="seal_date", lookup_expr="lte", label="盖章截止日期",
    )

    class Meta:
        model = SealLedger
        fields = ()

    def search(self, queryset, name, value):
        return queryset.filter(
            Q(order__number__icontains=value) | Q(order__contract_number__icontains=value)
            | Q(order__supplier__icontains=value) | Q(approver__icontains=value)
        )


class SealLedgerFilterForm(NetBoxModelFilterSetForm):
    model = SealLedger
    material = forms.ChoiceField(
        required=False, choices=[("", "全部"), *COMPANY_FORMS.items()], label="盖章材料",
    )
    date_after = forms.DateField(
        required=False, label="盖章起始日期", widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_before = forms.DateField(
        required=False, label="盖章截止日期", widget=forms.DateInput(attrs={"type": "date"}),
    )


class SealLedgerTable(NetBoxTable):
    seal_date = tables.Column(verbose_name="盖章日期", order_by=("seal_date", "pk"))
    order_number = tables.Column(
        accessor="order__number", verbose_name="工单号",
        linkify=lambda record: record.order.get_absolute_url() if record.can_view_order else None,
    )
    material = tables.Column(
        verbose_name="盖章材料",
        linkify=lambda record, table: table.material_url(record),
    )
    version = tables.Column(verbose_name="版本")
    approver = tables.Column(verbose_name="审批人")
    contract_number = tables.Column(accessor="order__contract_number", verbose_name="所属合同")
    supplier = tables.Column(accessor="order__supplier", verbose_name="服务商")
    document_status = tables.Column(empty_values=(), verbose_name="材料状态", orderable=False)

    class Meta(NetBoxTable.Meta):
        model = SealLedger
        fields = (
            "seal_date", "order_number", "material", "version", "approver",
            "contract_number", "supplier", "document_status",
        )
        default_columns = fields
        exclude = ("pk", "id", "actions")
        empty_text = "暂无电子公章记录"
        order_by = ("-seal_date",)

    def render_version(self, value):
        return f"v{value}"

    def material_url(self, record):
        if (
            record.can_view_order
            and record.can_view_document
            and record.material in PRINTABLE_FORMS
        ):
            return reverse(
                "plugins:netbox_oa:maintenance_print", args=[record.pk],
                query={"ledger_query": self.request.GET.urlencode()},
            )

    def render_document_status(self, record):
        return "已删除" if record.removed_at else "—"


class SealLedgerView(generic.ObjectListView):
    queryset = SealLedger.objects.all()
    table = SealLedgerTable
    filterset = SealLedgerFilterSet
    filterset_form = SealLedgerFilterForm
    actions = ()

    def get_queryset(self, request):
        orders = MaintenanceOrder.objects.restrict(request.user, "view")
        documents = MaintenanceDocument.objects.restrict(request.user, "view")
        approver = get_user_model().objects.filter(pk=OuterRef("approver_id")).annotate(
            display_name=Coalesce(
                NullIf(Trim(Concat("first_name", Value(" "), "last_name")), Value("")), "username",
            ),
        ).values("display_name")[:1]
        return self.queryset.filter(kind="form").select_related("order").only(
            "material", "version", "removed_at", "order__number",
            "order__contract_number", "order__supplier",
        ).annotate(
            seal_date=Cast(KeyTextTransform("date", "electronic_seal"), TextField()),
            approver_id=Cast(
                KeyTextTransform("approved_by", "electronic_seal"), BigIntegerField(),
            ),
            can_view_order=Exists(orders.filter(pk=OuterRef("order_id"))),
            can_view_document=Exists(documents.filter(pk=OuterRef("pk"))),
        ).filter(seal_date__isnull=False).exclude(seal_date__in=("", "null")).annotate(
            approver=Subquery(approver),
        )
