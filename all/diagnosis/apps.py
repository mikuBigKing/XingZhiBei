# -*- coding: utf-8 -*-
"""diagnosis AppConfig。

Django 3.2+ 会在 INSTALLED_APPS 只写 'diagnosis' 时自动发现本文件里唯一的
AppConfig，因此不需要在 settings 里改成 'diagnosis.apps.DiagnosisConfig'。

ready() 做启动自检：生产环境（DEBUG=False）必须配置字段加密密钥，否则敏感字段
（随访内容、心电波形）会明文落库且毫无提示，属于必须 fail closed 的配置错误。
"""
import sys

from django.apps import AppConfig

# 这些命令必须在「密钥尚未注入」的新机器上也能跑，否则会形成死锁：
# 想生成密钥要跑 genfieldkey，而 genfieldkey 自己又被 ready() 的校验拦住。
_BOOTSTRAP_COMMANDS = {
    'genfieldkey', 'migrate', 'makemigrations', 'showmigrations', 'sqlmigrate',
    'collectstatic', 'check', 'test', 'shell', 'dbshell', 'dumpdata', 'loaddata',
    'scan_recheck', 'createsuperuser', 'help', 'version',
}


class DiagnosisConfig(AppConfig):
    name = 'diagnosis'
    verbose_name = '心电与房颤风险'

    def ready(self):
        argv = sys.argv
        command = argv[1] if len(argv) > 1 and argv[0].endswith('manage.py') else ''
        if command in _BOOTSTRAP_COMMANDS:
            return
        from .encrypted_fields import assert_configured
        assert_configured()
