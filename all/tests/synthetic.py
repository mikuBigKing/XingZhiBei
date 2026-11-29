# -*- coding: utf-8 -*-
"""测试用合成心电：构造已知 RR 节律的 PQRST，避免依赖真实波形文件。

波形形状参数可覆盖（默认值保持历史行为不变），用于构造 T 波高尖、QRS 宽窄等
容易诱发 T 波误判的形态，验证 R 峰检测的 T 波守卫是否真的生效。
"""
import math
import random


def ecg_samples(
    rr_intervals,
    fs=250,
    lead_scale=1.0,
    noise=0.012,
    seed=7,
    qrs_amp=1.0,
    qrs_offset=0.0,
    qrs_width=0.028,
    p_amp=0.12,
    p_offset=-0.16,
    p_width=0.025,
    t_amp=0.22,
    t_offset=0.28,
    t_width=0.05,
    start_pad=0.4,
    end_pad=0.4,
):
    """按给定 RR 间期（秒）拼接心搏，返回 mV 单位的样本列表。

    每个心搏由 P 波、QRS 主峰、T 波三段高斯叠加而成；默认起始前留 0.4s 平段。
    偏移量单位均为秒（相对 R 峰），宽度为高斯标准差（秒）。
    """
    rnd = random.Random(seed)
    total = start_pad + sum(rr_intervals) + end_pad
    n = int(total * fs)
    samples = [0.0] * n
    beat_at = start_pad
    waves = (
        (qrs_offset, qrs_amp, qrs_width),
        (p_offset, p_amp, p_width),
        (t_offset, t_amp, t_width),
    )
    for rr in rr_intervals:
        for offset, amp, width in waves:
            center = (beat_at + offset) * fs
            span = int(width * 3 * fs) + 1
            start = max(0, int(center) - span)
            end = min(n, int(center) + span + 1)
            for i in range(start, end):
                x = (i - center) / (width * fs)
                samples[i] += amp * math.exp(-0.5 * x * x)
        beat_at += rr
    return [round((v * lead_scale) + rnd.gauss(0, noise), 6) for v in samples]


def regular_rr(count=34, rr=0.85):
    return [rr] * count


def irregular_rr(count=34, seed=11):
    rnd = random.Random(seed)
    return [round(rnd.uniform(0.52, 1.20), 3) for _ in range(count)]
