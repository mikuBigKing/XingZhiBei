# -*- coding: utf-8 -*-
"""生成字段加密密钥：python all/manage.py genfieldkey"""
from django.core.management.base import BaseCommand
from cryptography.fernet import Fernet


class Command(BaseCommand):
    help = '生成 DJANGO_FIELD_ENCRYPTION_KEY（Fernet），打印到 stdout，请存入环境变量/密钥管理'

    def handle(self, *args, **options):
        self.stdout.write(Fernet.generate_key().decode())
