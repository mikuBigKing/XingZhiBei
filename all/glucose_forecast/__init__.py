# -*- coding: utf-8 -*-
"""血糖 3 小时预测（CGM 连续血糖）推理包。

来源与边界
- 来源：本地训练工程「血糖预测模型」（gfc/），训练脚本与评估报告保留在该工程内；
  本包只保留**线上推理链路**（网格/习惯画像/特征/模型/管线），不包含训练代码。
- 接入项目既有约定：
    * 权重经 all/model_registry.py 的 manifest 校验后加载，目录 all/models/glucose_forecast/；
    * 采样点来自数据库 GlucoseSample（Django ORM），时间统一转本地时区；
    * 业务编排在 all/glucose_forecast_core.py，HTTP 在 FastAPI main.py 薄封装；
    * 定时任务 manage.py run_glucose_forecast（systemd timer 每 5 分钟）。
- 口径必须与训练端一致（5 分钟网格、MIN_HISTORY_STEPS=24、6 个步长 30~180 分钟、
  目标为相对习惯基线的残差），否则特征分布漂移会直接导致预测失真。

为避免未安装 scikit-learn 时整个包无法导入，本文件只导出不依赖 sklearn 的部分：
    from glucose_forecast.series import build_grid, detect_meal_events
    from glucose_forecast.habit import HabitProfile
模型与管线请显式导入：
    from glucose_forecast.model import GlobalModel, population_habit
    from glucose_forecast import pipeline
"""
from .series import (CgmSeries, MealEvent, build_grid, detect_meal_events,
                     samples_to_frame)
from .habit import HabitProfile

__version__ = "1.0"
__all__ = [
    "CgmSeries", "MealEvent", "build_grid", "detect_meal_events",
    "samples_to_frame", "HabitProfile", "__version__",
]
