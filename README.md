# SC2_Playback_QandA_System

《星际争霸 II》（SC2）回放问答与模型对比系统。

## 项目简介

本项目围绕 SC2 游戏回放开展数据解析与整理，为后续回放问答和模型效果对比提供数据基础。项目按照任务书分阶段实现，并保存各阶段的代码、运行结果和核对记录。

当前已完成 T00—T07 的环境准备、回放解析、模型服务、提示对比、查询与说明检索、固定混合问答流程，以及会话接口和输入预算验收。T08 状态图、三类路线、补条件恢复、取消及有界执行已完成阶段验收：72 项回归测试与 8 份固定真实记录核对通过。现有入口包括命令行脚本和本机 HTTP 模型服务。

T03 已完成三版推理、模板选型和预留题复核。示例版作为后续提示基线，复核发现它仍会遗漏数值和证据不足的理由。

T04 已在回放 A 上跑通真实查询问答。首条联调的查询结果正确，模型答对差值并列出来源，但遗漏了双方各自的矿量。

T06 后续在 A、B 上验证了双方数值、字段解释和两类来源同时输出。T07 会话接口可处理限定追问、换局与新会话隔离；交互入口将在 T08 接入。

### 当前功能

- 读取 JSON 配置，显示配置内容与 Python 解释器路径。
- 使用 `sc2reader` 读取回放基本信息、玩家信息和玩家统计事件。
- 检查双方共同采样点、重复记录和数据冲突。
- 核对矿、气、活跃工人数的原始统计值与解析值，区分缺失、异常与解析差异。
- 按回放编号和采样范围导出统计记录、比赛信息、统计核对材料和 Markdown 检查报告。
- 在 GPU 上加载本地 Qwen3-1.7B，使用模型对话模板生成短回答并记录运行结果。
- 启动本机模型服务，查看模型状态，通过 HTTP 请求取得真实生成结果。
- 从独立 Python 客户端调用模型服务，展示回答、耗时并记录调用结果。
- 用 BGE 检索说明片段，通过回答模型生成带资料引用的解释。
- 用 LangChain Runnable 连接查询、检索和混合回答，保留逐步证据。
- 按会话编号管理条件与有限历史，处理限定追问并重新取数。
- 对聊天模板处理后的输入计算 token，裁剪旧历史，必要证据超限时停止生成。

当前已解析回放 A、B、C，来源和用途见下方示例回放表。时间字段保留为 `game_loop`，字段定义与处理规则见 [字段说明](docs/fields.md)。

## 目录结构

```text
SC2_Playback_QandA_System/
├── configs/
│   ├── example.json              # 配置读取示例
│   ├── execution.json            # T08 整轮请求时间预算
│   ├── model.json                # 回答模型版本、位置和生成设置
│   └── retrieval.json            # T05 向量模型和检索设置
├── data/
│   ├── raw/                      # 原始 .SC2Replay 文件
│   ├── decoded/
│   │   └── {A,B,C}_tracker_stats.json # 三局的已解码统计字典与检查结果
│   ├── processed/
│   │   ├── {A,B,C}_info.json      # 各局比赛信息与采样点摘要
│   │   └── {A,B,C}_stats_sample.csv # 各局已导出的统计
│   └── manifest.csv              # 回放来源、校验值与版本清单
├── docs/
│   ├── fields.md                 # 字段定义及异常处理规则
│   ├── replay_tools.md           # T04 工具接口与错误说明
│   └── flow.md                   # T08 状态图节点和字段
├── eval/
│   ├── dev_A.jsonl                # T03 回放 A 开发题、输入证据与参考答案
│   └── holdout_A.jsonl            # T03 选型后的复核题
├── knowledge/
│   ├── notes.jsonl               # T05 检索用说明及其来源
│   └── notes_index.npz           # T05 向量、资料编号和版本
├── prompts/
│   ├── answer.txt                # 初步选定的回答模板
│   ├── direct.txt                # 直接提问
│   ├── rules.txt                 # 加入回答规则和格式
│   ├── examples.txt              # 在规则版基础上加入示例
│   ├── tool_request.txt          # T04 工具选择与请求格式
│   └── retrieval_rules.txt       # T05 检索回答规则
├── results/
│   ├── T00/                      # 环境练习与排错记录
│   ├── T01/                      # 检查报告、人工复核与运行记录
│   ├── T02/                      # 模型实际推理记录
│   ├── T03/                      # 提示对比与复核
│   ├── T04/                      # 工具联调和扩充检查报告
│   ├── T05/                      # 检索、回答与核对记录
│   ├── T06/                      # 混合问答及长输入运行记录
│   └── T07/                      # 会话验收汇总
├── src/
│   ├── chain.py                  # T06 共享 Runnable 与固定链
│   ├── context.py                # T07 会话存储与追问查询
│   ├── prompt_budget.py          # T07 输入裁剪与预算记录
│   ├── execution.py              # 单次图请求的模型调用额度与计数
│   ├── graph.py                  # T08 StateGraph 与会话调用接口
│   ├── rag_qa.py                 # T05 检索后生成说明回答
│   ├── build_index.py            # T05 说明向量索引构建
│   ├── retrieval.py              # T05 说明片段检索
│   ├── tools.py                  # T04 回放信息与统计查询
│   ├── evaluation/
│   │   └── run_prompt_comparison.py # T03 三版提示批量推理
│   ├── examples/
│   │   └── read_config_example.py  # 配置读取示例（T00）
│   ├── replay/
│   │   ├── tool_qa.py             # T04 查询问答与运行记录
│   │   ├── tool_request.py        # T04 生成和校验工具请求
│   │   ├── parse_replay.py         # 回放解析与数据导出（T01）
│   │   ├── stats_validation.py    # 统计字段检查
│   │   └── report_generator.py    # 数据检查报告
│   └── model/
│       ├── model_inference.py     # 本地模型直接推理（T02）
│       ├── model_service.py       # 本机 HTTP 模型服务
│       └── model_client.py        # 独立 HTTP 客户端
├── tests/
│   ├── test_chain.py             # 固定链与混合证据测试
│   ├── test_context.py           # 会话隔离、追问与切换测试
│   ├── test_prompt_budget.py     # 长度预算测试
│   ├── test_execution.py         # 调用上限、失败计数与逐轮隔离测试
│   ├── test_deadline.py          # 截止时间、超时停止与剩余等待测试
│   ├── test_graph_retries.py     # 参数修复与工具共享重试额度测试
│   ├── test_graph.py             # 状态图路径测试
│   ├── verify_context_acceptance.py # T07 真实查询与预算验收汇总
│   ├── verify_graph_acceptance.py # T08 测试与真实日志验收汇总
│   ├── test_stats_validation.py   # T01 统计字段边界测试
│   ├── test_export_records.py     # T01 导出结果与源数据对应检查
│   ├── test_tools.py              # T04 查询工具测试
│   ├── test_tool_request.py       # T04 工具请求校验测试
│   ├── test_tool_qa.py            # T04 查询问答流程测试
│   └── verify_acceptance.py      # T02 真实模型服务验收，单独运行
├── .gitignore
├── requirements.txt             # 当前使用的第三方依赖
└── README.md
```

