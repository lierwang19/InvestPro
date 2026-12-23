# 通达信本地数据管道

## 首批：官网采集与独立验证

在项目根目录运行（Linux Python 3.10+，仅标准库）：

```bash
python3 scripts/etl/tdx_sync/sync_official.py --start 20261022 --end 20261026
```

默认写入 `data/tdx_local/`：`catalog.sqlite` 记录下载版本，`raw/` 按 SHA256 保留原始包，
`validation/market.db` 是独立验证库，`reports/` 保留运行与估值候选报告。
该入口没有生产库参数。不要把验证库复制覆盖生产库。

- 日线补齐指定区间的缺失包，复查最近三个候选日期；`--recheck-all` 复查更早包。
- 财务默认从 `20241231` 起检查清单 MD5/大小，可用 `--financial-since YYYYMMDD` 扩大范围。
- GBBQ 使用 ETag/Last-Modified 检查更新，完整保存事件；异常和冲突记录带 `problem`。
- 支持 `--dates`（显式指定交易日列表）、`--financial-only`（仅同步财报与股本变迁）、`--root`（指定输出根目录），以及 `--offline`（只复用已经校验的档案）和 `--proxy URL`（设置本次下载代理）。
- 失败和未就绪包返回退出码 1，成功包按来源事务提交，重跑补齐失败项。
- `sync_official.py` 支持通过 `--dates` 接收显式交易日（由 `scripts/tools/tdx_observation.py` 从 `config/tdx_trading_calendar.json` 提供）；仅在未传 `--dates` 时回退为按工作日探测，工作日 404 记录为待核实缺口，不能直接解释为休市。
- 原始交易价格进入 `daily_price`；无成交记录只进 `records`，不制造 K 线。
- 前复权通过 `adjust_prices.py` 显式指定 `mode`，不替换原价表。
- 财报依据公告日筛选；`sync_official.py` 本身仅在 `data/tdx_local/validation/market.db` 中输出验证候选，下游生产 PB/PE_TTM（`market_valuation`）与打分（`scripts/scoring/build_portfolio.py`）已通过 `config/tdx_production.json`、`config/current_pb.json`、`web/backend/services/canonical_valuation.py` 与 `operations/data_center_worker.py` 正式启用。
- 历史财报包可能被修订；公告日过滤不等于还原当时所知的原始财报版本。

券商导出包含 `代码/现价/市净率/市盈(TTM)` 时，可以用导出自身的价格作对照：

```bash
python3 scripts/etl/tdx_sync/compare_valuation.py \
  --database data/tdx_local/validation/market.db \
  --export /path/to/broker.xls --as-of 20261023 \
  --output output/tdx-valuation-comparison.json
python3 -m unittest scripts.tests.test_tdx_pipeline scripts.tests.test_tdx_forward_adjustment -v
```

格式解析、估值对照与管线回归测试见 `scripts/etl/tdx_sync/formats.py`、`scripts/etl/tdx_sync/compare_valuation.py` 与 `scripts/tests/test_tdx_pipeline.py`。
`sync_official.py` 验证库中的 PB 候选保留按快报公告日筛选的 `pb_latest_disclosed` 与正式财报口径；下游生产 PB/PE_TTM 估值与打分接入详见 `config/tdx_production.json`、`config/current_pb.json`、`web/backend/services/canonical_valuation.py` 与 `operations/data_center_worker.py`。

`gbbq_keys.hex` 是旧验证工具采用的格式查表数据前 4168 字节，来源为
https://raw.githubusercontent.com/rainx/pytdx/master/pytdx/reader/gbbq_reader.py 。
读取时检查 SHA256 `0dda18cefbddb62f6dc94af32753d7f2494f141fde0744a2de987a7264eee675`，
不动态下载或执行上游代码。解码与校验实现见 `scripts/etl/tdx_sync/formats.py` 及 `scripts/tests/test_tdx_pipeline.py`。

## 旧 Windows 同步实验

