---
name: production-plan
description: 为Video Flow v0.2将已审分镜智能组合为视频生成片段、逐镜首帧和时间区间。支持自适应同场合并、独立镜头与最长45秒单源一镜到底；不调用视频生成。
metadata:
  version: "0.2.0-draft"
---

# 制作计划

读取任务包、锁定的 production 配置和 docs/contracts-v02.md。只写 output_root 的 candidate.json 与 receipt.json。使用包内原始分镜和资产，不改故事。

调用 video_flow.production_runtime.plan_from_inputs(packet['inputs'], packet['production']) 获得可检查提案。逐镜读取 generation_mode：adaptive 默认同场合并，independent 强制独立，continuous_take 只允许一个 source shot 且可用当前配置的45秒连续模式。连续人物行动、简单反打、同一轮对话和低风险短镜头优先合并。连续问答或递接动作应填写同一非空 continuity_group，分段器在同等任务数方案中优先保持该组完整。核心产品、复杂手部交互、精确首尾帧和高返工风险镜头应独立。不得仅因相邻或凑时长而合并。

multi_shot 的片段必须满足30秒模式限制。continuous_take 的人物、空间和摄影机必须能真实连续抵达每个阶段，无法连续抵达时不得伪装成一镜到底。计划必须保留每个源镜头毫秒范围，无遗漏、无重叠、不变速。没有适当动作边界时返回 needs_input。

核对每段 continuity_in/out、asset reference_keys、声音承接和逐镜首帧。动态模式每个 source shot 都有一个 kind=single_frame、frame_role=first_frame 的首帧，首帧只表现起始状态。每条 asset_binding 都必须有 visible_in_first_frame 布尔值，人物和关键物件在 false 时可作为补充视频参考，空间不得错误列入补图。supplemental_view 是可选的补充视图，不替代首帧。使用 actual reference_key，不凭空创建图片或音频标签。

输出 type=production_plan，schema_version=0.2.0，含 segments、boards；items 必须与 segments 内容一致且 id=video_id。交独立评审。receipt 按原任务哈希与真实 agent_id 写入，禁止自审或更新checkpoint。

正常例：12个2秒镜头中，8个同场生活动作按连续性组合为两个 V，两个复杂产品特写独立，两个连续表演镜改为一条单源长镜。失败：把已经要求 independent 的产品特写合进对话段，或把两个源镜伪称 continuous_take。验收以结构校验和独立评审为准。本包是功能草案，专业深度与真实行为评估尚未完成。