`.venv/` 为本地虚拟环境目录，由使用者创建，不纳入版本控制。

新增文件默认按用途归入仓库：程序放入 `src/` 对应子目录，测试和验收脚本放入 `tests/`，配置放入 `configs/`，运行记录放入 `results/`。模型权重等大文件可存放在仓库外；其他例外应先说明理由并经项目维护者确认。

## 安装与运行

以下命令适用于 Windows PowerShell。项目当前使用 Python `3.12.10`，回放解析依赖 `sc2reader==1.9.0`；已安装的模型阶段依赖见 `requirements.txt`。现阶段的配置读取与回放解析无需 GPU，也无需启动 SC2 游戏客户端。

### 1. 获取项目

```powershell
git clone https://github.com/Rozen-a/SC2_Playback_QandA_System.git
Set-Location .\SC2_Playback_QandA_System
```

如果已经克隆项目，直接进入包含 `src/`、`data/` 和 `requirements.txt` 的仓库根目录。后续命令均在该目录执行。

### 2. 创建环境并安装依赖

```powershell
python -m venv --system-site-packages .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

已有 `.venv` 时跳过创建步骤。命令直接使用虚拟环境解释器，无需先激活环境。

本项目当前继承基础 Python 的软件包：`transformers==5.20.2` 和现有 GPU 版 PyTorch 安装在基础 Python 中，`fastapi==0.162.0`、`uvicorn==0.54.0` 安装在 `.venv` 中。`requirements.txt` 记录直接依赖版本，不区分安装位置；需要保留该分工时，应先在基础 Python 中安装 Transformers，再在虚拟环境中安装依赖清单。

模型推理实际验证环境为 `torch==2.10.0+cu128`，对应 CUDA 12.8。依赖清单中的 `torch==2.10.0` 同样接受该版本，但不单独保证 CUDA 构建。新电脑需先安装匹配其显卡驱动的 GPU 版 PyTorch，并确认 `torch.cuda.is_available()` 为 `True`。

### 3. 示例回放来源

三份示例回放放在 `data/raw/`，文件名、来源、用途、SHA-256 和版本记录在 [回放清单](data/manifest.csv)。解析脚本默认读取 A，也可按编号选择回放。

| 编号 | 本地文件名 | 用途 | 来源 |
| --- | --- | --- | --- |
| A | `2025-11-01- (Z)Lambo VS (P)MaxPax.SC2Replay` | 开发与训练 | [Spawning Tool · Lambo vs MaxPax](https://lotv.spawningtool.com/91277/) |
| B | `2026-10-25 - (P)DnS VS (T)Spirit.SC2Replay` | 调试与对照 | [Spawning Tool · DnS vs Spirit](https://lotv.spawningtool.com/91333/) |
| C | `2026-10-18 - (Z)Hulk VS (P)UpK.SC2Replay` | T04 文件与解析兼容性检查 | [Spawning Tool · Hulk vs UpK](https://lotv.spawningtool.com/91274/) |

请确认该文件存在，并与 [来源清单](data/manifest.csv) 中的文件名、SHA-256 和版本信息对应。仅重命名其他回放不能替代这一检查；如需更换回放，应同步修改脚本中的 `replay_path` 和来源清单。

### 4. 运行程序

读取示例配置：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\examples\read_config_example.py
```

