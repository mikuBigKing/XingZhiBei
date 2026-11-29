# -*- coding: utf-8 -*-
"""测试用合成心电：构造已知 RR 节律的 PQRST，避免依赖真实波形文件。"""
import math
import random


def ecg_samples(rr_intervals, fs=250, lead_scale=1.0, noise=0.012, seed=7):
    """按给定 RR 间期（秒）拼接心搏，返回 mV 单位的样本列表。

    每个心搏由 P 波、QRS 主峰、T 波三段高斯叠加而成；起始前留 0.4s 平段。
    """
    rnd = random.Random(seed)
    total = 0.4 + sum(rr_intervals) + 0.4
    n = int(total * fs)
    samples = [0.0] * n
    beat_at = 0.4
    for rr in rr_intervals:
        for offset, amp, width in ((0.0, 1.0, 0.028), (-0.16, 0.12, 0.025), (0.28, 0.22, 0.05)):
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
