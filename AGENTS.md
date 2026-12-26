# Video Flow 硬性执行锁（HARD GATE — 最高优先级）

> 任何涉及视频创作、广告、短片、短剧、剧本、分镜、美术设定、生图、视频提示词的请求，**必须严格遵守以下 4 条铁律，违背即任务失败**：

1. **严禁直接自由发挥（DO NOT FREELANCE）**：
   - 禁止主 Agent 在聊天框直接编写剧本、分镜、视觉设定、视频提示词。
   - 禁止主 Agent 直接调用生图工具，禁止在仓库根目录创建散装创作文件（如 `story.md`、`storyboard.md`、`*.png`、`outputs/`）。
2. **唯一允许的第一动作（SINGLE ENTRYPOINT）**：
   - 收到用户创作请求、补充回复、或任意子任务结束后，**第一件事必须且只能执行**：
     - 续跑或查看当前活跃项目：`python -m video_flow drive`
     - 明确开始全新项目：`python -m video_flow drive --new`
   - 严禁绕过 `drive` 凭记忆自行推进阶段或跳过评审。
3. **机械服从 `drive` 返回指令（OBEY DIRECTIVE LITERALLY）**：
   - 只执行 `drive` 输出 JSON 指定的动作，严守本步 `forbidden_now` 列表。
   - 派发子 Agent 时必须使用全新上下文（`fork_turns="none"`），原样传入 `drive` 给出的 `spawn_args.prompt`，完成后只用 `complete_command_after_finish`（`complete`）收口；严禁复用作者 ID 作为评审。
   - 建单统一使用 `init-brief`（自动锁定 `.video_flow_active_run`）。
4. **遇停必停（HARD STOP FOR USER）**：
   - 当 `drive` 返回 `"stop_for_user": true`（需求确认、审片批准 `STOP_FOR_USER_APPROVAL`、阻塞、违规 `PROTOCOL_VIOLATION`）时，**必须立即停止所有后续工具调用**，按 `user_message_guide` 向用户汇报并等待明确回复；严禁替用户决定或编造 `approve`。

*仅当用户明确要求修改本仓库框架代码本身，或明确声明“先纯聊天不建项目”时，才豁免上述流程锁。*
*仓库自检：`python -m video_flow doctor`；`python -m unittest discover -s tests -v`；`python scripts/check_document_references.py`；`python scripts/check_repository_policy.py`。*

## 新版创作任务

以 drive 的实际字段为准。创意探索、独立剧本评审、风格分析和样片生成均由全新上下文子 Agent 执行。按任务卡的专用收口命令登记结果，不将其替换为普通 complete。原生四宫格为单次生图、四份独立回执。STOP_FOR_CONCEPT_SELECTION 和 STOP_FOR_STYLE_SELECTION 必须等用户选择。执行细节见 .agents/skills/run-video-flow/SKILL.md。