解析回放并生成数据与报告：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\replay\parse_replay.py
```

运行后可查看：

| 输出 | 内容 |
| --- | --- |
| [统计样本](data/processed/A_stats_sample.csv) | 回放 A 已导出的共同采样点，每个时刻双方各一条 |
| [比赛摘要](data/processed/A_info.json) | 来源、玩家、共同采样点、重复与冲突信息 |
| [统计核对材料](data/decoded/A_tracker_stats.json) | 全部玩家统计事件及字段检查结果 |
| [数据检查报告](results/T01/data_check.md) | 检查摘要与六条样本表格 |
| [人工复核记录](results/T01/manual_review.md) | 独立保存的人工核对结果，程序不会覆盖 |

重新运行会更新程序生成的数据与报告。人工复核结果只对应其记录的回放 SHA-256；更换原始回放后应重新核对。

本地模型直接推理的准备与命令见下方 T02 实施记录。

### 5. 运行测试

先运行回放解析脚本，再执行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

测试覆盖字段缺失、负数、类型异常、解析值差异，以及导出样本与原始统计材料的对应关系。若未生成统计核对材料，导出记录测试会跳过。

## 按任务书的实施记录

以下保留各任务的操作说明与阶段记录。

### T00 环境与运行

#### 环境

- Windows
- Python 3.12.10
- 项目虚拟环境：.venv
- 当前配置读取程序只使用 Python 标准库，无需安装第三方依赖。

#### 首次创建虚拟环境

仅在项目中不存在 .venv 时执行：

```powershell
python -m venv .venv
```

#### 运行配置读取程序

```powershell
.\.venv\Scripts\python.exe .\src\examples\read_config_example.py
```

程序读取 configs/example.json，并打印 Python 路径、配置路径和配置内容。

修改配置并保存后，再次运行即可观察变化。

#### 排错记录

见 results/T00/debug_notes.md

### T01 回放解析与统计导出

代码职责：`src/replay/parse_replay.py` 负责解析与数据导出，`src/replay/stats_validation.py` 负责字段检查，`src/replay/report_generator.py` 负责将检查结果整理成 Markdown 报告。报告模块通过 `write_t01_report` 接收数据，不自行解析回放。

在项目根目录执行。当前支持范围仅为本次已验证的回放 A，不代表所有版本都兼容。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 .\src\replay\parse_replay.py
```

程序读取 `data/raw` 中代码指定的回放，并核对 `data/manifest.csv` 中的 SHA-256、游戏版本和解析器版本。更换回放时必须核实来源清单，不能仅复用同名旧文件的记录。

执行后生成：

- `data/processed/A_stats_sample.csv`：默认导出三个共同采样点、双方共六条记录。扩充后的范围见 T04。
- `data/processed/A_info.json`：比赛、玩家、共同采样点及重复冲突摘要。
- `data/decoded/A_tracker_stats.json`：全部原始统计字典及字段检查结果。
- `results/T01/data_check.md`：数据检查报告。

以上输出会在重新运行时更新。`results/T01/manual_review.md` 是独立人工记录，程序不会覆盖；对应原始文件变化后，需要重新复核。

字段含义、缺失与异常处理见 `docs/fields.md)。默认取前三个无冲突共同采样点。采样点存在不代表所有字段都可用，字段异常时 CSV 留空。

运行字段边界检查测试：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

本阶段不需要新增第三方依赖。人工复核结果保存在 `results/T01/manual_review.md`。

### T02 模型推理与服务

模型：`Qwen/Qwen3-1.7B`，模型与分词器固定版本均为 `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`。获取方式为 Hugging Face 官方模型仓库，下载时通过 `snapshot_download` 的 `revision` 参数固定上述提交。模型权重保存在仓库之外，默认位置为仓库同级的 `model_assets/Qwen3-1.7B/`。

运行前，下载该固定版本的模型权重、配置、分词器及对话模板文件；检查 [模型配置](configs/model.json) 中的 `model_path`。相对路径以仓库根目录为基准，换电脑时可调整，也可填写绝对路径。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\model\model_inference.py
```

