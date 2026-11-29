"""房颤检测 DNN 模型结构（单一来源）。

模型结构只在本模块定义一次：all/core/views.py（线上推理）与
训练脚本（all/train_af.py）都从这里导入，保证训练与推理结构严格一致。
任何结构变更必须同时重训全部集成模型并刷新 manifest 登记。
"""
import torch


class SimpleDNNModel(torch.nn.Module):
    """600 点 PPG 信号的房颤二分类模型。

    结构：Conv1d(1→32) → BN → Pool → Conv1d(32→64) → BN → Pool
          → FC(64×37→64) → Dropout → FC(64→32) → Dropout → FC(32→1)
    推理时取 3 个不同随机种子模型的 sigmoid 概率均值（见 core/views.py）。
    """

    def __init__(self):
        super().__init__()
        self.conv1 = torch.nn.Conv1d(1, 32, kernel_size=5, padding=2)
        self.bn1 = torch.nn.BatchNorm1d(32)
        self.pool1 = torch.nn.MaxPool1d(4)
        self.conv2 = torch.nn.Conv1d(32, 64, kernel_size=3, padding=1)
        self.bn2 = torch.nn.BatchNorm1d(64)
        self.pool2 = torch.nn.MaxPool1d(4)
        self.fc_input_size = 64 * (600 // 16)
        self.fc1 = torch.nn.Linear(self.fc_input_size, 64)
        self.dropout1 = torch.nn.Dropout(0.3)
        self.fc2 = torch.nn.Linear(64, 32)
        self.dropout2 = torch.nn.Dropout(0.3)
        self.output = torch.nn.Linear(32, 1)

    def forward(self, x):
        x = x.unsqueeze(1)
        x = torch.relu(self.bn1(self.conv1(x)))
        x = self.pool1(x)
        x = torch.relu(self.bn2(self.conv2(x)))
        x = self.pool2(x)
        x = x.view(x.size(0), -1)
        x = torch.relu(self.fc1(x))
        x = self.dropout1(x)
        x = torch.relu(self.fc2(x))
        x = self.dropout2(x)
        x = self.output(x)
        return x.squeeze(-1)
