from netbox.plugins import PluginConfig

__version__ = "0.2.2"
DEFAULT_CONTRACT_TYPE_NUMBER_CODES = {"1": "W", "2": "K", "3": "D"}


class NetBoxOAConfig(PluginConfig):
    name = "netbox_oa"
    verbose_name = "OA 工作流"
    description = "轻量流程管理与顺序审批"
    version = __version__
    base_url = "oa"
    min_version = "4.4.2"
    max_version = "4.7.6"
    django_apps = ["django_fsm_log"]
    default_auto_field = "django.db.models.BigAutoField"
    default_settings = {
        "contract_service_region_field": "ProvincesOfResources",
        "contract_type_number_codes": DEFAULT_CONTRACT_TYPE_NUMBER_CODES,
        "bark_server_url": "https://api.day.app",
        "bark_timeout": 5,
        "hotify_server_urls": [],
        "hotify_timeout": 5,
        "site_base_url": "",
    }

    def ready(self):
        super().ready()
        from . import dashboard  # noqa: F401


config = NetBoxOAConfig