程序只读取本地文件，使用 CUDA、FP16 和官方对话模板，关闭思考模式；非思考模式的采样参数依据下载模型中的 README。`max_new_tokens` 限制新增 token 数量，不是汉字数。默认回答和设置保存在 [直接推理记录](results/T02/direct_inference.json)，其中分别记录模型加载耗时与生成耗时。重复执行会覆盖该记录。

可修改问题、回答长度和记录位置，例如：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\model\model_inference.py --prompt "请用一句简短的中文介绍你自己。" --max-new-tokens 64 --output results/T02/direct_inference_64.json
```

#### 启动模型服务

在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\model\model_service.py
```

地址由 `configs/model.json` 的 `service` 项配置，默认仅监听 `127.0.0.1:8000`。服务启动时加载一次模型，日志显示 `Application startup complete` 后可以发送请求。服务运行期间保持该终端打开，结束时按 `Ctrl+C`。当前使用一个进程，不启用热重载。

| 接口 | 用途 |
| --- | --- |
| `GET /health` | 返回模型版本、实际设备、精度、加载耗时和进程编号 |
| `POST /generate` | 接收问题及可选长度参数，返回真实模型回答与生成信息 |

启动后可在浏览器打开 `http://127.0.0.1:8000/docs`，展开 `POST /generate`，点击 **Try it out**，输入以下 JSON，再点击 **Execute**：

```json
{
  "prompt": "请用一句简短的中文介绍你自己。",
  "max_new_tokens": 128
}
```

`prompt` 必须是非空白字符串，最多 4000 个字符；`max_new_tokens` 可省略，提供时必须是 1～512 的整数。每次请求复用已加载的模型，使用独立的配置副本；其余生成参数沿用模型配置。请求格式或参数错误返回 422，模型忙时返回 503，生成过程异常返回 500 并在服务端记录原因。多个请求不会同时执行模型生成。

本阶段的实际启动与请求记录见 [服务验收记录](results/T02/service_smoke.json)，加载日志见 [服务运行日志](results/T02/model_service.log)。验收记录包含两次真实生成、一次错误长度检查，以及请求前后的模型状态。

#### 运行独立客户端

先按上一节启动服务，等待模型加载完成；保持服务终端打开，在另一个终端运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\model\model_client.py
```

也可以在 PyCharm 或 VS Code 中直接运行 `model_client.py`，解释器选择项目 `.venv`。客户端只使用 `requests` 发送 HTTP 请求，GPU 推理由服务进程完成。

客户端读取 `configs/model.json` 中的地址、端口、默认回答长度和 `service.timeout_seconds`。默认连接与读取等待超时为 30 秒，可通过参数调整：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\model\model_client.py --prompt "请用一句话解释什么是人工智能。" --max-new-tokens 64 --timeout 30
```

程序打印回答、新增 token 数、服务端生成耗时和客户端 HTTP 请求耗时。HTTP 请求耗时包含通信及服务端处理，不能当作纯 GPU 生成耗时；超时设置也不是整个请求的总耗时上限。客户端超时不会取消服务端已开始的生成，请勿立即连续重试。

默认调用记录保存到 [客户端推理记录](results/T02/client_inference.json)，重复运行会覆盖。成功时 `success` 为 `true`、退出码为 0；连接失败、超时、HTTP 错误或返回格式异常时保存错误类别与详情，退出码为 1。可通过 `--output` 指定其他记录路径。

已使用独立客户端取得真实模型回答，并验证指定本机端口未启动服务时会明确报错，见 [连接失败记录](results/T02/client_unavailable.json)。该失败检查使用单独的未监听端口，未中断已运行的模型服务。

#### T02 运行验收

2026-11-02 已完成真实模型与独立客户端的验收，完整请求、回答、错误详情及重启前后状态见 [验收汇总](results/T02/acceptance.json)，重启加载过程见 [重启日志](results/T02/restart_service.log)。

长度比较先进行一次预热，再使用相同问题、对话模板、模型版本和采样设置，仅调整 `max_new_tokens`。问题为“请写一段约300字的中文说明，介绍人工智能的定义、常见应用和局限。”

| 新增 token 上限 | 实际新增 token | 生成耗时（秒） | 是否以结束标记停止 |
| --- | --- | --- | --- |
| 32 | 32 | 1.095 | false |
| 128 | 128 | 4.327 | false |

两次均达到长度上限，回答被截断；该比较只记录本次长度与耗时变化，不代表回答完整性、质量或稳定性能。`max_new_tokens` 是上限，不保证每次都生成到该长度。

| 检查 | 实际结果 |
| --- | --- |
| 回答长度设为 0 | 服务返回 422，客户端保存错误详情并以退出码 1 结束 |
| 实际生成请求的等待超时设为 0.02 秒 | 客户端明确报告超时；服务端继续完成已开始的生成 |
| 超时后后台仍在生成时再次请求 | 服务返回 503，客户端明确报告模型忙碌 |
| 后台生成结束后再调用 | 成功返回真实回答，原服务进程未更换 |
| 停止模型服务后调用客户端 | 明确报告连接失败 |
| 重新启动服务后调用客户端 | 新服务进程加载相同版本模型，客户端成功返回真实回答 |

