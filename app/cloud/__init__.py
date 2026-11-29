"""网盘适配器的注册表。

新增一家网盘 = 在 app/cloud/ 下加一个模块，然后在这里登记一行。
模块必须提供 PROVIDER / LABEL / CREDENTIAL_FIELDS / check / list_files / resolve。
"""

from app.cloud import aliyun, baidu, webdav
from app.cloud.base import CloudError, dump_credential, load_credential

PROVIDERS = {
    aliyun.PROVIDER: aliyun,
    baidu.PROVIDER: baidu,
    webdav.PROVIDER: webdav,
}


def get(provider):
    """按 id 取适配器。未知的 id 直接报错，不要静默降级。"""
    module = PROVIDERS.get((provider or "").strip().lower())
    if module is None:
        raise CloudError("不支持的网盘：%s（支持 %s）"
                         % (provider, "、".join(PROVIDERS)))
    return module


def catalog():
    """给前端渲染"选择哪家网盘"的卡片与表单。"""
    items = []
    for provider_id, module in PROVIDERS.items():
        items.append({
            "provider": provider_id,
            "label": module.LABEL,
            "fields": module.CREDENTIAL_FIELDS,
            # 有些家需要用户自己在开放平台注册应用才能用
            "notes": getattr(module, "NOTES", ""),
        })
    return items


__all__ = [
    "CloudError",
    "PROVIDERS",
    "catalog",
    "dump_credential",
    "get",
    "load_credential",
]
