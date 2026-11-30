# -*- coding: utf-8 -*-
"""SiamAF 单导联心电分类网络（仅推理用的最小移植）。

来源与许可
----------
- 项目：SiamAF —— https://github.com/chengstark/SiamAF
- 论文：Guo et al., "SiamAF: Learning Shared Information from ECG and PPG
  Signals for Early Atrial Fibrillation Detection", arXiv:2310.09203
- 上游提交：c05be9e
- Copyright (c) 2024 Zhicheng Guo，MIT License

本文件只保留推理所需的 ResBlock / Resnet34 / Res34SimSiam 结构，层名与参数形状
和上游 `proposed/resnet1d.py` 逐层一致，因此可以直接加载上游
`proposed/saved_models/final_model.pt`（state_dict 前缀 `module.` 在加载前去掉）。

与上游的差异（有意为之）
------------------------
1. `forward` 只接受单导联输入并直接返回 2 分类 logits。上游即使
   `single_source_mode=True` 也强制要求传 ECG 与 PPG 两个参数（PPG 被忽略），
   `model(signal)` 会抛 TypeError: missing 1 required positional argument。
2. 推理不再计算 SimSiam 的 projector 前向；`predictor` 子模块仍保留，否则
   strict=True 加载上游 state_dict 会缺参数。
3. 不做任何数据预处理：输入应为已滤波的 mV 波形，重采样与 min-max 归一化在
   `all/ecg/siamaf.py` 完成。
"""
from __future__ import annotations

import torch
import torch.nn as nn


class ResBlock(nn.Module):
    """与上游一致的残差块（通道翻倍时用 repeat_interleave 对齐残差）。"""

    def __init__(self, filters, stage, i_block, kernel_size=3, stride=1):
        super(ResBlock, self).__init__()
        self.out_channels = filters
        self.kernel_size = kernel_size
        self.stride = stride
        self.in_channels = filters
        if i_block == 0 and stage != 0:
            self.in_channels = filters // 2

        self.conv1 = nn.Conv1d(self.in_channels, self.out_channels,
                               kernel_size=self.kernel_size, stride=self.stride,
                               padding='same')
        self.bn1 = nn.BatchNorm1d(self.out_channels)
        self.relu1 = nn.ReLU()
        self.conv2 = nn.Conv1d(self.out_channels, self.out_channels,
                               kernel_size=self.kernel_size, stride=self.stride,
                               padding='same')
        self.bn2 = nn.BatchNorm1d(self.out_channels)
        self.bn3 = nn.BatchNorm1d(self.out_channels)
        self.relu2 = nn.ReLU()

    def forward(self, x):
        out = self.relu1(self.bn1(self.conv1(x)))
        out = self.bn2(self.conv2(out))
        if x.shape[1] != out.shape[1]:
            out = torch.add(out, torch.repeat_interleave(x, 2, dim=1))
        else:
            out = torch.add(out, x)
        return self.relu2(self.bn3(out))


class Resnet34(nn.Module):
    """上游 Resnet34 主干：返回 (投影向量 z, 384 维特征)。"""

    def __init__(self, num_classes=2):
        super(Resnet34, self).__init__()
        self.num_classes = num_classes
        self.conv0 = nn.Conv1d(1, 48, 80, 4)
        self.bn0 = nn.BatchNorm1d(48)
        self.relu = nn.ReLU()
        self.pool0 = nn.MaxPool1d(4)
        self.stage0 = nn.Sequential(ResBlock(48, 0, 0), ResBlock(48, 0, 1))
        self.pool1 = nn.MaxPool1d(4)
        self.stage1 = nn.Sequential(ResBlock(96, 1, 0), ResBlock(96, 1, 1))
        self.pool2 = nn.MaxPool1d(4)
        self.stage2 = nn.Sequential(ResBlock(192, 2, 0), ResBlock(192, 2, 1))
        self.pool3 = nn.MaxPool1d(4)
        self.stage3 = nn.Sequential(ResBlock(384, 3, 0), ResBlock(384, 3, 1))
        self.avgpool = nn.AvgPool1d(1)
        self.fc = nn.Linear(384, self.num_classes)

    def forward(self, x):
        out = self.conv0(x)
        out = self.bn0(out)
        out = self.relu(out)
        out = self.pool0(out)
        out = self.stage0(out)
        out = self.pool1(out)
        out = self.stage1(out)
        out = self.pool2(out)
        out = self.stage2(out)
        out = self.pool3(out)
        out = self.stage3(out)
        out = self.avgpool(out)
        features = out.mean(dim=2)
        out = self.fc(features)
        return out, features


class SiamAFNet(nn.Module):
    """单导联 ECG -> 房颤 2 分类（logits 顺序：[normal, af]，与上游一致）。"""

    def __init__(self, dim=512, pred_dim=128):
        super(SiamAFNet, self).__init__()
        self.encoder = Resnet34(num_classes=dim)
        prev_dim = self.encoder.fc.weight.shape[1]
        self.encoder.fc = nn.Sequential(
            nn.Linear(prev_dim, prev_dim, bias=False),
            nn.BatchNorm1d(prev_dim),
            nn.ReLU(inplace=True),
            nn.Linear(prev_dim, prev_dim, bias=False),
            nn.BatchNorm1d(prev_dim),
            nn.ReLU(inplace=True),
            self.encoder.fc,
            nn.BatchNorm1d(dim, affine=False),
        )
        # 上游 hack：分类头（fc[6]）的 bias 后接 BN，训练时不更新
        self.encoder.fc[6].bias.requires_grad = False
        self.predictor = nn.Sequential(
            nn.Linear(dim, pred_dim, bias=False),
            nn.BatchNorm1d(pred_dim),
            nn.ReLU(inplace=True),
            nn.Linear(pred_dim, dim),
        )
        self.classification_head = nn.Linear(384, 2)

    def forward(self, x):
        # 等价于上游 single_source_mode=True 分支：encoder -> features -> head
        _, features = self.encoder(x)
        return self.classification_head(features)
