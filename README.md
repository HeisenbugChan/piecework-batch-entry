# Piecework Batch Entry · 计件工资批量录入工作台

<p align="center">
  <strong>Local-first web & LAN mobile workbench for batch piece-rate wage entry, dynamic Excel validation, pre-submit deduplication, and crash-safe reconciliation.</strong><br/>
  轻量级本地优先计件批量录入工作台 —— 支持 PC / 手机局域网扫码协同、动态 Excel 模板校验、四维前置查重与断网“先查后补”对账。
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Frontend-Zero--CDN%20Vanilla%20JS-F7DF1E?logo=javascript&logoColor=black" alt="Zero-CDN Vanilla JS" />
  <img src="https://img.shields.io/badge/Packaging-PyInstaller%20Portable-4B8BBE" alt="PyInstaller Portable" />
  <img src="https://img.shields.io/badge/Tests-30%20Passed-16A34A" alt="30 Tests Passed" />
  <img src="https://img.shields.io/badge/License-MIT-blue" alt="MIT License" />
</p>

---

## 为什么做这个工具？（业务痛点与工程解法）

传统计件工资录入系统中，班组长或库管每次只能录入单条记录。同一批工人当天生产多个产品时，需要重复选择日期、班次、机台和人员名单，既耗时又极易漏录或重复发薪。

| 传统人工录入痛点 | 本工具工程化解决方案 |
| :--- | :--- |
| **重复点选繁琐**：同一班组多个产品需反复提交表单 | **一次选人、批量填数**：支持常用班组保存、高频产品置顶星标与单表实时 `Decimal` 汇总（`ROUND_HALF_UP` 精确到分） |
| **Excel 手工整理易错**：多人分隔符混乱、产品名称空格差异导致写入失败 | **动态生成 3-Sheet 标准模板**：下拉数据验证锁定单选项，隐藏 `_系统字典` 表只读保护；解析时自动识别多空格差异并标红定位到具体行号 |
| **重录与漏录风险高**：网络波动/断网重试容易造成重复发薪 | **四维前置查重 + 串行状态机**：区分 `正常新增 / 完全重复 / 疑似重复 / 批内重复`；提交写入前落盘 `submitting` 状态，崩溃重启自动转 `unknown`，支持**先查原站再补发**与前后增量核账 |
| **手机端操作不便**：无公网部署条件，车间移动端难以协同 | **局域网零配置扫码协同**：内嵌 `segno` SVG 二维码与 6 位随机访问 PIN（内存鉴权、本地环回免密），iPhone Safari 可添加到主屏幕全屏使用 |
| **凭据安全顾虑**：第三方桌面工具存盘明文密码 | **凭证零落盘**：上游 Token 与 PIN 仅驻留进程内存，`RotatingFileHandler` 日志层配置 `RedactingFilter` 自动脱敏，退出服务即刻销毁 |

---

## 界面预览（内置 `--demo` 离线演示模式实拍）

### 1. PC 端多产品填数工作台（常用班组 + 实时高精度试算）
![PC 工作台](docs/screenshots/01-desktop-workbench.png)

### 2. 四维前置查重弹窗（精准拦截重复单据，保留差异对比）
![前置查重弹窗](docs/screenshots/02-excel-validate-and-dedup.png)

### 3. 提交回执与前后增量核账（已跳过重复项 + 原站单号回填）
![提交回执与核账](docs/screenshots/03-receipt-reconcile-resume.png)

### 4. PC 局域网扫码直连 & 移动端自适应工作台
![手机扫码与移动端](docs/screenshots/04-mobile-lan-qr.png)

---

## 系统架构与防重状态机

```mermaid
flowchart LR
    A[PC / 手机浏览器] -->|Loopback 免密 / LAN 6位PIN| B[FastAPI 本地服务 :8765]
    B --> C{录入方式}
    C -->|网页填数| D[Decimal 校验与批量预览]
    C -->|Excel 上传| E[OpenPyXL 3-Sheet 解析]
    D --> F[四维前置查重引擎]
    E --> F
    F -->|正常新增 / 人工确认| G[串行状态机 BatchSubmitter]
    G -->|1. 采集日期基线| H[(上游/演示账务系统)]
    G -->|2. 落盘 submitting 状态| I[(data/receipts.json)]
    G -->|3. 逐条提交 & 超时转 unknown| H
    G -->|4. 前后增量核账 & 回填 batch_id| I
```

