# Video Flow — 通用视频创作 Codex Agent Flow

## 新版创作流程

通过 `init-brief --mode codex` 新建项目，默认启用独立剧本评审、风格确认、同场四宫格与单格返修。可用 `--style-text`、`--style-reference` 指定风格，未提供时将生成五张同场样片供选择。可选 `--explore-ideas` 开启三方向创意探索。已有项目按原协议续跑。

[操作说明、任务依赖与返修命令](docs/creative-flow.md) · [Codex 调度说明](.agents/skills/run-video-flow/SKILL.md)


面向 **Codex** 设计的通用视频创作 Agent Flow：采用 **状态机强驱动（`python -m video_flow drive`）** 防止大模型越轨自由发挥；由 Python CLI 管状态机、上下文切片、刚性填空模板、可视化审片看板与多目标资产包编译；由 Codex 主 Agent 协调全新上下文子 Agent 与原生生图能力，产出结构完整、可独立校验的**视频创作资产包**。

## 核心特性

- **防漂移状态强驱动（`drive` + 硬门禁 `AGENTS.md`）**：主 Agent 无需记忆 18 阶段流程，每一步只执行 `python -m video_flow drive`，由程序自动派单、自动 `auto-plan`、自动生成 `preview` 审片看板，并在最新上下文实时注入 `directive`、`forbidden_now` 红线与 `stop_for_user` 刹车门禁；同时内置仓库根目录防偷跑越轨探测（`PROTOCOL_VIOLATION`）与 `.video_flow_active_run` 续跑指针。
- **零阻力建单 + 子 Agent 刚性填空模板**：`init-brief` 一行参数建单；每个任务自动生成 `tasks/<TASK_ID>.template.json`（预填 `task_id`、`frame_rule_scope`、`asset_bindings`、`timeline`、`target_sha256`、`coverage` 与媒体评审 `observations` 骨架），配合 `verify-candidate` 与 `complete` 一步收口，消灭手抄哈希与字段幻觉。
- **Codex 原生生图 + 本地导入混合模式（`--mode codex`）**：内置 [production.codex.yaml](config/production.codex.yaml) 与 [codex-image.yaml](config/providers/codex-image.yaml)（`hybrid` 混合模式 + `image_fit: cover` 自动无损画幅适配）；支持 `import-media` 导入现成定妆照/产品图与 `prepare-media` 自动处理 Codex 生图混用；`board_media` 自动透传 `reference_images` 绝对路径保障人物与道具一致性。
- **通用视频路线 + 连载复用**：[routes.yaml](config/routes.yaml) 在保留写实广告（`script-ad`）与写实短片（`script-shortfilm`）高阶专业包的同时，新增 `script-general` 通用编剧路由，支持动漫、3D、插画、国风、赛博、粘土、纪实等多种视觉风格及连载单集、知识科普、产品展示；连载续集可用 `inherit-assets` 一键复用上集已审资产图。
- **可视化审片看板 + 多目标资产包**：按切片查看起态、缺图和评审证据；`seedance25`、`universal`、`kling` 三种导出均能使用 `verify-package` 本地复验。外部平台绑定和生成须另验。
- **新版制作约束**：单个源镜最多 30 秒，整片时长另计；新 Codex 项目按切点分发首帧规则，并校验锁定对白和关键声音。旧运行继续使用原快照。见[本次发布说明](docs/2026-12-21-release-notes.md)。

- **按生成段查看四宫格**。新 Codex 制作启用 [quad_v1](docs/contracts-v02.md#四宫格与生成段)。每次最多 30 秒，每段一条提示词。审片看板展示 2×2 总览，单镜首帧仍按原比例单独绑定。跨场合并须在分镜明确分组与接点，旧项目维持锁定规则。

## 快速开始（Codex 强驱动循环）

```powershell
python -m pip install -r requirements.txt
$env:PYTHONUTF8='1'

# 环境与 Skill 自检
python -m video_flow doctor

# 1. 开始新项目（获取需求确认指引与建单命令）
python -m video_flow drive --new

# 2. 用户确认需求后一行建单并锁定活跃项目
python -m video_flow init-brief ../video-flow-runs/my-video `
  --title "赛博修表匠" --goal entertainment --form standalone `
  --style cyberpunk --distribution horizontal --duration 24 `
  --constraint "全程保留机械齿轮特写" --mode codex

# 3. 进入唯一主循环：每步自动派单 / 自动规划 / 自动出审片看板并下达指令
python -m video_flow drive

# 4. 子 Agent 完成后一步收口，再继续 drive
python -m video_flow complete ../video-flow-runs/my-video TASK_ID --agent-id ACTUAL_CODEX_AGENT_ID
python -m video_flow drive
```

### 常用辅助命令

```powershell
# 切换当前活跃项目 / 只读查看下一步（不自动 dispatch）
python -m video_flow drive --use ../video-flow-runs/my-video
python -m video_flow drive --no-auto-dispatch

# 连载续集复用上一集已审定资产参考图
python -m video_flow inherit-assets RUN --from-run ../video-flow-runs/ep01

# 媒体项：本地导入 或 Codex 生图后一步归一化+写候选+自检
python -m video_flow import-media RUN --stage asset_media --reference-key CHAR001.work.front --file path/to/char.png
python -m video_flow prepare-media RUN TASK_ID --source path/to/generated.png --prompt "<生图提示词>"

# 局部返修前查影响范围 & 单项重开
python -m video_flow impact RUN --reference-key CHAR001.work.front
python -m video_flow invalidate RUN asset_media --item CHAR001.work.front --reason "调整服装细节"

# 导出多目标资产包（seedance25 / universal / kling）
python -m video_flow package RUN --format external-production --target seedance25 --out NEW_PACKAGE_DIR
python -m video_flow verify-package NEW_PACKAGE_DIR
```

在 Codex 中直接发一句：`按 AGENTS.md 执行 drive 循环，先跑 video_flow drive --new。我想做：……`（详见 [AGENTS.md](AGENTS.md)、[.agents/skills/run-video-flow/SKILL.md](.agents/skills/run-video-flow/SKILL.md) 与 [adapters/codex.md](adapters/codex.md)）。

## 目录结构

- `.agents/skills/`：仅保留顶层入口 Skill（`run-video-flow`、`skill-building-expert`）。
- `video_flow/skills/`：17 个内部专业角色 Skill（按 run 初始化时快照锁定哈希）。
- `config/`：`workflow.yaml`、`routes.yaml`、`production.codex.yaml`、`production.example.yaml`、`platforms/`、`providers/`。
- `docs/`：[任务契约](docs/contracts.md)、[v0.2 动态制作契约](docs/contracts-v02.md)、[仓库规范](docs/repository_policy.md)、[开发与试用记录](docs/development-status.md)。

## 验证

```powershell
$env:PYTHONUTF8='1'
python -m video_flow doctor
python -m unittest discover -s tests -v
python scripts/check_document_references.py
python scripts/check_repository_policy.py
```

可复现离线合成样例（目标目录必须尚不存在）：

```powershell
$env:PYTHONPATH='.'
python tests/test_v02_pipeline.py --write-f01 ../video-flow-runs/v02-synthetic-F01
python -m video_flow verify-package ../video-flow-runs/v02-synthetic-F01/delivery
```
