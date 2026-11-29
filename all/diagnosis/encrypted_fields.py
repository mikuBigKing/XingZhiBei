# -*- coding: utf-8 -*-
"""静态敏感字段加密（阶段5）。

设计要点：
- 密钥来自环境变量 DJANGO_FIELD_ENCRYPTION_KEY（Fernet，urlsafe base64 32 字节）；
  未配置时字段退化为明文存储——开发/演示环境零成本，生产必须配置。
- 读取时「解密失败按明文返回」：兼容未配置密钥的历史明文数据，也便于灰度开启。
- 加密字段不可做数据库内容检索（密文 icontains 无意义），admin 搜索需避开。
- 生成密钥：python all/manage.py genfieldkey
"""
import os

from cryptography.fernet import Fernet, InvalidToken
from django.db import models

ENV_KEY = 'DJANGO_FIELD_ENCRYPTION_KEY'
_fernet = None
_fernet_resolved = False


def _resolve_fernet():
    global _fernet, _fernet_resolved
    if not _fernet_resolved:
        raw = os.environ.get(ENV_KEY, '').strip()
        _fernet = Fernet(raw.encode()) if raw else None
        _fernet_resolved = True
    return _fernet


def reset_for_tests():
    """测试专用：清空缓存，使下一次调用重新读取环境变量。"""
    global _fernet, _fernet_resolved
    _fernet = None
    _fernet_resolved = False


def encryption_enabled():
    return _resolve_fernet() is not None


def encrypt_text(value):
    """明文 → 密文；未配置密钥或空值原样返回。"""
    if not value:
        return value
    f = _resolve_fernet()
    return f.encrypt(value.encode()).decode() if f else value


def decrypt_text(value):
    """密文 → 明文；非密文（历史明文/空值）原样返回。"""
    if not value:
        return value
    f = _resolve_fernet()
    if not f:
        return value
    try:
        return f.decrypt(value.encode()).decode()
    except (InvalidToken, ValueError):
        return value


def encrypt_bytes(data):
    """bytes -> 密文 bytes；未配置密钥时原样返回（部署前由压缩保证不膨胀）。"""
    if not data:
        return b''
    f = _resolve_fernet()
    return f.encrypt(bytes(data)) if f else bytes(data)


def decrypt_bytes(data):
    """密文 bytes -> 明文 bytes；非密文（未配置密钥的历史数据）原样返回。"""
    if not data:
        return b''
    f = _resolve_fernet()
    if not f:
        return bytes(data)
    try:
        return f.decrypt(bytes(data))
    except (InvalidToken, ValueError):
        return bytes(data)


class EncryptedTextField(models.TextField):
    """透明加密的 TextField：保存时加密、读取时解密，未配置密钥则等同 TextField。

    注意：不可对该字段做内容过滤/搜索（get_prep_value 会加密查询条件）。
    """

    def from_db_value(self, value, expression, connection):
        return decrypt_text(value)

    def get_prep_value(self, value):
        return encrypt_text(super().get_prep_value(value))
