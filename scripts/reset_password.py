"""忘记登录密码时用：把 settings.password_hash 清空。

用法（在项目根目录）：

    venv\\Scripts\\python.exe scripts\\reset_password.py

然后重启 NexLoad：
  · 设了 NEXLOAD_PASSWORD 环境变量 → 用那个密码；
  · 没设 → 启动日志里会打印一个新的随机密码。

只动这一个键。任务、设置、B 站登录态都不受影响。

为什么需要它：密码是首次启动时生成的，之后 NEXLOAD_PASSWORD 就不再起作用
（main.ensure_password 只在没有 password_hash 时才初始化）。所以忘了密码只能
把这一个键清掉，让它重新生成一遍。
"""

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402


def main():
    db = os.path.join(settings.data_dir, "nexload.db")
    print("数据库：%s" % db)

    if not os.path.isfile(db):
        print("没找到数据库。如果你改过 NEXLOAD_DATA_DIR，先设成一样的值再跑这个脚本。")
        return 1

    conn = sqlite3.connect(db, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        try:
            row = conn.execute(
                "select value from settings where key = 'password_hash'"
            ).fetchone()
        except sqlite3.OperationalError as exc:
            print("读不到 settings 表（%s）。这不像是一个 NexLoad 数据库。" % exc)
            return 1

        if row is None or not row[0] or row[0] == '""':
            print("本来就没有密码，下次启动会自动生成一个随机密码，直接启动就行。")
            return 0

        # 存的是 JSON 字符串，所以清空要写 "" 而不是空文本
        conn.execute(
            "update settings set value = ? where key = 'password_hash'",
            (json.dumps(""),),
        )
        conn.commit()
    finally:
        conn.close()

    print("已清空登录密码。")
    print("现在重启 NexLoad（先停掉正在跑的实例）：")
    print("  · 设了 NEXLOAD_PASSWORD → 用这个密码登录")
    print("  · 没设 → 启动日志里会打印新的随机密码")
    print("登录后建议到「设置 → 账号」里改成自己的密码。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())