---

## 快速开始

### 1. 克隆并安装依赖

```bash
git clone https://github.com/HeisenbugChan/piecework-batch-entry.git
cd piecework-batch-entry
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 一键启动离线演示模式（推荐体验）

无需连接外部工资系统，内置内存模拟后端（预置常用班组、产品单价与历史台账）：

```bash
python run.py --demo
```

启动后浏览器将自动打开 `http://127.0.0.1:8765`（本机免输入 PIN），使用提示中的示例账号 `13800138000` / `demo123`（或任意非空手机号密码）即可完整体验填数录入、Excel 模板下载与解析、查重拦截、提交核账与手机扫码。

### 3. 对接真实业务系统（环境变量 / 启动参数）

```bash
# 方式一：命令行参数
python run.py --upstream-url https://your-wage-api.example.com --port 8765

# 方式二：环境变量
export HELPER_UPSTREAM_URL=https://your-wage-api.example.com
export HELPER_PORT=8765
python run.py
```

---

## Windows 绿色免安装打包

在已安装 Python 3.11+ 的 Windows 电脑上双击运行根目录的 **`build_win.bat`**，脚本会自动创建虚拟环境并调用 `PyInstaller`（基于 [`build_win.spec`](build_win.spec)）生成免 Python 环境的便携版目录：

```text
dist/计件批量录入助手/
├── 计件批量录入助手.exe    # --noconsole 无黑窗静默启动，自动探测空闲端口并拉起浏览器
├── 使用手册.txt
└── _internal/
```

- **端口碰撞容错**：若默认端口 `8765` 被同应用实例占用，再次双击直接拉起已有页面；若被其他程序占用，自动顺延探测 `8766 ~ 8785`。
- **静默日志轮转**：无控制台模式下标准输出自动重定向至 `state/app.log`（超过 2 MB 自动轮转为 `app.log.old`），详见 [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md)。

---

## 自动化测试

测试套件覆盖生命周期、PIN 鉴权与 DNS 重绑定防护、Decimal 精度隔离、Excel 模板验证、四类查重、超时/崩溃恢复与演示模式全链路（30 个测试用例）：

```bash
pytest -q
```

---

## 项目结构

```text
piecework-batch-entry/
├── app/
│   ├── auth_store.py      # 内存级 PIN 会话与共享登录态（手机号脱敏）
│   ├── config.py          # 环境变量配置、Frozen 路径解析与日志脱敏过滤器
│   ├── dedup.py           # 四维前置查重引擎（精确/批内/疑似/新单）
│   ├── demo_upstream.py   # 离线 --demo 演示模式内存上游实现
│   ├── excel_io.py        # 3-Sheet 动态 Excel 模板生成与严格解析校验
│   ├── main.py            # FastAPI 路由、局域网防重放校验与生命周期管理
│   ├── network_info.py    # 局域网物理 IPv4 探测与内联 SVG 二维码生成
│   ├── storage.py         # 原子写盘存储（temp + fsync + os.replace）
│   ├── submitter.py       # 串行状态机、先查后补续传与增量核账引擎
│   ├── upstream.py        # 绕过系统代理的异步 HTTP 客户端（trust_env=False）
│   ├── validator.py       # 字段隔离校验与 Decimal ROUND_HALF_UP 试算
│   └── static/            # 零 CDN 自适应 PC/Mobile 单页前端
├── tests/                 # Pytest 单元、并发冲突与故障注入测试集
├── docs/screenshots/      # 演示界面截图
├── run.py                 # 桌面启动入口（支持 --demo / --port / --pin）
├── build_win.bat          # Windows 一键打包脚本
├── build_win.spec         # PyInstaller --onedir --noconsole 配置
└── DEPLOY_WINDOWS.md      # Windows 局域网部署与 iPhone Safari 指南
```

---

## License

本项目基于 [MIT License](LICENSE) 开源。
