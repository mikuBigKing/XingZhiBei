# -*- coding: utf-8 -*-
"""数据库备份脚本：SQLite 用在线备份 API，PostgreSQL 调 pg_dump。

用法（仓库根目录，可被 cron / systemd timer 直接消费）：
    python scripts/backup_db.py [--keep 7] [--out backups] [--engine auto]

- 引擎：默认读 DJANGO_DB_ENGINE（sqlite|postgresql），auto 时按该值判断；
  sqlite 路径默认 <repo>/all/db.sqlite3，可用 DJANGO_DB_PATH 覆盖。
- PostgreSQL 依赖系统 pg_dump（与数据库同大版本），连接信息读
  DJANGO_DB_NAME / DJANGO_DB_USER / DJANGO_DB_PASSWORD / DJANGO_DB_HOST / DJANGO_DB_PORT。
- 产物：backups/manbing-YYYYmmdd-HHMMSS.<ext>（sqlite 为 .sqlite3.gz，PG 为 .dump 自定义格式）。
- 保留：按文件修改时间只留最近 --keep 份（默认 7）。
- 退出码：0 成功，1 失败（可被定时任务直接判断）。
"""
from __future__ import annotations

import argparse
import gzip
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SQLITE = REPO_ROOT / 'all' / 'db.sqlite3'


def _load_dotenv(path: Path) -> None:
    """极简 .env 读取：只补未设置的键，不覆盖进程环境变量。"""
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key = key.strip()
            if key and key not in os.environ:
                os.environ[key] = value.strip().strip('\'"')
    except OSError as exc:
        print(f'[warn] 读取 {path} 失败：{exc}', file=sys.stderr)


def _stamp() -> str:
    return datetime.now().strftime('%Y%m%d-%H%M%S')


def backup_sqlite(out_dir: Path) -> Path:
    src = Path(os.environ.get('DJANGO_DB_PATH') or DEFAULT_SQLITE)
    if not src.is_file():
        raise FileNotFoundError(f'SQLite 数据库不存在：{src}')
    target = out_dir / f'manbing-{_stamp()}.sqlite3.gz'
    tmp = target.with_suffix('.tmp')
    # 在线备份 API：源库被 Django 占用时也能拿到一致快照。
    # 注意 sqlite3 连接的 with 只提交事务、不关闭连接，必须显式 close，
    # 否则 Windows 上随后的 gzip 读取会因文件仍被占用报 WinError 32。
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(tmp))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    with open(tmp, 'rb') as raw, gzip.open(target, 'wb') as gz:
        shutil.copyfileobj(raw, gz)
    tmp.unlink(missing_ok=True)
    return target


def backup_postgres(out_dir: Path) -> Path:
    pg_dump = shutil.which('pg_dump')
    if not pg_dump:
        raise RuntimeError('未找到 pg_dump，请安装 postgresql-client 或改用 SQLite')
    target = out_dir / f'manbing-{_stamp()}.dump'
    env = dict(os.environ)
    if env.get('DJANGO_DB_PASSWORD'):
        env['PGPASSWORD'] = env['DJANGO_DB_PASSWORD']
    cmd = [pg_dump, '-Fc', '-Z', '6',
           '-h', env.get('DJANGO_DB_HOST', '127.0.0.1'),
           '-p', str(env.get('DJANGO_DB_PORT', '5432')),
           '-U', env.get('DJANGO_DB_USER', 'postgres'),
           '-d', env.get('DJANGO_DB_NAME', 'manbing'),
           '-f', str(target)]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        target.unlink(missing_ok=True)
        raise RuntimeError(f'pg_dump 失败（exit {result.returncode}）：{result.stderr.strip()}')
    return target


def prune(out_dir: Path, keep: int) -> list:
    files = sorted(out_dir.glob('manbing-*'), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for old in files[keep:]:
        old.unlink(missing_ok=True)
        removed.append(old)
    return removed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='数据库备份（SQLite / PostgreSQL）')
    parser.add_argument('--keep', type=int, default=7, help='保留最近 N 份备份（默认 7，0 表示不清理）')
    parser.add_argument('--out', default=str(REPO_ROOT / 'backups'), help='备份目录（默认 <repo>/backups）')
    parser.add_argument('--engine', choices=['auto', 'sqlite', 'postgresql'], default='auto')
    args = parser.parse_args(argv)

    _load_dotenv(REPO_ROOT / 'all' / '.env')
    _load_dotenv(REPO_ROOT / '.env')

    engine = args.engine
    if engine == 'auto':
        engine = 'postgresql' if os.environ.get('DJANGO_DB_ENGINE', 'sqlite').lower() == 'postgresql' else 'sqlite'

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    try:
        path = backup_sqlite(out_dir) if engine == 'sqlite' else backup_postgres(out_dir)
    except Exception as exc:  # noqa: BLE001 - 备份失败要清晰退出
        print(f'[error] 备份失败（{engine}）：{exc}', file=sys.stderr)
        return 1
    size_mb = path.stat().st_size / (1024 * 1024)
    print(f'[ok] {engine} → {path}（{size_mb:.2f} MB，{time.time() - started:.1f}s）')
    if args.keep > 0:
        for old in prune(out_dir, args.keep):
            print(f'[prune] 删除超龄备份 {old.name}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
