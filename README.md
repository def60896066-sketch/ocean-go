# Ocean go · 出海用户调研智能体

知乎黑客松 S3 湾区共创季 · AI × 出海赛道

Ocean go 面向正在规划海外站点上新的中小跨境团队。给出商品、目标市场和一个问题，工作台把当地买家反馈、知乎上的卖家经验和市场规则汇成带出处的报告，回答先测哪个卖点、还要核实什么、怎么验证。也支持外贸询盘和港澳推广两个场景。

## 快速开始

在项目根目录运行以下命令。需要 Python 3.12，Windows 可将 `python3.12` 替换为 `py -3.12`。

```bash
python3.12 -m venv .venv
```

| 平台 | 激活虚拟环境 |
| --- | --- |
| Windows PowerShell | `.\.venv\Scripts\Activate.ps1` |
| macOS / Linux | `source .venv/bin/activate` |

```bash
python -m pip install -r requirements.lock.txt
python -m app.pipeline serve --port 8180
```

打开 [本地工作台](http://127.0.0.1:8180/) 或 [API 文档](http://127.0.0.1:8180/docs)。Windows 上也可以双击 `启动工作台.bat`。

工作台按运营做一次上新的顺序分成四步：选品、调研买家、写稿、测试发布。顶上的流程条说明现在在哪一步，每一步的页头写着这一步要定什么、做完能拿到什么；同一步里的几种做法收成页签，一次只显示一个，每页只有一个主按钮。结果先给一句结论和一个主行动，明细和依据默认折叠，原理、参数和执行过程在页面底部的「高级」里。

左侧的「上新任务」贯穿后三步：粘贴在售的第一条商品要点，依次经过调研买家、选卖点、审核测试要点、登记测试、回填数据和记录决定。每一步只需处理一个决定，走过的步骤可以回看。

想调整工作台有哪几步、每一步有哪些能力，或者上线、下线、灰度一个能力，只需要改 [app/rules/capabilities.yaml](app/rules/capabilities.yaml)，再执行 `python -m app.capabilities --export`。怎么加一个能力、新旧功能对照和验证记录见[工作台产品化重构说明](docs/工作台产品化重构说明_20261206.md)。

本机若默认指向 LibreOffice 的 Python，请直接使用 `.\.venv\Scripts\python.exe`。

首次启动会加载工作台和接口。依赖本地评论库的功能需要先构建数据，实时检索需要知乎开放平台凭证。将 [.env.example](.env.example) 复制为 `.env` 后按需配置：

- `ZHIHU_ACCESS_SECRET` 开启知乎站内搜索、全网搜索和直答。
- `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 开启模型规划和生成，留空时使用规则规划和模板。

## 知乎登录

在 FastAPI 服务的 `.env` 或部署环境中配置赛事发放的 `ZHIHU_OAUTH_APP_ID`、`ZHIHU_OAUTH_APP_KEY` 和 `ZHIHU_OAUTH_REDIRECT_URI`。回调使用访客打开工作台的域名，例如 `https://你的演示域名/auth/zhihu/callback`。配置值须与赛事后台登记值完全一致。公网演示的 Worker 使用 `WORKBENCH_LIVE_URL` 把登录请求转发给独立的 HTTPS FastAPI 服务。

配置齐全后，工作台顶栏显示「知乎登录」，授权结束后回到原工作台页面和演示案例。本机访问时可以点击登录入口查看配置提示。登录读取用户 ID 和昵称，游客也可以直接使用工作台。会话由一个 FastAPI 进程管理，服务重启、会话到期或用户退出后需要重新登录。部署时保持单进程，扩展到多个实例时需要共享会话存储。反向代理和 Worker 日志应省略 `/auth/zhihu/callback` 的查询参数。

实际联调时，在工作台点击「知乎登录」并在知乎亲自授权，再检查昵称、刷新后的会话和退出。回调须带回本次请求的 `state`。如果知乎回调未返回该参数，工作台会提示回调校验失败。确认赛事应用支持 `state` 后再开放登录。参见[知乎官方 OAuth 文档](https://developer.zhihu.com/docs?key=zhihu_oauth_integrated)。

## 构建数据与运行测试

下载前查看 [数据来源与使用条款](data/DATA_MANIFEST.md)。以下命令只下载主线评论库，可在 [下载计划](scripts/download_plan.json) 中查看可选数据集。

```bash
python -I scripts/download_queue.py --plan scripts/download_plan.json --raw-dir data/raw --meta-dir data/meta --only srvmishra832__multilingual-amazon-reviews-6-languages
python -m app.pipeline build
python -m pytest
```

测试会清空外部服务凭证。新检出后可直接执行 `python -m pytest`，依赖本地评论库或文化规范数据的用例会跳过。完成构建后可重跑数据相关用例。服务启动后可使用 `python -m scripts.smoke_api` 检查运行中的接口。

## 代码结构

| 路径 | 职责 |
| --- | --- |
| [app/main.py](app/main.py) | FastAPI 路由、静态文件和智能体流式接口 |
| [app/agent/](app/agent/) | 规划、工具调用、过程复核、追问、证据引用校验与运行审计 |
| [app/rules/](app/rules/) | 三个场景的 YAML 定义、词典、宣称规则、合规清单和能力清单 `capabilities.yaml` |
| [app/capabilities.py](app/capabilities.py) | 读能力清单、校验、按会话决定每个能力是否开放 |
| [app/static/](app/static/) | 本地工作台：页面壳 `index.html`、内核 `ocean.js`，以及 `cap/` 下一个能力一个文件 |
| [app/pipeline.py](app/pipeline.py)、[scripts/](scripts/) | 数据构建、下载校验、评测、演示录制、冒烟和无头浏览器检查工具 |
| [showcase/](showcase/) | 展示页、回放前端和 Worker 打包源码 |
| [tests/](tests/) | 规则、客户端、内容、智能体、能力清单及 API 测试 |
| [docs/](docs/)、[data/](data/) | 架构与业务流程、数据来源和校验值 |

智能体把检索和分析结果写入证据账本，再撰写带引用的报告。前端可以从报告下钻到证据原文和运行轨迹。新增场景时，可从 `app/rules/scenarios/` 的现有 YAML 和 [场景接入说明](docs/场景化改造说明_20261130.md) 开始。新增一个工作台能力时，在 `capabilities.yaml` 加一条并在 `app/static/cap/` 放一个同名文件，页面结构不用改，步骤见[工作台产品化重构说明](docs/工作台产品化重构说明_20261206.md)。业务链路见 [MVP 业务闭环](docs/MVP_业务闭环说明_20261130.md)，规划与追问见 [开放市场与追问](docs/泛化与追问说明_20261204.md)。

公开展示版将工作台与录制快照打包为 Worker。持有已审查的演示快照时，运行 `node showcase/workbench/build-worker.cjs` 可打包，运行 `python scripts/check_showcase.py` 可检查，运行 `node scripts/serve_demo.mjs` 可在本地打开打包后的演示站检查。录制脚本位于 `showcase/workbench/prepare*.py`。快照 JSON（含单独录制的 Kindle 案例）、生成的 Worker、`.env`、原始数据与 `build/` 均在本地管理。

检查页面改动时不要占用 8180：`python scripts/serve_sandbox.py --port 8191` 用空密钥另起一份服务（历史和任务写到 `build/` 下的临时目录，不花额度），`node scripts/ocean_shots.mjs scripts/checks/demo.json` 等脚本会用无头 Chrome 逐页打开并收集报错。

## 项目材料

- [产品说明计划书（PDF）](<docs/产品说明计划书_Ocean go_20261205_v2.pdf>) · [可编辑源稿](<docs/产品说明计划书_Ocean go_20261205_v2.md>)
- [工作台产品化重构说明](docs/工作台产品化重构说明_20261206.md) · [端到端改造方案](docs/方案.md) · [上新任务实现说明](docs/上新任务改造说明_20261205.md)
- [选品调研实现说明](docs/选品调研链路说明_20261205.md) · [工作台视觉更新](docs/视觉层重设计说明_20261206.md)
