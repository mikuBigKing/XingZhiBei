# 慢病智能管理系统

> **【已归档 · 合并前文档】** 本文描述的是合并前的 Django 单系统，其中「Django 4.x」
> 「前后端分离」「localStorage + 后端双重存储」「仅支持 CSV/TXT」等表述与当前代码不符。
> **当前架构、启动方式、接口清单与已知限制请以仓库根目录 `README.md` 为准。**
> 本文件仅保留作功能清单与历史追溯。

慢性病管理系统是一个整合了**房颤(AF)检测**与**血糖监测**功能的智能健康管理平台。基于 Django 框架开发，采用前后端分离架构，结合深度学习和机器学习模型实现精准预测。

---

## 功能模块

### 1. 用户管理
- 用户注册/登录
- 管理员后台 (Django Admin)
- 权限管理

### 2. 房颤检测 (AF Detection)
- **文件上传**：支持 CSV、TXT 格式的心电/PPG 信号文件
- **手动输入**：支持粘贴数值型心电数据
- **AI 预测**：基于深度学习模型预测房颤风险概率
- **结果展示**：
  - 风险概率进度条
  - 预测结果（房颤/正常）
  - 置信度评估
- **报告下载**：导出文本格式检测报告
- **记录保存**：自动保存检测结果至数据库

### 3. 血糖监测 (Glucose Monitoring)
- **数据录入**：输入血糖值（mg/dL）
- **智能预测**：基于 XGBoost 模型预测未来30分钟血糖趋势
- **风险评估**：
  - 当前血糖值
  - 预测最低血糖
  - 低血糖概率
  - 风险等级（HIGH/MEDIUM/LOW）
- **可视化图表**：Chart.js 实时显示血糖曲线和预测趋势
- **低血糖警告**：当预测到未来可能出现低血糖时弹窗提醒
- **5分钟提醒**：倒计时提醒用户下次输入时间
- **数据持久化**：localStorage + 后端双重存储，刷新不丢失

### 4. 历史记录
- 房颤检测历史
- 血糖记录历史
- 查看历史数据详情

---

## 技术栈

### 后端
| 技术 | 版本 | 说明 |
|------|------|------|
| Django | 4.x | Web 框架 |
| Python | 3.10 | 运行环境 |
| SQLite | - | 默认数据库 |

### 前端
| 技术 | 说明 |
|------|------|
| Bootstrap 5.3 | UI 框架 |
| Chart.js | 图表可视化 |
| 原生 JavaScript | 交互逻辑 |

### AI/ML 模型
| 模型 | 技术 | 用途 |
|------|------|------|
| 房颤检测模型 | PyTorch DNN (Ensemble) | 心电信号分类 |
| 血糖预测模型 | XGBoost | 血糖预测 + 风险分类 |

---

## 算法说明

### 1. 房颤检测算法

**模型架构**：Ensemble DNN（3个模型集成）

```
输入 (600维 PPG信号)
    ↓
Conv1d (32 filters, kernel=5) → BatchNorm → ReLU → MaxPool
    ↓
Conv1d (64 filters, kernel=3) → BatchNorm → ReLU → MaxPool
    ↓
Flatten → Linear(64*37) → 64 → Dropout → 32 → Dropout → 1 → Sigmoid
    ↓
输出：房颤概率 (0-1)
```

**特征**：
- 输入：600维 PPG (光电容积脉搏波) 信号
- 输出：房颤概率 + 预测结果（AF/Normal）+ 置信度

**文件**：
- `models/dnn_model_seed_42.pth`
- `models/dnn_model_seed_53.pth`
- `models/dnn_model_seed_71.pth`

### 2. 血糖预测算法

**双模型系统**：

1. **分类器 (Classifier)** - XGBoost
   - 输入：6次历史血糖提取的特征
   - 输出：低血糖概率

2. **回归器 (Regressor)** - XGBoost
   - 输入：6次历史血糖提取的特征
   - 输出：预测未来最低血糖值

**特征工程**：
```python
features = [
    past[0], past[1], ..., past[5],  # 原始6个值
    diff[0], diff[1], ..., diff[4],   # 差分
    mean, std, min, max,              # 统计特征
    slope,                            # 斜率
    rate_of_change                   # 变化率
]
# 共 17 维特征
```

