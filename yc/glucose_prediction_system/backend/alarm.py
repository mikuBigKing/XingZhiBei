# 【已废弃 · 运行主线不使用】
# 原型的告警冷却依赖模块级 last_alarm_time（重启丢失、无用户隔离）。
# 合并后冷却状态由 all/health_core.py 的 get_alarm_state() 从 GlucoseRecord
# 推导（按用户隔离、重启不丢），main.py 通过 /predict 的 should_alarm 字段输出。
# 本文件仅保留作历史实现参考。
import time

last_alarm_time = 0


def trigger_alarm(value, pred):

    global last_alarm_time

    now = time.time()

    # 冷却时间
    if now - last_alarm_time < 1800:
        return

    last_alarm_time = now

    print("\n🚨🚨🚨 低血糖预警 🚨🚨🚨")
    print(f"当前血糖: {value:.1f}")
    print(f"预测最低血糖: {pred:.1f}")