以下保留原有实验说明。首批入口不调用这些写入暂存库的旧脚本，也没有安装 Windows 定时任务；当前生产数据源与主备规则见 [config/tdx_production.json](../../../config/tdx_production.json)。

### TDX 日线自动同步（旧实验，目标库：暂存库）

将本地 TDX（平安证券客户端）下载的日线 `.day` 文件同步到工作站暂存库
`myinvestmentsystem/data/tdx_day_staging.db`（禁止指向正式生产库 `data/market.db`）。
当前生产主备规则详见 [config/tdx_production.json](../../../config/tdx_production.json)。

## 目录结构

```
scripts/etl/tdx_sync/
├── export_tdx_day.py      # TDX 机器端：扫描 + 打包 .day → tar.gz
├── import_tdx_sync.py     # 工作站端：解包 + 调用现有 ETL 函数入库
├── sync_tdx_daily.ps1     # 入口：打包 → SFTP 传输 → 远程导入（Windows 端）
└── README.md              # 本文件
```

## 数据流

```
TDX 机器 (Windows)                     工作站 (<WORKSTATION_IP>)
D:\Stocks\TDX\vipdoc\
  sh\lday\sh*.day  ──┐
  sz\lday\sz*.day  ──┤  1. export_tdx_day.py
  bj\lday\bj*.day  ──┘     打包 → tdx_day_YYYYMMDD_HHMMSS.tar.gz
                               │
                               │  2. SFTP 上传
                               ▼
                          ~/tdx_sync/incoming/tdx_day_*.tar.gz
                               │
                               │  3. SSH 远程执行
                               ▼
                          ~/myinvestmentsystem/
                            python3 scripts/etl/tdx_sync/import_tdx_sync.py --db data/tdx_day_staging.db
                               │
                               │  4. 解析 .day (32 字节/条)
                               ▼
                          data/tdx_day_staging.db  (暂存库 daily_price 表, 幂等 upsert)
```

## 前置条件

| 项目 | TDX 机器 | 工作站 |
|------|---------|--------|
| Python | 3.8+（仅标准库） | 3.10+ + pandas |
| 网络 | 能 SSH/SFTP 到工作站 | 接受 SSH 连接 |
| 路径 | `D:\Stocks\TDX\vipdoc\{sh,sz}\lday\*.day` | 项目根有 `stock_industry_base.csv` 与 `data/` 目录（写入暂存库 `data/tdx_day_staging.db`） |
| 凭据 | SSH 免密（建议配置 SSH key） | 同左 |

### SSH 免密（一次性）

在 TDX 机器上执行：
```powershell
# 生成密钥（如已有可跳过）
ssh-keygen -t ed25519

# 将公钥追加到工作站
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh <SSH_USER>@<WORKSTATION_IP> "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"

# 验证
ssh <SSH_USER>@<WORKSTATION_IP> "echo ok"
```

## 手动运行

### 1. 仅打包（TDX 机器）
```powershell
cd D:\Projects\myinvestmentsystem\scripts\etl\tdx_sync
python export_tdx_day.py --tdx-root "D:\Stocks\TDX" --recent-days 1 --out tdx_day_test.tar.gz
```

### 2. 仅导入（工作站）
```bash
cd ~/myinvestmentsystem
# --db 必须指向暂存库，禁止指向正式 data/market.db
python3 scripts/etl/tdx_sync/import_tdx_sync.py --tar /tmp/tdx_day_test.tar.gz --db data/tdx_day_staging.db
```

### 3. 全流程（TDX 机器，一步到位）
```powershell
cd D:\Projects\myinvestmentsystem\scripts\etl\tdx_sync
.\sync_tdx_daily.ps1
# 干跑（不实际执行，只打印将做什么）
.\sync_tdx_daily.ps1 -DryRun
```

### 4. 只同步指定股票
```powershell
.\sync_tdx_daily.ps1 -Codes "000001.SZ,600000.SH"
```

## 定时任务（旧实验示例：Windows Task Scheduler）

