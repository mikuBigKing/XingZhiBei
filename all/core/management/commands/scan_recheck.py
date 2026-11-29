# -*- coding: utf-8 -*-
"""每 5 分钟扫描复核任务（由 systemd timer 调用，不引入 Celery/Redis）。

职责与 risk_core.scan_recheck 一致：
    1. 当前等级已到 next_recheck_at 且没有待办任务 -> 补建任务；
    2. 待办任务已到期 -> 记一次提醒（attempts+1，写 RecheckEvent 留痕）；
    3. 提醒次数用尽且超过宽限期 -> 标记 missed，等待下次评估重排。

用法：
    python manage.py scan_recheck
    python manage.py scan_recheck --json
"""
import json

from django.core.management.base import BaseCommand, CommandError

import risk_core


class Command(BaseCommand):
    help = '扫描复核任务：到点提醒、超时记错过、补建任务'

    def add_arguments(self, parser):
        parser.add_argument('--max-reminders', type=int, default=3,
                            help='单个任务最多提醒次数（默认 3）')
        parser.add_argument('--json', action='store_true',
                            help='以 JSON 输出，便于 systemd/journal 采集')

    def handle(self, *args, **options):
        reminders = options['max_reminders']
        if not 1 <= reminders <= 50:
            raise CommandError('--max-reminders 必须在 1..50 之间（收到 %r）' % reminders)
        result = risk_core.scan_recheck(max_reminders=reminders)
        if options['json']:
            self.stdout.write(json.dumps(result, ensure_ascii=False))
        else:
            self.stdout.write(
                '[{0}] 新建 {1} / 提醒 {2} / 错过 {3}'.format(
                    result['scanned_at'], result['created'],
                    result['reminded'], result['missed'])
            )
        return None
