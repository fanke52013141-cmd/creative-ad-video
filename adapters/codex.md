# Codex 协调适配指南（`drive` 状态机强驱动模式）

本仓库采用 **反转控制（Inversion of Control）** 架构：Python CLI 的 `video_flow drive` 掌握全部流程状态、并发限额、填空模板与实时红线；Codex 主 Agent 只需机械遵守 [AGENTS.md](../AGENTS.md) 并在每一步运行 `drive`。

## 四个核心动作（主 Agent 只需记这 4 个）

1. **驱动下一步**：`python -m video_flow drive`（新项目加 `--new`，切换项目加 `--use <RUN>`，只读预览加 `--no-auto-dispatch`）
2. **一行建单**：用户确认需求后运行 `python -m video_flow init-brief ../video-flow-runs/<slug> --title ... --goal ... --form ... --style ... --distribution ... --duration ... --constraint ... --mode codex`（自动锁定 `.video_flow_active_run`）
3. **一步收口**：子 Agent 完成后运行 `python -m video_flow complete <RUN> <TASK_ID> --agent-id <ACTUAL_SUBAGENT_ID>`
4. **用户拍板**：收到 `STOP_FOR_USER_APPROVAL` 并取得用户明确决定后，执行 `approve`（通过）或 `invalidate`（退回局部修改）

## 子 Agent 执行规范（已内嵌在 `drive` 生成的 `spawn_args.prompt` 中）

- **文本 / 提示词 / 评审子 Agent**：直接复制并填写 `tasks/<TASK_ID>.template.json` 骨架，保存到 `work/<TASK_ID>/candidate.json`，然后运行 `python -m video_flow verify-candidate <RUN> <TASK_ID>` 直到返回 `"status": "ok"`（无需手写 `receipt.json`）。
- **混合媒体卡片的来源选择**：启动子 Agent 前二选一。已有本地图时执行卡片的 `optional_import_instead`；导入成功后该项不再 spawn 或 complete，仍进入独立目检。只替换未绑定、没有产出的来源选择预留，不覆盖正在执行的任务；重复导入同一原文件不会多记一次。
- **媒体生成子 Agent（`asset_media` / `board_media`）**：混合模式下，调用生图之前按 `spawn_args.prompt` 用真实子 Agent ID 执行 `python -m video_flow bind <RUN> <TASK_ID> <ACTUAL_SUBAGENT_ID>`；不明 ID 或绑定失败就停止，不调用生图。绑定成功后，将 `packet.fanout.reference_images` 中的已审参考图绝对路径传入 Codex 原生生图能力，一任务一图，自行目检后执行 `python -m video_flow prepare-media <RUN> <TASK_ID> --source <原图> --prompt "<提示词>"` 完成画幅适配（`image_fit: cover`）、哈希计算与自检。
- **独立目检评审**：媒体评审模板已自动预填每个目标项的 `target_id` 与真实 `media_sha256`，评审员必须实际打开每张图并将 `observations` 中的 `"待补"` 替换为具体可见画面细节。

## 防越轨保护与推荐开场词

- 每次运行 `drive` 前会自动执行仓库根目录卫生检查：若主 Agent 绕过状态机在仓库根写了散装 `story.md` / `storyboard.md` / 图片等，会直接触发 `PROTOCOL_VIOLATION` 硬阻断。
- 在 Codex 中开启新视频任务时，可直接发一句：
  > `按 AGENTS.md 执行 drive 循环，先跑 video_flow drive --new。我想做：……`
