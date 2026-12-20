---
name: generate-media
description: 当任务包为单个 fanout 媒体项（media_item）时，为该项独立生成一张资产参考图或逐镜独立首帧；一任务一图，禁止合并，完成后调用 prepare-media 归一化并自检。
metadata:
  version: "0.2.0"
---

# 单项媒体生成协议（Codex）

先读 [多参考图职责](references/多参考图职责.md)。一任务只处理一张图，严禁拼图或多镜合并。

## 媒介来源分流

| 锁定路径 | 本次处理方式 |
| --- | --- |
| `hybrid` / `generate`（`codex_native`） | 使用 Codex 原生生图能力生成单张图；必须携带 `packet.fanout.reference_images` 中的已审参考图保持一致性，完成后运行 `prepare-media` 落盘并自检。 |
| `import` | 仅通过 `import-media` 登记用户本地真实图片，不得擅自生图或冒充生成。 |
| `mock` | 仅限离线测试夹具，标示为合成测试图，不可宣称真实画面质量。 |

## 一致性与构图硬规则

1. **严格按切片与参考图生成**：只读取当前任务包、锁定技能与 `packet.fanout.reference_images` 中列出的参考图绝对路径；不读取 run 内其他无关产物。
2. **资产图（`asset_media`）**：严格服从 `style` 的光线/色彩/材质规则及该资产的 `invariant_features` 与当前 `state` / `view`。
3. **逐镜首帧（`board_media`）**：
   - 只画当前源镜片段 `t=0`（或续段起态）的**单张干净首帧**，绝不画四宫格、绝不预演动作结局、绝不让角色摆白底定妆姿势。
   - **必须将 `packet.fanout.reference_images` 中的人物/道具/场景参考图作为视觉参考传入生图工具**，锁定人物脸型、服装、道具正反面与空间布局。
   - 防止双人肢体粘连或视角矛盾；若任务要求同时出现不可能共存的视点，立即停止并回报 `needs_input`。

## 执行步骤（Codex Worker）

1. 按上述规则撰写精准中文生图提示词，并整理 `packet.fanout.reference_images` 的绝对路径列表。
2. 调用 Codex 原生生图能力生成一张高清晰度参考图（保存到临时路径或 `packet.fanout.target_file`）。
3. 自己先打开生成的图片做目检：确认主体、服装、朝向、视线、手持物正反面、空间布局和可用运动空间均符合任务要求（不合格立刻重画，不要带着明显硬伤交卷）。
4. 运行一条命令完成画幅归一化（按 `image_fit` 自动适配精确 PNG 尺寸）、SHA256 计算、规范 `candidate.json` 写入与契约自检：
   ```powershell
   python -m video_flow prepare-media <RUN> <TASK_ID> --source <生成的图片路径> --prompt "<完整生图提示词>"
   ```
5. 确认输出 `"status": "ok"` 后直接返回；**不需要手写 `receipt.json`**，也不要修改 `checkpoint.json` 或覆盖历史旧图。
6. 工具不可用或连续失败时，不写空候选，直接回报具体阻塞原因以便主 Agent 标记 `tool_blocked` / `needs_input`。