本次验收结束后测试服务已停止。继续使用时，先运行 `model_service.py`，等待加载完成，再运行 `model_client.py`。

重新执行验收时，先确保模型已下载、GPU 可用，且模型服务端口未被占用。在仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\tests\verify_acceptance.py --output-dir results/T02/recheck
```

脚本自行启动和重启测试服务，结束后释放端口。验收输出为 `acceptance.json` 和 `restart_service.log`；若省略 `--output-dir`，会覆盖 `results/T02/` 下的同名记录。该脚本不属于 `unittest discover` 的常规测试入口。




### T03 回放问答提示对比

#### 开发题与参考答案

[开发题集](eval/dev_A.jsonl) 使用 UTF-8 编码，每行是一道题。共 10 题，覆盖单项读取（含气量为零）、双方比较（含相等）、正负差值、跨时间变化，以及缺少对应时点记录或缺少解释依据的情况。

后续调用模型时，三版提示共用同一题的 `question` 和 `evidence`。证据包含选定的统计字段、`game_loop`、`tracker_index`，以及题目所需的预计算差值。`reference` 保存参考答案、判定要点和对应的 Tracker 序号，供生成后核对。

证据取自 [T01 统计样本](data/processed/A_stats_sample.csv)，可按 `tracker_index` 在 [人工复核表](results/T01/manual_review.md) 和 [Tracker 统计](data/decoded/A_tracker_stats.json) 中定位。题集使用 `game_loop=160` 和 `320` 的记录，`game_loop=1` 的记录预留给后续复核。

#### 三版候选提示

| 提示 | 内容 |
| --- | --- |
| [直接版](prompts/direct.txt) | 提供当前题的问题和证据 |
| [规则版](prompts/rules.txt) | 增加数值、差值、缺失信息与来源要求，使用“答案”和“来源”两行作答 |
| [示例版](prompts/examples.txt) | 沿用规则版，增加两个来自 T01 人工复核记录的问答示例 |

三版使用相同的 `{question}` 和 `{evidence}` 占位符。调用时分别填入题目原文和序列化后的证据 JSON，`reference` 供生成后评分。

#### 运行三版提示对比

在仓库根目录打开两个 PowerShell 终端。第一个终端启动模型服务并保持运行，已有服务时可直接使用。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\model\model_service.py
```

等服务显示 `Application startup complete` 后，在第二个终端运行批量脚本。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.evaluation.run_prompt_comparison
```

脚本逐题发送直接版、规则版和示例版，统一使用模型配置中的输出上限，默认 128 个新增 token。每次运行会在 `results/T03/` 生成新的 `answers_<UTC时间>.jsonl`，保存每次的提示、原始响应、耗时和达到输出上限的标记。全部成功时终端显示已保存 30 条模型回答。若请求失败，脚本保存错误和已完成的记录后退出。处理报错后可重新运行，之前的文件会保留。

#### 对比结果与模板选型

10 道题共生成 30 条实际回答。示例版有 7 道题满足全部内容判定要点，10 道题均完整标出来源并遵循两行格式。示例版已保存为后续使用的 [回答模板](prompts/answer.txt)。[实际回答](results/T03/answers_20261111T135701504835Z.jsonl) · [逐题比较](results/T03/comparison.csv) · [选型依据与失败案例](results/T03/prompt_selection.md)

#### 用预留记录复核回答模板

保持 T02 服务运行，在仓库根目录执行以下命令，用已选模板回答 [复核题集](eval/holdout_A.jsonl) 中的 3 道题。证据来自 `game_loop=1` 的预留记录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.evaluation.run_prompt_comparison --holdout
```

结果保存为 `results/T03/holdout_answers_<UTC时间>.jsonl`，用于核对零差值、资料不足的理由、来源和回答格式。

