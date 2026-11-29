# -*- coding: utf-8 -*-
"""权重 / 规则资产登记校验（README 与 model_registry 都指向本脚本）。

对 manifest.json 中每条登记校验：文件存在、体积一致、sha256 一致。
必选资产（required=True）任一不通过即非零退出，可直接当部署卡口；
可选资产「缺失」只告警（允许裁掉可选权重），但「已声明却体积/哈希不符」
说明文件被替换或损坏，一律非零退出。

用法：
    python tests/check_models.py
"""
import os
import sys
from pathlib import Path

ALL_DIR = Path(__file__).resolve().parents[1]
if str(ALL_DIR) not in sys.path:
    sys.path.insert(0, str(ALL_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chronic_disease.settings')
os.environ.setdefault('DJANGO_DEBUG', '1')
os.environ.setdefault('DJANGO_SECRET_KEY', 'tests-only-key')

import django  # noqa: E402

django.setup()

import model_registry  # noqa: E402


def main():
    data = model_registry.load_manifest()
    print('manifest: %s' % model_registry.MANIFEST_PATH)
    failures = 0
    warnings = 0
    print('%-42s %-22s %10s  %s' % ('文件', '角色', '体积', '状态'))
    for item in data.get('models', []):
        name = item.get('file')
        role = item.get('role', '-')
        required = bool(item.get('required', False))
        ok, err = model_registry.check_file(name)
        if ok:
            note = 'OK'
        else:
            note = err
            if required:
                failures += 1
            elif '缺失' in err:
                note += '（可选，缺失告警）'
                warnings += 1
            else:
                # 可选资产已声明却漂移/损坏：不能静默放过
                note += '（可选但已损坏/漂移）'
                failures += 1
        flag = '必选' if required else '可选'
        print('%-42s %-22s %10s  %s [%s]' % (
            name, role, item.get('size', 0), note, flag))
    schema_errors = model_registry.manifest_schema_errors()
    for err in schema_errors:
        print('清单结构问题: %s' % err)
    failures += len(schema_errors)
    print()
    if failures:
        print('失败：%d 个资产校验不通过（含缺失的必选 / 损坏的可选）' % failures)
        return 1
    if warnings:
        print('通过（%d 个可选资产告警）' % warnings)
    else:
        print('全部资产校验通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
