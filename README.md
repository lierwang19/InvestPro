简体中文 | [English](README.en.md)

# InvestPro（MyInvestmentSystem）

**本地优先的开源个人投资分析、估值选股与账单管理系统**，面向 A 股与港股个人投资者，集持仓分析、估值选股、K 线复盘、交割单导入与本地行情数据中心于一体。

当前最新版本：**v1.0.6**（详见 [发布说明](docs/RELEASE_NOTES.md)） · [CNB 国内高速 Releases](https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases) · [GitHub Releases](https://github.com/lierwang19/MyInvestmentSystem/releases) · [问题反馈](https://github.com/lierwang19/MyInvestmentSystem/issues)

---

## 目录

- [项目简介](#项目简介)
- [隐私与本地优先](#隐私与本地优先)
- [核心功能](#核心功能)
- [快速开始](#快速开始)
- [首次数据初始化](#首次数据初始化)
- [可选配置](#可选配置)
- [技术栈](#技术栈)
- [项目结构](#项目结构)
- [免责声明](#免责声明)
- [开源与链接](#开源与链接)

---

## 项目简介

InvestPro（仓库名 `MyInvestmentSystem`）是一套可完全在本机运行的个人投资研究与记账工具：

- **个人使用友好**：提供 Windows / macOS 桌面安装包，也可以 Docker 一键部署或本地源码运行。
- **数据自有**：账户、持仓、交易与行情数据保存在本机 SQLite 数据库中，不依赖云端账户体系。
- **研究闭环**：从本地行情与财务数据出发，串联「估值选股 → 自选跟踪 → 持仓分析 → K 线复盘 → 账单录入与做 T 统计 → 策略回测」。

---

## 隐私与本地优先

- **本地 SQLite 存储**：核心数据保存在数据目录下的 `data/user_data.db`（账户账本、持仓、交易、自选、设置等）与 `data/market.db`（本地行情、财务与估值数据）；`data/reference_data.db` 用于存放可重建的公共基础数据与缓存。Docker 部署时 `./data` 以目录形式挂载，SQLite WAL/SHM 文件与主库始终位于同一卷中。
- **默认仅本机访问**：桌面版与 `.env.example` 默认绑定 `127.0.0.1` 并启用单用户免密模式。`ADMIN_TOKEN` 仅保护写操作（`POST` / `PUT` / `PATCH` / `DELETE`）API 请求，不会限制只读 `GET` 接口，后者可能暴露持仓与账户数据；请勿将服务直接暴露到公网，如需远程访问，应配置完整的反向代理身份认证与 HTTPS，或通过私有 VPN 访问。
- **在线 AI 可选（配置后才会调用）**：AI 分析默认不会在未配置时外部调用。当你通过「系统设置」或环境变量（如 `SGLANG_BASE_URL` / `SGLANG_MODEL`、`LLM_BASE_URL` / `LLM_MODEL`、`LLM_API_KEY` / `DEEPSEEK_API_KEY`）配置了本地或云端大模型服务后，触发 AI 分析时会优先使用可达的本地模型端点，否则将必要的分析输入发送至你所配置的模型服务商（支持 DeepSeek 或其他 OpenAI 兼容接口）。如不希望分析输入被发送至第三方，请不要配置在线模型凭据，并仅将本地端点指向可信服务。
- **行情同步按需联网**：初始化或增量同步市场数据时，会按配置访问公开行情数据源（如 Tushare）或读取本机通达信目录。

---

## 核心功能

### 1. 多账户与持仓分析

- 统一管理 A 股与港股多账户、多券商持仓，支持港币汇率折算。
- 实时行情联动计算市值、盈亏、仓位与行业权重。
- 展示 PB / PE / ROE、距 1 年 / 3 年 / 历史低点涨幅、胜算与目标仓位参考。
- 持仓盈亏列支持按「盈亏比例降序 → 盈亏比例升序 → 盈亏金额降序 → 盈亏金额升序」循环排序。
- 提供账户总览、组合总览、已清仓归档与分红复盘等视图。

### 2. 估值选股与自选跟踪

- **三因子估值评分**：以行业锚定 PB（权重 0.4）、行业锚定 PE_TTM（权重 0.4）与距 1 年低点涨幅（权重 0.2）综合打分，规则与行业锚点集中定义在 `config/scoring.yaml`。
- **风险筛选**：ST 股票（名称含 ST / 退市或风险标记为 ST）始终强制硬剔除；负债率、商誉/无形资产、控股股东质押率等财务风险与非 ST 重大事件以风险标签形式保留，支持在估值选股页按「全风险 / 低风险 / 排高风险 / 高风险」快捷筛选。
- **盈利质量预警**：优选池提供「扣非 PE(TTM)」列，对扣非 TTM ≤ 0 或扣非/归母占比过低的标的给出醒目标记。
- **RPS 相对强度选股**：内置 RPS 相对强度筛选器，可按强度区间与条件筛选标的。
- **自选股跟踪与策略回测**：支持自选池跟踪、策略配置、操作建议与回测中心。

### 3. 交互式 K 线工作台

- K 线、成交量、RPS 与 PB 多图联动展示。
- 个股工作台自动标注当前账户的历史买入（`B`）与卖出（`S`）操作标记：同日多笔同方向自动去重聚合，日内做 T 以上下分离方式展示（`B` 锚定最低价下方、`S` 锚定最高价上方，仅做像素偏移不拉伸 Y 轴）。
- 悬浮对应日期时，在 Tooltip 中同步展示当日实际成交价与股数，并与前复权 K 线价格明确区分。
- 切换股票/账户或增删改交易记录后自动刷新标记。

### 4. 账单导入与做 T 分析

- 支持多券商交割单**单文件与多文件批量导入**：自动按文件内真实交易日期从早到晚排序录入，自动跳过同批完全重复文件并拦截日期区间重叠文件。
- 资金流水管理：记录出入金、费用与转账流水，支持幂等导入。
- 分红与历史已清仓持仓复盘。
- 国债逆回购到期配对与新股扣款配对。
- 做 T 交易导入与日内做 T 收益统计。
- 可选截图导入（基于本地 OCR，支持识别股票交易/交割单截图及同花顺 App「逆回购记录」截图，入库前提供预览与重复项校验）。

### 5. 本地行情与财务数据中心

- 基于通达信官方盘后日线与财务报告构建本地 `market.db`，覆盖行情、财务指标、估值与行业分类。
- 支持股本变迁（`gbbq`）与公司行为数据的自动校验、前复权校验与同步。
- 内置后台数据同步与维护任务（Docker 部署中的 `worker` 服务持续执行数据中心任务）。
- 支持指定本机通达信目录以同步 `incon.dat` / `tdxhy.cfg` 行业分类；macOS / Linux 亦提供相应同步指引。

### 6. AI 诊断与简报（可选）

- 在「系统设置 → 数据与运维 → 高级配置 → AI 大模型配置」中填入 API Key（并可按需配置接口地址与模型名称），即可启用组合/自选/选股 AI 诊断、个股 AI 风险分析与 AI 简报。
- 未配置或未启用时，所有核心分析与账单功能仍可离线使用。

---

## 快速开始

### 方式一：桌面安装包（推荐，个人使用最省心）

前往 [CNB 国内高速 Releases](https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases)（推荐国内网络）或 [GitHub Releases](https://github.com/lierwang19/MyInvestmentSystem/releases) 下载对应平台的安装包（当前最新版本 **v1.0.6**，详见 [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)）：

| 平台 | 安装包 | 说明 |
| --- | --- | --- |
| Windows (x64) | `InvestPro-Setup-Windows-x64.exe` | 双击安装，启动后自动打开 `http://127.0.0.1:8080/`；覆盖升级保留用户 `data/`、`config/`、`logs/` |
| macOS (Apple Silicon, macOS 13.0+) | `InvestPro-macOS-arm64.dmg` | 拖入「应用程序」后双击运行 |

> 当前安装包尚未配置 Windows 代码签名与 Apple 公证证书。首次打开若遇到系统提示「未知开发者」（Windows SmartScreen / macOS Gatekeeper），请选择「仍要运行」或在右键菜单 /「系统设置 → 隐私与安全性」中确认打开。
>
> 桌面版无需安装 Docker、Python 或 Git，数据默认保存在系统用户数据目录下的 `data/` 中（可通过系统托盘图标 →「打开数据目录」快速定位）。

### 方式二：Docker Compose

**Windows PowerShell 一键脚本**（自动检测/安装 Git 与 Docker Desktop 并启动）：

```powershell
irm https://raw.githubusercontent.com/lierwang19/MyInvestmentSystem/main/scripts/install_windows.ps1 | iex
```

**macOS / Linux / 已有 Docker 环境**：

```bash
git clone --recursive https://github.com/lierwang19/MyInvestmentSystem.git
cd MyInvestmentSystem
cp .env.example .env
# 按需编辑 .env（至少填写行情同步所需的 Tushare Token）
docker compose up -d --build
```

启动后浏览器访问 `http://127.0.0.1:8080/`。

`docker-compose.yml` 包含三个服务：

| 服务 | 作用 | 默认宿主端口 |
| --- | --- | --- |
| `frontend` | Vue 3 前端静态站点（Nginx 反向代理 `/api`） | `${BIND_HOST:-127.0.0.1}:8080` |
| `backend` | FastAPI 后端 API 与定时任务 | `${BIND_HOST:-127.0.0.1}:8001`（容器内 8000） |
| `worker` | 后台数据中心同步/维护任务 | 无对外端口 |

> **安全提示**：`.env.example` 默认使用 `BIND_HOST=127.0.0.1`、`SINGLE_USER_MODE=1` 与 `ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS=true`，仅适合本机单人使用。如需改为局域网访问，必须同时设置 `BIND_HOST`、`SINGLE_USER_MODE=0`、`ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS=false`，并配置强随机 `ADMIN_TOKEN`。注意 `ADMIN_TOKEN` 只保护写操作（`POST` / `PUT` / `PATCH` / `DELETE`）API 请求，不保护只读 `GET` 接口（可能暴露持仓/账户数据）；请勿将服务直接暴露到公网，远程访问应通过反向代理身份认证 + HTTPS 或私有 VPN。

### 方式三：本地开发

**环境要求**：Python 3.11、Node.js 24、Git（以及已初始化的 `pytdx3` 子模块）。

1. 克隆仓库并初始化子模块：

```bash
git clone --recursive https://github.com/lierwang19/MyInvestmentSystem.git
cd MyInvestmentSystem
```

2. 启动后端（FastAPI + Uvicorn，默认监听 `127.0.0.1:8001`，与前端 Vite 代理一致）：

```bash
python3.11 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r web/backend/requirements.txt
pip install ./pytdx3
uvicorn web.backend.main:app --reload --host 127.0.0.1 --port 8001
```

3. 启动前端（Vite 开发服务器，默认 `http://localhost:5173`，`/api` 代理至 `http://localhost:8001`）：

```bash
(cd web/frontend && npm ci && npm run dev)
```

4. 常用检查与测试（以下命令均在仓库根目录执行）：

```bash
# 前端类型检查与构建
(cd web/frontend && npm run build)

# 前端单元测试
(cd web/frontend && npm test)

# 后端测试环境（需要 uv 与 Python 3.11）
bash scripts/tools/setup_backend_tests.sh
.test-env/venv/bin/python -m pytest

# 仓库不变量检查（后端不变量/只读测试 + 子模块检查 + 前端类型检查）
bash scripts/tools/check_invariants.sh
```

---

## 首次数据初始化

首次运行后，账户账本数据库 `data/user_data.db` 会自动创建；行情数据库 `data/market.db` 可通过以下两种方式之一初始化：

1. **已有 `market.db`（最快）**：将 `market.db` 复制到数据目录下的 `data/market.db`（桌面版可点击系统托盘图标 →「打开数据目录」），重启或等待约 10 秒自动识别生效；若已是最新交易日则不再重复同步，落后时会自动增量补齐。
2. **从零初始化**：打开网页进入「基础数据 → 行情与财务」，点击「从零初始化本地行情库」，系统将联网拉取并初始化本地行情与财务库（首次约需 10～30 分钟，之后每日增量更新通常只需数十秒）。

---

## 可选配置

- **AI 大模型（可选）**：进入「系统设置 → 数据与运维 → 高级配置 → AI 大模型配置」，填入 DeepSeek 或其他 OpenAI 兼容接口的 API Key、接口地址与模型名称并保存；也可通过环境变量（如 `LLM_API_KEY` / `DEEPSEEK_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` 或本地端点 `SGLANG_BASE_URL` / `SGLANG_MODEL`）配置。配置后，触发 AI 分析时会将必要的分析输入发送至对应模型端点。
- **通达信目录同步（可选）**：进入「基础数据 → 行业分类 → 设置通达信目录」，通过系统原生目录选择框指定本机通达信安装目录，后续自动读取最新 `incon.dat` 与 `tdxhy.cfg`。Docker 部署也可通过 `.env` 中的 `TDX_CLIENT_DIR` 以只读方式挂载本机通达信目录。
- **主要环境变量**（见 `.env.example`）：

| 变量 | 说明 |
| --- | --- |
| `TUSHARE_TOKEN` / `ts_token` | 行情数据同步使用的 Tushare Token |
| `BIND_HOST` | 宿主机端口绑定地址，默认 `127.0.0.1` |
| `SINGLE_USER_MODE` | 单用户免密模式开关，默认 `1` |
| `ADMIN_TOKEN` | 管理员令牌；开放外部访问时必须配置强随机值 |
| `ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS` | 是否允许未认证的特权运维操作，默认仅本机模式开启 |
| `TZ` | 时区，默认 `Asia/Shanghai` |
| `TDX_CLIENT_DIR` | 可选：本机通达信目录，Docker 以只读卷挂载到 `/tdx_client` |
| `SGLANG_BASE_URL` / `SGLANG_MODEL` | 可选：OpenAI 兼容模型服务地址与模型名称（也可在网页设置中配置） |

---

## 技术栈

- **后端**：Python 3.11、FastAPI、Uvicorn、SQLite（WAL 模式）、pandas、NumPy、APScheduler、Tushare、AkShare。
- **前端**：Vue 3 + TypeScript、Vite、Element Plus、ECharts（vue-echarts）、Pinia、Vue Router、vue-i18n，测试使用 Vitest。
- **数据与策略**：通达信官方日线 / 财报 / 股本变迁（`gbbq`）解析与校验、估值评分管线（`config/scoring.yaml`）、策略引擎与回测。
- **桌面端**：PyInstaller + pystray 启动器、Inno Setup（Windows 安装器）、macOS `.dmg` 打包。
- **发布流水线**：GitHub Actions 在推送 `v*` 标签时构建 Windows / macOS 安装包，包含无头启动冒烟测试（`.github/workflows/release-desktop.yml`）。

---

## 项目结构

```text
MyInvestmentSystem/
├── web/
│   ├── backend/          # FastAPI 后端：API 路由、服务、调度器、数据库迁移与安全校验
│   └── frontend/         # Vue 3 + Vite 前端单页应用
├── desktop/              # PyInstaller 桌面端启动器、安装器脚本与种子数据
├── scripts/
│   ├── etl/              # 行情、财务、行业分类与通达信数据同步/ETL（含 tdx_sync/）
│   ├── scoring/          # 估值评分与候选池构建
│   ├── strategy/         # 策略引擎与回测
│   ├── tools/            # 运维、校验、冒烟测试与测试环境安装脚本
│   └── tests/            # 后端与 ETL 测试套件
├── config/               # 评分与策略配置、行业锚点、通达信元数据
├── docs/                 # 发布说明与项目文档
├── operations/           # 数据中心后台任务与运维脚本
├── tests/                # 领域与端到端测试
├── pytdx3/               # 项目内置的通达信行情客户端子模块
├── stock_industry_base.csv
├── stock_list_a.csv
├── docker-compose.yml
├── .env.example
└── README.md / README.en.md
```

---

## 免责声明

本项目为开源个人工具，所有行情、财务指标、评分模型、回测结果及 AI 输出内容仅供个人账单管理与公开市场数据分析研究参考，不构成任何证券投资建议。投资有风险，决策需谨慎。

---

## 开源与链接

- 仓库地址：<https://github.com/lierwang19/MyInvestmentSystem>
- 发布说明：[docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)
- 下载安装包：[GitHub Releases](https://github.com/lierwang19/MyInvestmentSystem/releases)
- 问题反馈：[GitHub Issues](https://github.com/lierwang19/MyInvestmentSystem/issues)
- 子模块 `pytdx3`：<https://github.com/lierwang19/pytdx3>

本仓库当前未附带独立的 `LICENSE` 文件；第三方依赖与子模块 `pytdx3` 遵循其各自许可。如需商业使用或再分发，请先联系维护者确认授权。
