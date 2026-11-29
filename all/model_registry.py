"""模型权重的登记、完整性校验与路径解析（单一来源）。

解决问题：此前 3 个 .pth + 3 个 .pkl 硬编码路径、在两处重复拷贝、
加载时用 strict=False 与裸 except 吞掉异常，可能静默加载不匹配的权重。

约定：
    - `all/models/` 是唯一权重目录；`all/models/manifest.json` 是唯一登记清单。
    - 服务启动加载任何权重前先校验 sha256 与文件大小，不匹配直接拒绝加载。
    - 换权重必须同步更新 manifest 的 sha256 与 size（改完用
      `python tests/check_models.py` 校验，通过后再提交）。
"""
import hashlib
import json
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent / 'models'
MANIFEST_PATH = MODELS_DIR / 'manifest.json'
_MANIFEST_CACHE = None


def load_manifest():
    """读取并缓存 manifest；文件 mtime/size 变化时自动重读（长期运行进程不必重启）。"""
    global _MANIFEST_CACHE
    if not MANIFEST_PATH.exists():
        raise RuntimeError(f'模型登记清单缺失: {MANIFEST_PATH}')
    stat = MANIFEST_PATH.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    if _MANIFEST_CACHE is None or _MANIFEST_CACHE[0] != stamp:
        with MANIFEST_PATH.open(encoding='utf-8') as fh:
            _MANIFEST_CACHE = (stamp, json.load(fh))
    return _MANIFEST_CACHE[1]


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def entry(filename):
    for item in load_manifest().get('models', []):
        if item.get('file') == filename:
            return item
    return None


def manifest_schema_errors():
    """登记清单的结构校验（阶段5：版本管理）。

    要求：每个条目必须有正整数 version（发布序号，换权重递增）；
    顶层 changelog 记录每次换权重的文件/版本变化/原因/备份位置。
    """
    errors = []
    data = load_manifest()
    for item in data.get('models', []):
        name = item.get('file') or '<未命名字段>'
        if not item.get('file'):
            errors.append('存在缺少 file 字段的模型条目')
        v = item.get('version')
        if not isinstance(v, int) or v < 1:
            errors.append(f'{name} 缺少有效 version（正整数）')
    if 'changelog' not in data:
        errors.append('manifest 缺少顶层 changelog（换权重必须留痕）')
    return errors


def check_file(filename):
    """校验单个已登记文件，返回 (是否通过, 错误文本)。"""
    meta = entry(filename)
    if meta is None:
        return False, f'{filename} 未在 manifest.json 登记'
    path = MODELS_DIR / filename
    if not path.exists():
        return False, f'权重文件缺失: {path}'
    size = path.stat().st_size
    digest = sha256(path)
    if size != meta['size']:
        return False, f'{filename} 大小不符: {size} != {meta["size"]}'
    if digest != meta['sha256']:
        return False, (f'{filename} 哈希不符: {digest[:12]}… '
                       f'!= {meta["sha256"][:12]}…')
    return True, ''


def verify(required_only=True):
    """校验登记清单里的权重，返回结构化报告（供 /health 与测试使用）。"""
    checked, errors = [], []
    errors.extend(manifest_schema_errors())
    for meta in load_manifest()['models']:
        if required_only and not meta.get('required', False):
            continue
        ok, err = check_file(meta['file'])
        checked.append({
            'file': meta['file'], 'role': meta['role'],
            'ok': ok, 'size': meta['size'],
        })
        if not ok:
            errors.append(err)
    return {
        'ok': not errors,
        'checked': checked,
        'errors': errors,
        'manifest': str(MANIFEST_PATH),
        'models_dir': str(MODELS_DIR),
    }


def checked_path(filename):
    """加载前的唯一入口：未登记或哈希不符时抛错，绝不返回可疑文件。"""
    ok, err = check_file(filename)
    if not ok:
        raise RuntimeError(f'模型权重校验失败，已拒绝加载：{err}')
    return MODELS_DIR / filename


def describe():
    report = verify()
    return {
        'ok': report['ok'],
        'checked': len(report['checked']),
        'errors': report['errors'],
    }