**风险等级判断（LGP逻辑）**：
```python
if current < 70:
    risk = "HIGH"
elif future_low and downward_trend and high_probability:
    risk = "HIGH"
elif predicted_min < 85 and downward_trend:
    risk = "MEDIUM"
elif prob > 0.8:
    risk = "MEDIUM"
else:
    risk = "LOW"
```

**文件**：
- `models/classifier.pkl` - 分类模型
- `models/regressor.pkl` - 回归模型

---

## 项目结构

```
D:\project\manbing\apple3\
├── chronic_disease/          # Django 项目配置
│   ├── settings.py            # 项目设置
│   ├── urls.py                # 主路由
│   └── wsgi.py
├── core/                     # 核心应用
│   ├── views.py              # 视图和API
│   ├── urls.py               # 路由配置
│   └── templatetags/         # 自定义模板标签
├── diagnosis/                # 诊断应用
│   ├── models.py             # 数据模型
│   └── migrations/           # 数据库迁移
├── glucose/                 # 血糖应用（预留）
├── templates/                # 前端模板
│   ├── base.html
│   └── core/
│       ├── index.html
│       ├── af_detection.html
│       ├── glucose_monitoring.html
│       ├── my_records.html
│       └── login.html
├── models/                  # AI模型文件
│   ├── dnn_model_seed_*.pth
│   ├── classifier.pkl
│   └── regressor.pkl
├── db.sqlite3               # SQLite 数据库
└── manage.py                # Django 管理脚本
```

---

## 快速开始

### 1. 环境准备
```bash
# 创建 conda 环境
conda create -n manbing python=3.10
conda activate manbing

# 安装依赖
pip install django torch numpy joblib
```

### 2. 数据库初始化
```bash
cd D:\project\manbing\apple3
python manage.py migrate
```

### 3. 创建超级用户
```bash
python manage.py createsuperuser
```

### 4. 启动服务
```bash
python manage.py runserver 8001
```

### 5. 访问系统
- 前端：`http://127.0.0.1:8001/`
- 管理后台：`http://127.0.0.1:8001/admin/`

---

## 默认账号

| 角色 | 用户名 | 密码 |
|------|--------|------|
| 管理员 | gly | 123456 |
| 普通用户 | sn | 123456 |

---

## API 接口

### 房颤检测
| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/af/upload/` | POST | 文件上传检测 |
| `/api/af/predict/` | POST | 手动输入检测 |
| `/api/af/save/` | POST | 保存检测记录 |

### 血糖监测
| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/glucose/input/` | POST | 录入血糖值 |
| `/api/glucose/predict/` | GET | 获取预测结果 |
| `/api/glucose/save/` | POST | 保存血糖记录 |
| `/api/glucose/history/` | GET | 获取历史数据 |

---

## 页面路由

| 路由 | 页面 |
|------|------|
| `/` | 首页 |
| `/login/` | 登录 |
| `/logout/` | 退出 |
| `/af/` | 房颤检测 |
| `/glucose/` | 血糖监测 |
| `/records/` | 我的记录 |

---

## 注意事项

1. **血糖预测需要至少6条历史数据**才能进行预测
2. **5分钟提醒**：建议每5分钟输入一次血糖值
3. **低血糖警告**：当预测未来30分钟内血糖低于70mg/dL时弹窗警告
4. **数据持久化**：血糖数据存储在 localStorage 和后端数据库，刷新页面不丢失

---

## 使用流程

### 房颤检测使用流程

```
1. 登录系统
   ↓
2. 进入「房颤检测」页面
   ↓
3. 选择输入方式：
   - 方式A：上传 CSV/TXT 文件（PPG 信号数据）
   - 方式B：手动粘贴心电数据（逗号分隔的数值）
   ↓
4. 点击「开始检测」按钮
   ↓
5. 查看检测结果：
   - 风险概率（百分比进度条）
   - 预测结果（房颤/正常）
   - 置信度（High/Medium/Low）
   ↓
6. 可选操作：
   - 点击「保存记录」保存到数据库
   - 点击「下载报告」导出文本报告
   ↓
7. 查看历史：在「我的记录」页面查看历史检测记录
```

### 血糖监测使用流程

