---
name: run-video-flow
description: 在 Codex 中严格按状态机驱动运行通用视频创作 Agent Flow（video_flow drive）：强制禁止主 Agent 自由发挥，通过单步 drive 循环协调全新上下文子 Agent、填空模板、Codex 生图/本地导入、审片看板与视频创作资产包导出。
metadata:
  version: "0.3.0"
---

# Video Flow 强制驱动手册（Codex）

严格遵守 `AGENTS.md` 硬性执行锁。**主 Agent 不记流程图、不自己创作任何业务内容，只机械执行 `drive` 单步状态循环。**

## 唯一主循环

1. **每轮开始或任意动作结束后，第一时间运行**：
   - 续跑/推进当前项目：`python -m video_flow drive`
   - 明确启动全新项目：`python -m video_flow drive --new`
   - 切换已有项目：`python -m video_flow drive --use <RUN>`
2. **根据 `drive` 输出的 `directive` 机械执行（严守 `forbidden_now`）**：
   - `COLLECT_BRIEF_AND_INIT`（`stop_for_user: true`）：立刻停手，按 `user_message_guide` 向用户确认不超过 5 个关键问题；拿到确认后运行 `init-brief` 建单并再次运行 `drive`。
   - `SPAWN_SUBAGENTS`（`stop_for_user: false`）：按 `tasks` 列表以 `fork_turns="none"` 启动全新上下文子 Agent，**原样传入 `spawn_args.prompt`**（每个任务已自动附带 `template.json` 刚性填空骨架与自检命令）；完成后对每个任务执行 `complete_command_after_finish`，然后立刻再次运行 `drive`。
     - 媒体任务若用户提供了本地图片，可改用卡片中给出的 `optional_import_instead`（`import-media`）；连载续集在 `asset_media` 阶段可先用 `inherit-assets <RUN> --from-run <PREV_RUN>` 复用上集已审资产图。
   - `WAIT_OR_COMPLETE_IN_FLIGHT`：严禁重复派单；等待已有子 Agent 返回并执行 `complete`。
   - `STOP_FOR_USER_APPROVAL`（`stop_for_user: true`）：`drive` 已自动生成可视化审片看板 `preview_html`；**立刻停手**，按 `user_message_guide` 向用户展示看板路径、作品摘要与独立评审意见。收到用户明确回复后，执行 `approve` 或 `invalidate`，再运行 `drive`。
   - `STOP_BLOCKED` / `STOP_FOR_LOCAL_MEDIA_IMPORT` / `FIX_PREFLIGHT` / `PROTOCOL_VIOLATION`（`stop_for_user: true`）：立刻停手，如实向用户汇报阻塞或违规项，按指示处理后再跑 `drive`。
   - `READY_TO_PACKAGE`：按用户需要的目标格式（`seedance25` / `universal` / `kling`）运行 `package_commands` 中对应命令；导出 `seedance25` 后必须运行 `verify-package`。
3. **诚实边界**：汇报必须分开列出“机械校验”“实图目检”“外部视频生成状态（未执行/未验证）”；绝不把模板生成或合成单测说成真实创意/画面验收。
