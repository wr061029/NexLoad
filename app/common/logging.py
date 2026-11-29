"""日志配置：统一输出到 stdout，方便 docker logs 直接看。"""

import logging
import sys
from logging.config import dictConfig

from app.config import settings


def setup(level=None):
    """初始化日志。可重复调用，后一次覆盖前一次。"""
    name = (level or settings.log_level or "INFO").upper()

    dictConfig({
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "plain": {
                "format": "%(asctime)s %(levelname)-7s %(name)s | %(message)s",
                "datefmt": "%H:%M:%S",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "plain",
            },
        },
        "root": {
            "level": name,
            "handlers": ["console"],
        },
    })

    return logging.getLogger("nexload")


def get(name="nexload"):
    return logging.getLogger(name)