```
1. 登录系统
   ↓
2. 进入「血糖监测」页面
   ↓
3. 首次使用：连续输入 6 次血糖值（每次间隔约5分钟）
   ↓
4. 已有数据：直接输入新的血糖值
   ↓
5. 系统自动：
   - 记录当前血糖值
   - 基于 XGBoost 模型预测未来30分钟血糖趋势
   - 评估低血糖风险等级
   - 显示血糖曲线和预测曲线图表
   ↓
6. 风险处理：
   - LOW（低风险）：保持健康生活方式
   - MEDIUM（中等风险）：注意饮食和血糖变化
   - HIGH（高风险）：弹窗警告，建议立即补充碳水化合物
   ↓
7. 数据存储：
   - 自动保存到数据库（需登录）
   - 本地 localStorage 备份（刷新不丢失）
   ↓
8. 查看历史：在「我的记录」页面查看历史血糖记录
```

### 操作界面说明

#### 房颤检测页面
- **上传文件区域**：支持 CSV、TXT、NPY 格式
- **手动输入区域**：粘贴心电数据
- **结果区域**：显示概率进度条、预测结果、置信度
- **操作按钮**：保存记录、下载报告

#### 血糖监测页面
- **输入框**：输入血糖值（mg/dL）
- **指标卡片**：当前血糖、预测最低、低血糖概率、风险等级
- **图表区域**：血糖趋势曲线 + 30分钟预测曲线（红色虚线）
- **倒计时提醒**：距离下次输入的剩余时间
- **低血糖弹窗**：预测到低血糖风险时弹出警告

---

## 部署流程

### 开发环境部署（Windows）

#### 1. 克隆或复制项目
```bash
# 将项目复制到目标目录
D:\project\manbing\apple3
```

#### 2. 创建 Python 环境（推荐使用 conda）
```bash
# 创建新环境
conda create -n manbing python=3.10

# 激活环境
conda activate manbing
```

#### 3. 安装依赖
```bash
pip install django torch numpy joblib scikit-learn xgboost
```

#### 4. 配置数据库
```bash
cd D:\project\manbing\apple3

# 初始化数据库（如果已存在 db.sqlite3 可跳过）
python manage.py migrate

# 创建测试账号
python manage.py shell
```
```python
from django.contrib.auth.models import User
User.objects.create_superuser('gly', 'gly@example.com', '123456')
User.objects.create_user('sn', 'sn@example.com', '123456')
```

#### 5. 启动开发服务器
```bash
python manage.py runserver 8001
```

#### 6. 访问系统
- 浏览器打开：`http://127.0.0.1:8001/`

---

### 生产环境部署（推荐使用 Linux + Nginx）

#### 1. 服务器环境准备
```bash
# 更新系统
sudo apt update && sudo apt upgrade -y

# 安装 Python 和相关工具
sudo apt install python3 python3-pip python3-venv nginx git

# 创建项目目录
sudo mkdir -p /var/www/manbing
cd /var/www/manbing
```

#### 2. 部署项目
```bash
# 克隆项目（或通过 SFTP 上传）
git clone <你的仓库地址> .

# 创建虚拟环境
python3 -m venv venv
source venv/bin/activate

# 安装依赖
pip install -r requirements.txt

# 收集静态文件
python manage.py collectstatic
```

#### 3. 配置 Gunicorn
```bash
# 安装 gunicorn
pip install gunicorn

# 创建 gunicorn 配置文件
sudo nano /etc/systemd/system/manbing.service
```
写入以下内容：
```ini
[Unit]
Description=Manbing Gunicorn Service
After=network.target

[Service]
Type=notify
WorkingDirectory=/var/www/manbing
ExecStart=/var/www/manbing/venv/bin/gunicorn --workers 3 --bind unix:/var/www/manbing/manbing.sock chronic_disease.wsgi:application
ExecReload=/bin/kill -s HUP $MAINPID
KillMode=mixed
TimeoutStopSec=5
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

#### 4. 配置 Nginx
```bash
sudo nano /etc/nginx/sites-available/manbing
```
写入以下配置：
```nginx
server {
    listen 80;
    server_name your-domain.com;  # 替换为你的域名或 IP

    location / {
        proxy_pass http://unix:/var/www/manbing/manbing.sock;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    location /static/ {
        alias /var/www/manbing/staticfiles/;
    }
}
```
启用配置：
```bash
sudo ln -s /etc/nginx/sites-available/manbing /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

