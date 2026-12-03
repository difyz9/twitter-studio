# Twitter Studio

一个本地运行的 X 内容运营工作台，帮助个人创作者完成素材采集、选题、草稿生成、审核、发布和数据复盘。项目通过 OpenCLI 与 X 交互，使用 DeepSeek 生成文案，并可通过 KIE 生成配图。

> **使用前请注意：**[X 自动化规则](https://help.x.com/en/rules-and-policies/x-automation)禁止通过脚本操作 X 网站的非 API 自动化。本项目的 OpenCLI 浏览器操作存在账号受限风险；串行访问、缓存和限流等待不能保证合规或避免封禁。

## 功能

- **采集与监听**：关键词搜索、账号时间线、定时关键词监听，素材去重入库；支持采集图片本地缓存。
- **质量分析与创作**：对素材进行质量分析，生成中文草稿与配图；草稿可编辑和审核。定时出稿目前不强制先经过质量分析。
- **发布与分发**：草稿支持审核、dry-run 和发布记录；采集素材可分发至 X、QQ 频道或小红书。不同目标需要单独配置。
- **互动**：预览信息流、筛选候选、加入待发队列并查看互动记录。队列中点击「通过」会生成或使用回复并发送，LIVE 模式下是真实操作。
- **增长复盘**：查看选题、帖子表现与账号快照；帖子级粉丝变化为估算，不是确定归因。
- **本地工作台**：FastAPI 提供 API 并托管 Next.js 静态页面，默认使用 SQLite。

内置搜索词侧重二次元与 AI 插画，可在 [`configs/search-keywords.txt`](configs/search-keywords.txt) 中调整。

## 环境要求

- macOS 或 Linux（X 请求锁使用 `fcntl`；`make stop` 需要 `lsof`）。
- Python 3.12、Node.js 20.18.1 或更新版本、npm 和 Make。
- 使用 X 采集、互动或发布时，需要安装 [OpenCLI](https://github.com/jackwener/opencli)，并准备已登录 X 的浏览器及 OpenCLI 扩展。
- DeepSeek API Key 用于生成文案；KIE API Key 用于生成配图。没有这些密钥仍可启动服务，但相应功能不可用。

## 快速开始

在项目目录中执行：

```bash
# 创建后端环境并安装依赖
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 创建本地配置，并按需编辑
cp .env.example .env

# 安装前端依赖并构建静态页面
cd frontend
npm ci
npm run build
cd ..

# 启动服务
make dev
```

访问 [http://127.0.0.1:8799](http://127.0.0.1:8799)，API 文档位于 [http://127.0.0.1:8799/docs](http://127.0.0.1:8799/docs)。

在另一个终端停止服务：

```bash
make stop
```

自定义端口时，启动和停止需使用相同参数，例如 `make dev PORT=8800` 和 `make stop PORT=8800`。`make stop` 只停止本项目对应端口的后端，不停止独立的前端开发服务。

## 配置

完整配置模板见 [`.env.example`](.env.example)。常用配置如下：

| 配置项 | 用途 |
|---|---|
| `STUDIO_DRY_RUN` | 默认 `1`，用于演练写操作；设为 `0` 前请确认目标账号和发布风险 |
| `STUDIO_SCHEDULER` | 默认 `0`；开启后会注册采集、出稿、发布等定时任务 |
| `STUDIO_OPENCLI_BIN` | OpenCLI 可执行文件，默认 `opencli` |
| `STUDIO_OPENCLI_PROFILE` | OpenCLI 浏览器 profile；同时连接多个 profile 时需要指定 |
| `TWITTER_PUBLISH_USERNAME` | X 发布账号；与 `STUDIO_DRY_RUN=0` 共同控制草稿及分发的真实发布 |
| `DEEPSEEK_API_KEY` | 文案生成和相关分析 |
| `KIE_API_KEY` | AI 配图 |
| `STUDIO_CACHE_MEDIA` | 控制采集图片是否缓存到本地 |
| `STUDIO_PUBLISH_WORKER` | 分发队列 worker，默认开启，与 `STUDIO_SCHEDULER` 独立 |

OpenCLI 可通过以下命令检查安装和浏览器连接：

```bash
opencli doctor
opencli profile list
```

将需使用的 profile 填入 `.env` 中的 `STUDIO_OPENCLI_PROFILE`。`.env` 可能包含密钥，不要提交到 GitHub 或公开分享。配置修改后重启后端。

### 真实操作与调度

- 草稿发布和素材分发的真实发布需要 `STUDIO_DRY_RUN=0` 且配置 `TWITTER_PUBLISH_USERNAME`；还需通过各自的审核、状态和限制检查。
- **互动回复与草稿发布的门控不同**：互动在非 dry-run 下可能真实发送，不应仅凭发布账号配置判断回复是否安全。互动队列的「通过」不是只保存草稿；建议先在 X 原帖人工回复。
- 分发支持手动审核流程，也提供「直发」入口。直发会加入后台队列，由 worker 生成内容并尝试发布；关闭调度器并不会关闭该 worker。
- 开启 `STUDIO_SCHEDULER=1` 后，定时发布任务可能消费已审核草稿。请先确认模式、待发内容及运行中的其他任务；不要同时运行重复的外部定时任务。
- 发布或回复超时并不代表 X 一定没有收到请求。结果不明时先人工核对，不要盲目重试。

项目中的数量和时间间隔只是本地配置，不是 X 官方安全阈值。自动回复还须满足 X 对接收者意图等要求；AI 自动回复机器人需要 X 事先书面明确批准。

### 可选分发目标

- **QQ 频道**：安装并登录 `tencent-channel-cli`，配置 `STUDIO_QQ_GUILD_ID` 和 `STUDIO_QQ_CHANNEL_ID`。
- **小红书**：启动并登录 `xiaohongshu-mcp`，配置 `STUDIO_XHS_MCP_URL`；服务端启用令牌时还需设置 `STUDIO_XHS_MCP_TOKEN`。

分发他人图片或文字前，请自行确认授权与平台规则；素材可下载不代表可再发布。

## 使用流程

1. 在「采集」或「监听」中发现素材，并检查来源。
2. 选择有价值的素材，执行质量分析或生成草稿；核实内容、图片和使用授权。
3. 编辑并审核草稿，在确认模式和目标后发布，或先使用 dry-run 演练。
4. 在「互动」中查看候选，在「增长」中查看表现和复盘数据。

## 开发与测试

```bash
make test            # 后端离线测试
make web-typecheck   # 前端类型检查
make check           # Python 编译检查、后端测试和前端类型检查
make web-dev         # Next.js 开发服务器；后端需另行启动
```

开发服务器默认使用 3000 端口并请求 `127.0.0.1:8799`。如果更改端口，需按 [`.env.example`](.env.example) 配置前端 API 地址和后端允许的来源。生产静态构建由 FastAPI 同源托管，不需要常驻 Node.js 服务；重新构建后需重启后端。

项目 CLI 可单独执行任务：

```bash
.venv/bin/python -m app.cli run --help
.venv/bin/python -m app.cli run watch --once
.venv/bin/python -m app.cli run publish --once   # 默认 dry-run
```

采集类命令仍会访问 X；`publish --live` 可能真实发布，`engage --live` 不受支持。不要将真实写操作用于测试。

## 数据与安全

默认数据库位于 `data/studio.db`，图片位于 `media/`；配置、数据、媒体和构建产物已在 [`.gitignore`](.gitignore) 中排除。备份时请同时考虑数据库和所需媒体文件。

服务默认仅绑定 `127.0.0.1`，不应在未增加认证和访问控制的情况下暴露到公网。同一数据目录内，OpenCLI 调用与 X oEmbed 核对使用共享文件锁；它不覆盖手动浏览、项目外 OpenCLI 调用、其他数据目录或图片下载。

## 项目结构

```text
app/
  api/          HTTP 路由
  core/         配置、数据库和数据模型
  pipeline/     文案、安全与评分规则
  providers/    OpenCLI、模型、配图和分发集成
  services/     业务流程与任务编排
frontend/       Next.js 界面
configs/        搜索词、账号和互动配置
tests/          后端测试
docs/           项目说明与设计文档
```

更多定位和方向见[项目目标与方向](docs/项目目标与方向.md)。

## 联系与交流

| 微信 | QQ 群：773066052 |
| :---: | :---: |
| <img src="img/wechat.jpg" alt="微信联系二维码" width="240"> | <img src="img/qq.jpg" alt="QQ 群二维码" width="240"> |
