# -*- coding: utf-8 -*-
"""数据库配置构建（阶段5）：默认 SQLite，环境变量一键切换 PostgreSQL。

独立成模块的原因：settings.py 在 import 时即执行，无法单测；
这里只做纯函数式的配置解析，tests/test_db_config.py 可直接覆盖。

环境变量（设 DJANGO_DB_ENGINE=postgresql 时生效）：
    DJANGO_DB_NAME       数据库名（必填，缺失抛 ImproperlyConfigured）
    DJANGO_DB_USER       默认 postgres
    DJANGO_DB_PASSWORD   默认空
    DJANGO_DB_HOST       默认 127.0.0.1
    DJANGO_DB_PORT       默认 5432
    DJANGO_DB_CONN_MAX_AGE 连接复用秒数，默认 60（0 关闭）
未设置 DJANGO_DB_ENGINE 或设为 sqlite 时，行为与历史完全一致。
"""
import os

from django.core.exceptions import ImproperlyConfigured


def build_databases(base_dir, environ=None):
    """返回 Django DATABASES 字典。environ 可注入便于测试，默认读进程环境。"""
    env = os.environ if environ is None else environ
    engine = (env.get('DJANGO_DB_ENGINE') or 'sqlite').lower()

    if engine in ('postgres', 'postgresql'):
        name = env.get('DJANGO_DB_NAME')
        if not name:
            raise ImproperlyConfigured(
                'DJANGO_DB_ENGINE=postgresql 时必须通过 DJANGO_DB_NAME 指定数据库名'
            )
        return {
            'default': {
                'ENGINE': 'django.db.backends.postgresql',
                'NAME': name,
                'USER': env.get('DJANGO_DB_USER', 'postgres'),
                'PASSWORD': env.get('DJANGO_DB_PASSWORD', ''),
                'HOST': env.get('DJANGO_DB_HOST', '127.0.0.1'),
                'PORT': env.get('DJANGO_DB_PORT', '5432'),
                'CONN_MAX_AGE': int(env.get('DJANGO_DB_CONN_MAX_AGE', '60')),
                'CONN_HEALTH_CHECKS': True,
            }
        }

    if engine != 'sqlite':
        raise ImproperlyConfigured(
            f'不支持的 DJANGO_DB_ENGINE={engine!r}，可选 sqlite / postgresql'
        )
    return {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': os.path.join(str(base_dir), 'db.sqlite3'),
        }
    }
