---
name: generate-media
description: 当任务包为单个 fanout 媒体项时生成资产参考图或首帧。当任务明确为 native_quad_task 时，生成一张严格映射的 2×2 分镜图，拆为独立首帧后验收。
metadata:
  version: "0.2.0"
---

# 单项媒体生成协议（Codex）

`media_item` 一任务只处理一张图，严禁拼图或多镜合并。参考图按本包绑定使用：人物锁身份/服装，空间锁布局，物件锁形制和已批准视图；参考图的演示姿态、底色和机位不替代当前镜头要求。

`native_quad_task` 是唯一例外。它只包含同一场景的一至四个连续镜头，必须生成一张 2×2 原生四宫格。按左上、右上、左下、右下严格对应 `packet.reading_order`，不得添加文字、分格标签或跨格主体。分镜组只在用户确认的风格锁定后生成。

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
   - 只画当前源镜片段 `t=0`（或续段锁定切点）的**单张干净首帧**。只用这个时刻已有的身体姿态、人物距离、物件起态和光线等可见线索表达，不预演动作结局，不把声音线索硬画成声源或文字。
   - **必须将 `packet.fanout.reference_images` 中的人物/道具/场景参考图作为视觉参考传入生图工具**，锁定人物脸型、服装、道具正反面与空间布局。
   - 操作镜头写清“使用面朝谁、手怎么接触、视线落哪、机位实际见哪一面”；只送入批准的当下视图。按批准的主观/越肩/展示机位或已发生的转向/翻页显示必要信息，不为表现游戏、书写或阅读而摆拍物件。参考图可见的一面不是分镜的露出指令。
   - 防止双人肢体粘连或视角矛盾；若锁定要求不能同时成立，报镜号/时点与矛盾并返回 `needs_input`，不要自行选新机位或补送视图。

4. **原生四宫格（`native_quad_task`）**：
   - 只读取该包的 `shots`、`reference_images`、`style_id` 与 `previous_end_state`。不读取完整 run 历史、别组镜头或其他风格方案。
   - 每格对应一个镜头的起态。人物身份、服装、光线和空间布局保持同场一致，动作由左上到右下连续推进。
   - 成功生成后运行 `python -m video_flow.native_quad split --source <四宫格图片> --out-dir <输出目录> --group-id <分组ID> --shots <镜头JSON>`。后续视频任务只引用拆出的单镜图，不能上传整张四宫格。
   - 局部返修只替换对应拆分图，然后运行 `python -m video_flow.native_quad rebuild --manifest <manifest> --cells-dir <输出目录> --out <审片四宫格>` 重建审片图。已通过的格子不得重生。

## 执行步骤（Codex Worker）

1. 按上述规则写清要生成的正向姿态、可见面和起态，不把反例写成待生成画面。整理 `packet.fanout.reference_images` 的绝对路径列表。
2. 调用 Codex 原生生图能力生成一张高清晰度参考图（保存到临时路径或 `packet.fanout.target_file`）。
3. 打开图片目检：主体与服装、手/物接触、角色视线、机位所见面、信息可读时点、空间布局及运动空间均须符合任务。操作动作对但面朝错、信息提前可读或应露出的证据缺失，均不合格；仅在本任务允许的返修额度内重做这张图。
4. 运行一条命令完成画幅归一化（按 `image_fit` 自动适配精确 PNG 尺寸）、SHA256 计算、规范 `candidate.json` 写入与契约自检：
   ```powershell
   python -m video_flow prepare-media <RUN> <TASK_ID> --source <生成的图片路径> --prompt "<完整生图提示词>"
   ```
5. 确认输出 `"status": "ok"` 后直接返回；**不需要手写 `receipt.json`**，也不要修改 `checkpoint.json` 或覆盖历史旧图。
6. 工具不可用或连续失败时，不写空候选，直接回报具体阻塞原因以便主 Agent 标记 `tool_blocked` / `needs_input`。