#### 5. 启动服务
```bash
# 启动 gunicorn
sudo systemctl start manbing
sudo systemctl enable manbing

# 检查状态
sudo systemctl status manbing
```

#### 6. 访问系统
- 浏览器打开：`http://your-domain.com/` 或 `http://your-ip/`

---

### Docker 部署（可选）

#### 1. 创建 Dockerfile
```dockerfile
FROM python:3.10-slim

WORKDIR /app

# 安装依赖
RUN apt update && apt install -y gcc libpq-dev
COPY requirements.txt .
RUN pip install -r requirements.txt

# 复制项目
COPY . .

# 收集静态文件
RUN python manage.py collectstatic --noinput

# 启动
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "chronic_disease.wsgi:application"]
```

#### 2. 创建 docker-compose.yml
```yaml
version: '3'
services:
  web:
    build: .
    ports:
      - "8001:8000"
    volumes:
      - .:/app
    environment:
      - DEBUG=0
      - ALLOWED_HOSTS=*
```

#### 3. 启动
```bash
docker-compose up -d
```

---

### 常见问题排查

| 问题 | 解决方案 |
|------|----------|
| 模型加载失败 | 检查 `models/` 目录下模型文件是否完整 |
| 数据库错误 | 运行 `python manage.py migrate` |
| 端口被占用 | 更换端口：`python manage.py runserver 8002` |
| 中文显示乱码 | 确保文件编码为 UTF-8 |
| 静态文件404 | 运行 `python manage.py collectstatic` |
| CSRF 错误 | 检查 Cookie 配置，确保域名正确 |

---

## 维护与更新

### 备份数据库
```bash
# 备份 SQLite 数据库
cp db.sqlite3 db.sqlite3.backup

# 或使用 mysqldump（如果使用 MySQL）
mysqldump -u root -p manbing > backup.sql
```

### 更新模型
1. 替换 `models/` 目录下的模型文件
2. 重启服务：`sudo systemctl restart manbing`

### 日志查看
```bash
# 查看 gunicorn 日志
sudo journalctl -u manbing -f

# 查看 nginx 错误日志
sudo tail -f /var/log/nginx/error.log
```

---

## 扩展开发

### 添加新模型
1. 将模型文件放入 `models/` 目录
2. 在 `core/views.py` 中加载模型
3. 实现预测逻辑

### 添加新功能
1. 创建 Django App：`python manage.py startapp newapp`
2. 在 `settings.py` 中注册
3. 编写视图和模板

---

## 许可证

本项目仅供学习和参考，AI 模型生成结果仅供参考，不作为医疗诊断依据。

---

## 血糖 3 小时预测（`all/glucose_forecast/`）

与旧血糖接口（`health_core.analyze_glucose`，6 点窗口 17 维 XGB，预测 30 分钟）**并存且互不影响**。

| 模块 | 职责 |
| --- | --- |
| `all/glucose_forecast/series.py` | 采样点 → 5 分钟网格 → 连续段；进餐事件检测 |
| `all/glucose_forecast/habit.py` | 96 桶个人习惯画像（昼夜基线 / 进餐概率 / 响应尺度） |
| `all/glucose_forecast/features.py` | 29 维基础特征 + 6 维 horizon 特征 |
| `all/glucose_forecast/model.py` | `GlobalModel` 与 6 个 `HorizonModel`；`load_from_registry()` 唯一加载入口 |
| `all/glucose_forecast/pipeline.py` | 纯计算：`predict()` 返回曲线/最低值/风险/文案 |
| `all/glucose_forecast_core.py` | 业务层：读库、习惯落库、偏差校准、快照、告警、批量扫描 |

```bash
# 手工跑一次批量预测（服务器 venv 内，cwd=all）
python manage.py run_glucose_forecast --json
python manage.py run_glucose_forecast --user demo --dry-run
```

- 权重在 `all/models/glucose_forecast/`，必须经 `model_registry` 校验后加载；
  **不要**直接放训练端原始 joblib（pickle 包名 `gfc.*` 与本项目不符）。
- 迁移：`python manage.py migrate`（`0009_glucose_forecast`）。
- 页面：`/glucose/forecast/`；接口见根 README §12.5。
