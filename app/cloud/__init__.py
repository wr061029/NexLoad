"""网盘适配器的注册表。

新增一家网盘 = 在 app/cloud/ 下加一个模块，然后在这里登记一行。
模块必须提供 PROVIDER / LABEL / CREDENTIAL_FIELDS / check / list_files / resolve。
"""

from app.cloud import baidu
from app.cloud.base import CloudError, dump_credential, load_credential

PROVIDERS = {
    baidu.PROVIDER: baidu,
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


def call_with(account, func):
    """用账号的凭据调用适配器，并把可能被刷新的凭据写回数据库。

    为什么必须有这一步：**百度的 refresh_token 是一次性的**。
    每换一次 access_token，百度就作废旧的、返回一个新的；不立刻落库的话，
    下次拿着旧的去换会得到 "refresh token has been used"，从此再也进不去，
    只能重新授权。

    适配器本身不碰数据库（那是它的边界），所以刷新结果只能由调用方保存。

    顺带写入一个稳定的 `account_marker`（= 账号 id）：百度适配器的 token 缓存
    键要掺它。只按 app_key 做缓存键的话，**两个账号共用同一个开放平台应用**
    （一家人共用一个注册应用很常见）会命中同一份缓存 —— A 刷新后，B 就会
    拿着 A 的 access_token 去列目录/下载，读到别人的网盘。marker 随 token
    轮换不变，不会让缓存频繁失效。
    """
    from app.db import repository as repo

    cred = load_credential(account.credential)

    marker = "acct-%d" % account.id
    if cred.get("account_marker") != marker:
        cred["account_marker"] = marker

    try:
        return func(cred)
    finally:
        fresh = dump_credential(cred)
        if fresh != (account.credential or ""):
            repo.update_cloud_account(account.id, credential=fresh)
            account.credential = fresh      # 同一个对象后续调用拿到新凭据


__all__ = [
    "CloudError",
    "PROVIDERS",
    "call_with",
    "catalog",
    "dump_credential",
    "get",
    "load_credential",
]
