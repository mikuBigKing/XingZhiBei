# -*- coding: utf-8 -*-
"""每 5 分钟为最近 24 小时有 CGM 数据的用户批量出 3 小时血糖预测。

由 systemd timer 调用（与 scan_recheck 同一套轻量调度，不引入 Celery/Redis）：
    1. 取最近 24 小时有 GlucoseSample 的活跃用户；
    2. 逐用户调用 glucose_forecast_core.forecast(persist=True)，写 GlucoseForecast
       快照（同一锚点幂等、间隔小于 SNAPSHOT_GAP_MIN 不重复落库）；
    3. HIGH 风险由 core 生成 Alert（冷却内不重复发）；
    4. 单个用户失败只记日志，不影响整批，退出码始终为 0（timer 不刷失败）。

用法：
    python manage.py run_glucose_forecast
    python manage.py run_glucose_forecast --json
    python manage.py run_glucose_forecast --user alice --user bob --dry-run
"""
import json

from django.core.management.base import BaseCommand

import glucose_forecast_core


class Command(BaseCommand):
    help = '批量生成 3 小时血糖预测快照（HIGH 风险同时落预警）'

    def add_arguments(self, parser):
        parser.add_argument('--max-users', type=int, default=200,
                            help='单次最多处理用户数（默认 200）')
        parser.add_argument('--user', action='append', default=None,
                            help='只处理指定用户名，可重复')
        parser.add_argument('--dry-run', action='store_true',
                            help='只计算不落库（不写 GlucoseForecast / Alert）')
        parser.add_argument('--json', action='store_true',
                            help='以 JSON 输出，便于 systemd/journal 采集')

    def handle(self, *args, **options):
        result = glucose_forecast_core.scan_forecasts(
            max_users=max(1, options['max_users']),
            persist=not options['dry_run'],
            usernames=options.get('user') or None,
        )
        if options['json']:
            self.stdout.write(json.dumps(result, ensure_ascii=False))
        else:
            self.stdout.write(
                '[{0}] 用户 {1} / 成功 {2} / 不可用 {3} / 失败 {4} / 高风险 {5}{6}'.format(
                    result['scanned_at'], result['users'], result['success'],
                    result['unavailable'], result['errors'], result['high'],
                    '（dry-run 未落库）' if options['dry_run'] else '')
            )
        return None
