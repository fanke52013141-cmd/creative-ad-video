---
name: storyboard-direction
description: 将已锁定的剧本与艺术指导转译为可剪辑、可执行的通用分镜候选；设计节拍、空间调度、镜头动机、声画、连续性账本和生成风险。适用于广告、叙事短片、无对白片等前期分镜；不替代剧本定稿、独立审查或具体平台提示词。
metadata:
  version: "1.0.0"
  language: zh-CN
  status: draft
---

# 分镜导演

## 接点交接（动态制作）

**相邻镜接点。** 先取已接受剧本的关键节拍意图，再落到实际相邻源镜，给动作、画面方向/位置或声点分别确定出点、入点。普通直切不必额外填一页说明；同一源镜内经过柱影或镜头倒置不构成剪切。设计遮挡时仍保留清晰的正式 B 首帧，遮罩或过渡余量不顶替首帧。需要比较接法时读[镜头接点决策卡](references/镜头接点决策卡.md)。 使用新协议时，在顶层 `transition_edges` 按镜序为 N 个源镜列 N−1 个接点，不把持续镜头内分段或动作当新增镜头。

## 新锁定首帧的实用判据

仅当任务的 production 指定 `frame_contract: scoped_v1`：分镜阶段按锁定 brief 约束索引和 style 规则 id 一次性填写 `frame_rule_scope`，区分全片、指定镜头和非首帧规则；独立审查核实语义，不把 S009 的揭示泄露给 S001。普通已入画的单视图资产不填多余表格。可读面、晚入画或双面道具存在歧义时，写明首帧和实际切点当时的可见性与视图。首帧作者只读本镜已批准的规则与参考，不用上一段的“背面”猜下段，更不能拿整段上传图作首帧。明确展示屏幕的镜头允许正面。字段与例子见 docs/contracts-v02.md 的 scoped_v1。

## 动态制作优先规则

v0.2 的正式字段见 docs/contracts-v02.md 和 video_flow/schemas/v02/storyboard.schema.json。每镜写 order、整数 duration_ms、shot_size、camera_position、primary_camera_motion、lighting、asset_bindings 以及原有动作和连续性字段，总时长精确对齐。下面 duration_seconds 示例只适用 v0.1。动态模式先读[导演统筹与生成模式](references/导演统筹与生成模式.md)。切镜必须有触发动作和方式，给连续对白、递物及视线反应组标明 continuity_group。不同镜头可联合生成，但每镜拥有独立首帧。


动态分镜只需要当前锁定 brief、story 和 style；此时正式资产拆分尚在下游，不把不存在的参考图当作分镜前置条件。先用当前场景的座位、门窗或物体建立相对坐标，再决定相机。只有持物、递物、文字/屏幕揭示或跨镜姿势容易误读时，才把“谁在看、物的哪面朝谁、镜头此刻看到哪面、何时才揭示”写进已有的 start_state、camera_position 和绑定的 purpose/start_state/end_state。发生翻转、交接或换机位，写明原因；空景不填无关清单。不要另造必填 JSON 键。详见[空间与揭示判例](references/导演统筹与生成模式.md)。

## 版本与交付

## 边界与交接

输入应含任务标识、目标、锁定剧本及版本化引用、艺术指导、时长与画幅、制作方式、不可变事实和验收约束。读取必要原文，不只读他人摘要。缺剧本、关键因果、产品事实或必需资产时返回 `needs_input`，列缺失字段及受影响镜头；非关键偏好可作显式假设。只交付前期文本候选，不生成付费媒体、不发布、不修改总检查点、不代替用户批准。

仅在 v0.1 下，输出是通用 artifact：`task_id`、`type: "storyboard"`、`items`。每镜必须含 `id/scene_id/beat/action/start_state/end_state/duration_seconds/axis/cut_motivation/sound`，除正数时长外均为非空字符串，详见 [契约](schemas/storyboard-artifact.schema.json)。场景集合精确覆盖上游 story.items.id，总时长与 brief 差不超过零点五秒；平台片段限制只来自当前任务 profile。此契约不能直接冒充旧 V8 的 `shots` 格式。

## 执行顺序

1. **锁定边界**：列输入 revision/hash、原文范围、事实与假设；冲突交主代理裁决，不能靠镜头掩盖剧本缺口。
2. **标节拍**：把每段变成“观众先知道什么—人物做何选择—观众后知道什么”，分开动作与状态变化。按 [节拍方法](references/01-beat-and-information.md) 生成节拍到镜头映射。
3. **画空间**：给人物、道具、出入口和机位统一命名，锁轴线、视线、运动方向和遮挡。按 [空间与镜头](references/02-space-and-camera.md) 选可执行的调度。
4. **定镜头**：逐镜写起止状态和切换理由。景别、机位、运动必须服务信息、关系或感受；删除无贡献镜头，保留可剪接的动作接点。每镜指定 generation_mode，adaptive 允许同场智能合并，independent 保护高风险镜头，continuous_take 只给单一源镜的连续动作。连续问答或递接动作写同一非空 continuity_group，表示制作计划应优先避免在组内拆分。
5. **定首帧与资产**：首帧只能画镜头开始状态。每个 asset_binding 明确 visible_in_first_frame=true 或 false，包括场景。人物和关键物件在 false 时可在视频阶段作为补充参考，场景 false 仅用于校验，不列为补图；需要额外视图时写 supplemental_view。
6. **定声画**：先写声源、信息作用、声画关系，再写音乐气氛；用 [声画与连续性](references/03-sound-continuity-risk.md) 建账本及风险替代方案。台词先由人物动作承载，剪辑点明确写硬切、动作匹配、视线匹配、遮挡、叠化或声音桥接的条件。
7. **走完整片**：按真实时长朗读动作、对白与停顿，检查前后镜头、总时长、画幅安全区、可见事实和上游约束；不把纸面估时当观众测试。
8. **交候选**：输出 artifact、必要的空间说明、账本、风险及作者收据。独立审查由其他角色完成；作者不得填写接受、通过或用户签名。

## 分支与失败处理

- 广告读取 [咖啡案例](references/04-coffee-case.md)：检查产品出现是否引发行动，不擅造功效或商业承诺。
- 无对白叙事读取 [无对白案例](references/05-silent-case.md)：保证选择、阻力、后果可由画面与声音辨认，不能用解释文案补救。
- 生成式制作在设计稳定后拆风险，不默认必须碎切；复杂接触、身份延续、精确文字优先安排参考、合成或剪辑方案。
- 已知约束互斥时返回 `blocked` 与最小改动选择；只缺材料时返回 `needs_input`，不输出假装完整的镜表。

## 验证与阅读

执行 `python scripts/validate_package.py --package-root <本包绝对路径>` 检查引用、契约、示例与实际汉字数。用 [评估](evaluation/README.md) 的锚点记录字段级证据；机械成功只能说明格式与计数，不能构成创作验收。外部资料的可访问范围、原意与本包转译见 [来源](references/06-evidence.md)。初次执行先读前三份方法；案例按形式选读；修复任务同时读 [坏例修复](references/07-repair-playbook.md)。

动态契约允许在开场可见的绑定上指定 `first_frame_view`（使用该资产已批准的 view 值）。例如相机见手机背壳时指定 `back`，不传屏幕正面；整个手机在后半镜才进入画面则设 `visible_in_first_frame: false`。把说话、翻转、举给别人看等后续动作留给视频阶段，不写入首帧状态。