以下 Windows 定时任务示例仅保留供旧实验参考（不用于当前生产发布流）。

### 方法 A：PowerShell 命令创建（旧实验示例）

在 TDX 机器上以管理员身份打开 PowerShell，执行：

```powershell
# 创建计划任务：每个工作日 16:30 运行（写入工作站暂存库）
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At 4:30PM
$action  = New-ScheduledTaskAction `
    -Execute "pwsh" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"D:\Projects\myinvestmentsystem\scripts\etl\tdx_sync\sync_tdx_daily.ps1`"" `
    -WorkingDirectory "D:\Projects\myinvestmentsystem\scripts\etl\tdx_sync"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask `
    -TaskName "TDX_Daily_Sync" `
    -Trigger $trigger `
    -Action $action `
    -Settings $settings `
    -Description "收盘后同步 TDX 日线到工作站暂存库 data/tdx_day_staging.db"
```

### 方法 B：任务计划程序 GUI（旧实验示例）

1. 打开"任务计划程序" → 创建任务
2. 常规：名称 `TDX_Daily_Sync`，勾选"使用最高权限运行"
3. 触发器：每周 → 一/二/三/四/五 → 16:30
4. 操作：启动程序
   - 程序：`pwsh`（或 `powershell`）
   - 参数：`-NoProfile -ExecutionPolicy Bypass -File "D:\Projects\myinvestmentsystem\scripts\etl\tdx_sync\sync_tdx_daily.ps1"`
   - 起始于：`D:\Projects\myinvestmentsystem\scripts\etl\tdx_sync`
5. 设置：
   - 勾选"如果过了计划开始时间，立即启动任务"
   - 任务时限：2 小时
   - 取消"如果任务运行超过 X 小时则停止"

## 日志

- **TDX 机器**：`scripts/etl/tdx_sync/sync_tdx_daily.log`
- **工作站**：`~/tdx_sync/import_YYYYMMDD_HHMMSS.log`
- **导入脚本**：stdout 打印进度，失败清单写 `logs/tdx_missing_files.csv` / `logs/tdx_empty_files.csv`

## 幂等性

`import_tdx_day_to_db.py` 的 `upsert_daily_price` 使用
`ON CONFLICT(ts_code, trade_date) DO UPDATE`，重复运行同一批数据不会产生重复记录。
因此：
- 同步失败后重跑是安全的
- 同一天的数据多次导入只会覆盖
- 增量模式（`--recent-days N`）只打包最近修改的文件，减少传输量

## 与现有 ETL 及生产规则的关系

上述 Windows `.day` 同步脚本仅为旧实验工具，仅写入暂存库 `data/tdx_day_staging.db`，**不直接写入生产库 `data/market.db`，也不是当前每日收盘后的生产优先通道**。

- 当前生产主备数据源与正式库规则以 [config/tdx_production.json](../../../config/tdx_production.json) 为准（`primary: official`、`backup: validated_windows`、正式库 `data/market.db`）。
- `import_tdx_sync.py` 仅用于将本地导出的 `.day` 归档解包写入独立暂存库（如 `data/tdx_day_staging.db`）做对照或实验，不再替代官网或在线主通道。

## 注意事项

1. **北交所**：默认跳过 `.BJ`。如需包含北交所标的，导出阶段需传 `--markets sh,sz,bj`，且手动运行 `import_tdx_sync.py` 导入时还需显式传 `--skip-bj 0`（注意：Windows 包装脚本 `sync_tdx_daily.ps1` 固定向远端传入 `--skip-bj 1`，不会导入 `.BJ`）。
2. **复权**：TDX `.day` 文件是**不复权**价格；如需前复权需用 `get_market_data_db_robust.py --adjust qfq`
3. **文件完整性**：TDX 正在运行时 `.day` 文件可能正在写入，建议等 TDX 更新完成后再同步（15:30 后一般已更新完）
4. **大文件**：全市场 ~12000 个 `.day` 文件打包后约 50–80MB，SFTP 传输约 1–2 分钟（取决于带宽）
