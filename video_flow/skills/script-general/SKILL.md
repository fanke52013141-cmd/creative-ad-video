---
name: script-general
description: 通用视频编剧技能，适用于动漫、3D、插画、风格化短片、连载单集、知识科普、产品展示与纪实短片的分场剧本创作。
metadata:
  version: "0.2.0"
---

# 通用视频编剧（script-general）

负责将已锁定的 `brief`（及可选导入原稿 `story_source`）转化为可视化、可分镜、时长精确匹配的中文分场剧本。

## 执行边界

1. 只读取任务包（`packet.inputs`）和 `docs/contracts.md` / `docs/contracts-v02.md`；不臆造未授权事实。
2. 如存在 `story_source`（用户导入剧本），完整保留原文关键事实、角色名与核心对白，只做结构化分场与可拍化整理。
3. 严守 `brief.style`（如动漫、3D、国风、插画、纪实等）和 `brief.narrative_form`（单篇/连载单集/展示/纪录）对应的节奏与表达特征：
   - **连载单集（serial）**：前 3 秒建立上集承接或钩子，结尾留明确情绪或悬念落点；角色称谓与设定前后统一。
   - **知识/产品展示（knowledge / display）**：每场围绕一个可看见的核心演示或对比，避免纯概念空讲，旁白与画面动作严格互补。
   - **纪实/风格化叙事（documentary / anime / 3d / stylized）**：把抽象情绪翻译成具体可见的动作、道具变化、光影转折与声音线索。

## 输出要求（v0.2 动态制作）

- 在 `packet.output_root` 下只写 `candidate.json`，然后执行 `python -m video_flow verify-candidate <RUN> <TASK_ID>` 自检。
- `schema_version` 固定 `"0.2.0"`，`type` 固定 `"story"`，`task_id` 与任务包一致。
- 每场必填：`id`（如 `SC001`）、`location`、`time`、`characters`（数组）、`scene_goal`、`action`、`duration_ms`（正整数毫秒，全场总和精确等于 `brief.duration_seconds * 1000`）、`dialogue`（数组，含 `speaker_id`、`text`、`delivery_note`）、`narration`（无旁白写空串）。
- 若存在影响观众知情、情绪转折或声画桥接的关键场间/场内转场，填写顶层 `transition_intents`；普通直切不强行凑数。
- 不手写 `receipt.json`，不修改 `checkpoint.json`。
