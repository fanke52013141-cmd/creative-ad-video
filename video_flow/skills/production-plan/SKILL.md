---
name: production-plan
description: 为Video Flow v0.2将已审分镜智能组合为视频生成片段、逐镜首帧和时间区间。支持自适应同场合并、独立镜头与新制作最长30秒单源一镜到底；不调用视频生成。
metadata:
  version: "0.2.0-draft"
---

# 制作计划

启用 `segment_layout: quad_v1` 时，按批准的 `generation_group` 允许同组跨场合并，切点必须已批准且可在段内执行。每个 V 含补时最多 30 秒，平台上限更低时从严。复核计划的提交次数、总补时和必须分段的原因。2×2 总览由系统从独立首帧派生，每 V 一张，禁止把总览作为上传首帧或把四格拆为四个视频任务。若上游无理由地逐镜独立，应退回分镜纠正，禁止直接改批准结果。

## 接点交接（动态制作）

启用 `transition_edges` 后，`roll_match`、`reflection_match`、`dissolve`、`fade` 及任一 `j_cut`/`l_cut` 都须在生成段之间完成：分别准备 A 出点与 B 入点，交付包根 `剪辑交接.txt` 标注两端片段位置、时间和如何去掉补时。其他方式随可执行分段路由；同 V 仅让编译器将段内接点注入 A 末行。叠化缺余量或构图无法匹配时退回补素材，或由导演批准降级成动作点直切；不擅改覆盖时长，不在两个 V 各写一遍换场。

读取任务包、锁定的 production 配置和 docs/contracts-v02.md。只写 output_root 的 candidate.json 与 receipt.json。使用包内原始分镜和资产，不改故事。

调用 video_flow.production_runtime.plan_from_inputs(packet['inputs'], packet['production']) 获得可检查提案。逐镜读取 generation_mode：adaptive 默认同场合并，independent 强制独立，continuous_take 只允许一个 source shot；新制作所有源镜（含 continuous_take）至多30000ms，平台请求限时和已冻结的历史制作配置另计。连续人物行动、简单反打、同一轮对话和低风险短镜头优先合并。连续问答或递接动作应填写同一非空 continuity_group，分段器在同等任务数方案中优先保持该组完整。核心产品、复杂手部交互、精确首尾帧和高返工风险镜头应独立。不得仅因相邻或凑时长而合并。

multi_shot 片段必须满足锁定平台模式的单次限时，不能把模型容量当成整片限时。continuous_take 的人物、空间和摄影机必须能真实连续抵达每个阶段，无法连续抵达时不得伪装成一镜到底。计划必须保留每个源镜头毫秒范围，无遗漏、无重叠、不变速。没有适当动作边界时返回 needs_input。

核对每段 continuity_in/out、asset reference_keys、声音承接和逐镜首帧。动态模式每个 source shot 都有一个 kind=single_frame、frame_role=first_frame 的首帧，首帧只表现起始状态。每条 asset_binding 都必须有 visible_in_first_frame 布尔值，人物和关键物件在 false 时可作为补充视频参考，空间不得错误列入补图。supplemental_view 是可选的补充视图，不替代首帧。使用 actual reference_key，不凭空创建图片或音频标签。

### 源镜、首帧与片段是三种不同的单位

一个普通 S 镜通常有一张原生首帧；若导演已给合法 split_points_ms 与 split_states，长镜拆出的每个 source span 都要有与起点一致的新首帧，续段不可拿原镜 0 ms 的图顶替。一张独立图不可含四格、拼贴或接触表。k 个不同源镜组合成一个 V 时，仍按时间映射 k 张独立首帧，绝不是只有 V 的第一张；还需为确实使用的补图和声音留容量。场景、时间、上传上限及用户要求均以锁定 profile 为准，示例时长不是所有平台的通则。

例：同场孩子低头玩手机→家长察觉→孩子按灭屏，可以因同一语义组成一段；手机首次亮屏必须精确揭示消息内容时，允许独立成 V，不必为少一次请求牺牲信息时点。若计划中首帧已经关屏而 action 才要求关屏，退回产生错误起态的上游，不能在时间表中改成开屏来圆。制作计划只作文字/区间/容量验收，实际像素到媒体审查才有证据。

输出 type=production_plan，schema_version=0.2.0，含 segments、boards；items 必须与 segments 内容一致且 id=video_id。交独立评审。receipt 按原任务哈希与真实 agent_id 写入，禁止自审或更新checkpoint。

正常例：12个2秒镜头中，8个同场生活动作按连续性组合为两个 V，两个复杂产品特写独立，其余连续表演镜各按核准源镜制作（不得把两镜改称一条单源长镜）。失败：把已经要求 independent 的产品特写合进对话段，或把两个源镜伪称 continuous_take。验收以结构校验和独立评审为准。本包是功能草案，专业深度与真实行为评估尚未完成。