2026-11-11 的三条复核回答均符合两行格式并列全来源序号，内容通过 0/3。模型遗漏双方矿量或缺少记录的理由，并在因果题上把证据不足误判为可以确定。[复核回答](results/T03/holdout_answers_20261111T141911423096Z.jsonl) · [逐题复核](results/T03/prompt_selection.md#预留记录复核)

### T04 回放查询工具

`get_replay_info` 返回玩家信息和实际可查的共同采样点。`get_stats` 返回指定时刻的双方统计、玩家 1 减玩家 2 的差值以及来源。扩充后回放 A 可查 89 个时点，前三个为 `1`、`160` 和 `320`。[工具参数与返回值](docs/replay_tools.md)

在仓库根目录运行查询工具测试。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p "test_tools.py" -v
```

模型工具请求由提示约定为 `tool` 和 `arguments` 两个字段。程序检查工具名和参数，校验失败时最多请求一次修正。可直接运行 [工具请求测试](tests/test_tool_request.py) 验证这一过程，测试使用模拟输出。[请求格式与校验说明](docs/replay_tools.md#模型工具请求)

模型服务启动后，可在 IDE 中直接运行 [tool_qa.py](src/replay/tool_qa.py)。终端出现「请输入你的回放问题」后，输入问题并按回车。也可在仓库根目录运行下面的命令传入问题。运行记录保存在 `results/T04/`。[真实模型联调说明](docs/replay_tools.md#真实模型联调)

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.replay.tool_qa --question "回放 A 的第二个采样点，双方当前矿量分别是多少？请给出 Lambo 减 MaxPax 的差值。"
```

2026-11-12 联调中，模型首次请求 `get_replay_info` 就通过校验，程序定位第二个采样点 `160` 并执行 `get_stats`。工具返回 Lambo 35、MaxPax 40 和差值 `-5`。最终回答正确表达了差值，引用了 Tracker 序号 238、239，但未报告两人的具体矿量。[本次联调记录](results/T04/tool_qa_20261112T061205628917Z.json)

#### 扩充回放统计导出

解析脚本通过 `--replay-id` 从来源清单定位回放。使用 `--sample-count N` 导出前 N 个共同采样点，或使用 `--all-frames` 导出全部无冲突共同采样点。在仓库根目录执行以下命令扩充 A 的统计。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\src\replay\parse_replay.py --replay-id A --all-frames
```

命令会更新 A 的统计 CSV、元数据和事件 JSON，并生成 `results/T04/A_data_check.md`。原有 T01 报告和人工复核记录继续保留，人工复核只覆盖最初的三个时点。扩充后运行无参数的旧命令会将统计范围恢复到前三个时点。

2026-11-12 已导出回放 A 的全部 89 个无冲突共同采样点，共 178 条记录。查询工具返回相同的可查列表，原有六条记录和来源校验值均一致。[A 扩充检查报告](results/T04/A_data_check.md)

回放 B、C 也已按相同方式完成导出，将命令中的回放编号改为 `B` 或 `C` 即可复现。B 导出 79 个共同采样点、158 条记录，用于调试与对照。C 导出 20 个共同采样点、40 条记录，在 T04 用于文件与解析兼容性检查。[B 检查报告](results/T04/B_data_check.md) · [C 检查报告](results/T04/C_data_check.md)

### T05 回放说明检索

[说明资料库](knowledge/notes.jsonl) 已整理 20 条短文，覆盖统计字段、采样时刻、重复与冲突、缺失值、差值方向和工具调用规则。每行是一条 UTF-8 JSON 记录，包含 `id`（编号）、`title`（标题）、`text`（正文）和 `source`（原文路径 `path`、小节标题 `section`）。

资料来自 [统计字段说明](docs/fields.md) 和 [回放查询工具说明](docs/replay_tools.md)。具体对局数值由 T04 查询工具提供。

#### 建立索引并检索

在仓库根目录运行以下命令。项目环境已有 NumPy，需安装 Sentence Transformers。模型在 CPU 上运行，权重保存到仓库外的 `model_assets`，下载命令使用配置中的固定提交版本。[BAAI 模型说明](https://huggingface.co/BAAI/bge-small-zh-v1.5)

```powershell
.\.venv\Scripts\python.exe -m pip install "sentence-transformers==6.3.0"
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -X utf8 -c "import json; from pathlib import Path; from huggingface_hub import snapshot_download; c=json.loads(Path('configs/retrieval.json').read_text(encoding='utf-8')); print(snapshot_download(repo_id=c['model_id'], revision=c['revision'], local_dir=c['model_path'], allow_patterns=['*.json','1_Pooling/config.json','model.safetensors','vocab.txt']))"
.\.venv\Scripts\python.exe -X utf8 -m src.build_index
.\.venv\Scripts\python.exe -X utf8 -m src.retrieval --query "活跃工人数是什么意思？" --query "统计差值按谁减谁？" --query "《星际争霸 II》的配乐由谁创作？"
```

构建脚本生成 `knowledge/notes_index.npz`，保存向量、资料编号、原文 SHA-256 和模型版本。资料或模型版本变动后重新构建即可。检索命令显示每个问题排名靠前的说明，并将编号、正文、来源和相似度保存到 `results/T05/retrieval_<UTC时间>.json`。相似度用于排序，是否足以回答仍需核对正文。此阶段无需启动 T02 服务。

2026-11-12 本机索引包含 20 条 512 维向量。活跃工人数和差值方向两题的首位片段均能支持答案。配乐作者一题返回了候选片段，但其中没有作者信息。[本次检索记录](results/T05/retrieval_20261112T094507025208Z.json)

已在本机从说明原文独立重建索引，终端输出 `Index rebuild verified: (20, 512)`。[T05 核对记录](results/T05/rag_qa_review.md)

#### 先检索再回答

启动 T02 服务后，在仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.rag_qa --query "统计差值按谁减谁？"
```

终端先显示候选片段，再显示回答。原始响应和补全出处后的展示文本保存在 `results/T05/rag_qa_<UTC时间>.json`。资料不足时检查是否表达不确定、是否编造具体信息。[T05 核对记录](results/T05/rag_qa_review.md)

### T06 固定混合问答

`src/chain.py` 以五个共享 Runnable 依次完成明确参数提取、真实查询、说明检索、提示组装和回答。当前支持一个回放、一个明确时刻或采样点序号，以及矿量、气量、活跃工人数中的一个指标。

启动 T02 服务后，在仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.chain --question "回放 A 的第二个采样点，Lambo 和 MaxPax 的当前矿量各是多少？当前矿量是什么意思？"
```

记录位于 `results/T06/chain_<UTC时间>.json`，包含各步输入输出、查询证据、完整候选说明、实际提示和原始回答。字段定义按指标筛选，引用校验检查两类编号，解释是否有依据仍需核对正文。

A、B 的矿量混合题和 A 的气量题已通过本机复测。[A 矿量](results/T06/chain_20261117T183157117344Z.json) · [B 矿量](results/T06/chain_20261117T183214389228Z.json) · [A 气量](results/T06/chain_20261117T183232882568Z.json)

### T07 会话状态与输入预算

`SessionStore` 在进程内按 `session_id` 保存条件和最近消息。限定追问通过 `query_followup` 重新查询数据。切换回放时清空旧玩家、时刻、指标及历史，新会话使用独立编号。会话交互入口尚待 T08 接入。

输入预算同时检查 4,000 字符限制和聊天模板后的输入 token 加输出预留。先删除最早历史，必要问题与证据仍超限时返回 `prompt_too_long`，停止生成。命令行的 `--history` 参数可在单次运行中复现历史输入：

```powershell
$question = "回放 A 的第二个采样点，Lambo 和 MaxPax 的当前矿量各是多少？当前矿量是什么意思？"
$longText = '长' * 4100
.\.venv\Scripts\python.exe -X utf8 -m src.chain --question $question --history $longText --history "上一轮在讨论回放 A。"
.\.venv\Scripts\python.exe -X utf8 -m src.chain --question ($question + $longText)
```

第二条问答命令预期拒绝生成并返回退出码 1。两项预算场景已通过真实运行。会话验收可单独执行，直接查询回放数据并核对已有长输入记录，无需启动 T02 服务：

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m tests.verify_context_acceptance
```

验收结果写入 `results/T07/acceptance_<UTC时间>.json`。[已通过的本机验收](results/T07/acceptance_20261118T180647417276Z.json)

### T08 状态图节点

`src/graph.py` 已用 LangGraph 连接共享 Runnable，支持完整混合题以及缺条件时返回澄清。调用接口为 `invoke_session(graph, store, session_id, question)`。三类路线已实现，本批真实选路通过 3/3，跨轮恢复已实现，缺回放、缺时刻和取消后新提问均已通过真实联调，每轮最多 6 次模型调用的限制已实现，路由与回答统一计数；参数修复与工具重试已共享一次额度，整轮截止时间控制已实现，72 项本机回归测试通过，60 秒默认预算与 10 秒覆盖预算的真实解释题联调均通过；超时停止边界使用模拟时钟测试验证。[节点与字段说明](docs/flow.md)

验证环境使用基础 Python 的 `langchain-core==1.8.1` 和 `langgraph==1.2.23`，项目虚拟环境继承。可用完整自动测试验证节点结构，无需启动 T02 服务：

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -v
```

T08-01 节点和 T08-02 三路线模拟测试已通过，共 41 项测试。三路线经提示修正后，本批真实联调全部选路正确。纯数值题未执行检索，解释题未查询回放，混合题执行两者。

启动 T02 原始模型服务后，在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.graph_cli --question "回放 A 的第二个采样点，双方当前矿量各是多少？"
.\.venv\Scripts\python.exe -X utf8 -m src.graph_cli --question "当前矿量是什么意思？"
.\.venv\Scripts\python.exe -X utf8 -m src.graph_cli --question "回放 A 的第二个采样点，双方当前矿量各是多少？当前矿量是什么意思？"
```

运行记录保存在 `results/T08/graph_<UTC时间>.json`，包含原始路线输出、校验结果、实际路径、工具数据、说明片段和最终模型响应。数值、解释、混合题预期分别走 numeric、explanation、mixed。缺条件恢复支持重复传入 --question，在同一命令内先澄清再补充；输入“取消旧问题”清空待处理问题。多轮运行记录保存在 turns。每轮图执行结果的 `execution` 记录调用上限 `model_call_limit`、已发起次数 `model_calls_used` 和额度停止原因 `stop_reason`。默认上限为 6，路由与回答共享；调用失败仍占用次数，额度用完后若继续申请调用，返回 `model_call_limit` 错误。补充条件后重新执行图时使用新额度。参数修复与工具重试合计最多一次，`execution` 中增加 `retry_limit`、`retries_used` 和 `retry_events`。`route_attempts` 与 `query_attempts` 分别保留原始路由尝试和查询尝试；合法缺条件直接澄清，不可查时刻及数据错误不重试。整轮截止时间控制已实现，72 项本机回归测试通过，60 秒默认预算与 10 秒覆盖预算的真实解释题联调均通过；超时停止边界使用模拟时钟测试验证。

> ## 数据来源与官方资料

>
> **[1]** **回放下载入口** Spawning Tool 回放列表；示例页面含 Download Replay。
>
> https://lotv.spawningtool.com/replays/
>
> https://lotv.spawningtool.com/82317/
>
> **[2] sc2reader** 回放解析与 tracker 事件读取。
>
> https://github.com/ggtracker/sc2reader
>
> **[3]** **统计字段代码** PlayerStatsEvent 字段、时间字段和原始统计值。
>
> https://github.com/ggtracker/sc2reader/blob/upstream/sc2reader/events/tracker.py
>
> **[4] Qwen3-1.7B** 候选模型、加载方式与思考模式设置。
>
> https://huggingface.co/Qwen/Qwen3-1.7B
>
> **[5] LangChain** 连接模型、提示和工具的官方说明。
>
> https://docs.langchain.com/oss/python/langchain/overview
>
> **[6] LangGraph** 节点、状态与流程控制的官方说明。
>
> https://docs.langchain.com/oss/python/langgraph/overview
>
> **[7]** **中文文本向量模型** bge-small-zh-v1.5 及使用方式。
>
> https://huggingface.co/BAAI/bge-small-zh-v1.5
>
> **[8] PEFT** LoRA 等附加参数的训练、保存与加载。
>
> https://huggingface.co/docs/peft/quicktour
>
> **[9] TRL** SFTTrainer 的样本组织与训练方式。
>
> https://huggingface.co/docs/trl/sft_trainer
>
> **[10]** **输出蒸馏** Kim 与 Rush，Sequence-Level Knowledge Distillation，2016。
>
> https://arxiv.org/abs/1606.07947
>
> **[11] Gradio** 官方项目：用 Python 函数构建应用界面。
>
> https://github.com/gradio-app/gradio
>
> **[12] s2protocol** Blizzard 底层回放协议参考，按需查阅。
>
> https://github.com/Blizzard/s2protocol
>
> **[13] VS Code Python** **入门** 环境选择、运行与调试示例。
>
> https://code.visualstudio.com/docs/python/python-tutorial


### T08 阶段验收

在仓库根目录运行，无需启动模型服务：

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m tests.verify_graph_acceptance
```

脚本会自行执行全部回归测试，并核对固定的 8 份三路线、补条件恢复、取消和时间预算真实记录。结果保存在 `results/T08/acceptance_<UTC时间>.json`，全部通过显示 `T08 ok`，失败返回非零退出码；缺失记录和跳过测试不能算通过。也支持在 IDE 中直接运行 `tests/verify_graph_acceptance.py`。

报告分别保存当前自动测试和已有真实日志证据，包含路径、输入哈希及失败详情；不发送新的模型请求，不将历史日志视为当前代码的新一次真实推理。真实正常预算记录与模拟超时、重试边界分别核对。2026-12-07 本机正式验收通过，72 项测试无失败或跳过，8 份真实记录核对全部通过。[正式验收报告](results/T08/acceptance_20261206T171417082162Z.json)。

### T08 整轮时间预算

`configs/execution.json` 的 `request_timeout_seconds` 默认 60 秒。此值是项目的初始配置，可按实测调整；图每次 `invoke` 重新计时，不含分词器和检索器的启动加载。配置只影响 T08 图入口，不改变 T02 独立客户端的等待设置。

```powershell
# 使用默认时间预算。
.\.venv\Scripts\python.exe -X utf8 -m src.graph_cli --question "当前矿量是什么意思？"
# 仅本次运行覆盖为 10 秒。
.\.venv\Scripts\python.exe -X utf8 -m src.graph_cli --timeout-seconds 10 --question "当前矿量是什么意思？"
```

步骤前后及重试前检查截止时间，调用模型前检查是否到期。HTTP 等待设置采用原有单次等待值与本轮剩余时间的较小值，实际值保存到 `model_calls` 的 `timeout_seconds`。到期返回 `request_deadline`，保留已完成证据和尝试记录。`execution.time_budget` 保存 `timeout_seconds`、`elapsed_seconds`、`remaining_seconds` 和 `stop_stage`；计时使用单调时钟。

这是同步步骤间的截止时间控制，不能强制中断正在执行的查询或取消服务端 GPU 生成。HTTP 连接及读取超时也不等同严格的整轮墙钟上限，所以实际耗时可能超过配置值。超过期限才返回的回答保留供排查，终端和会话历史以超时原因展示，不作为成功回答。测试不需要模型服务：

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest tests.test_deadline -v
```
