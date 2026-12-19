# Video Flow 0.2 制作契约

通过 init 的 --production-config 显式启用，必须同时 --media。未启用时继续使用0.1契约，旧run不原地升级。执行规则仍由本项目AGENTS与锁定工作流决定。

生产配置分别选择图片来源和视频平台参数，所有值写进run/standard/production.json并锁定哈希。user_supplied表示依据用户手册，并未确认实际账号入口；test_only只用于合成测试。平台执行标签仍需要用户实际上传时核对。

正式Schema位于 video_flow/schemas/v02；源码模块 registry、production_plan、prompts、media 负责跨字段检查。候选必需schema_version=0.2.0。story/storyboard只用整数duration_ms。brief保留duration_seconds，精确转换为毫秒后核对；不可同时为同一镜维护两个时间来源。

## 资产

assets.items 每项含id、kind、description、display_name、continuity_rules、invariant_features数组、shot_ids、states和media_requirements。state含state_id、description、shot_ids；媒体需求含reference_key、state_id、view、required、coverage_policy。当前运行队列支持independent策略，scene_reference未实施，遇到时明确反馈。人物、空间、物品均按需求独立派发；没有人物或物品时清单注明不适用。

同一个reference_key表示身份/状态/视图，返修递增revision。图片必须放在任务指定路径，不覆盖已接受旧图。实际可解码PNG、尺寸与哈希符合任务才可提交，视觉审查仍需独立看图。

## 分镜与制作计划

storyboard.items 每镜有id、order、scene_id、beat、action、start_state、end_state、duration_ms、shot_size、camera_position、primary_camera_motion、axis、cut_motivation、lighting、sound、asset_bindings。binding含asset_id、state_id、purpose、start_state、end_state。

### 动态模式（新项目默认）

在生产配置中设置 `prompt_style: dynamic` 和 `board_max_panels: 1`，选定支持原生声音的配置。所有资产绑定都明确 `visible_in_first_frame`。该属性表示该镜首帧是否能看见绑定物。后入画的人物和关键道具设为 false，可用 `supplemental_view` 指定已批准的视图。未指定时选当前状态首个必需视图。场景参与首帧设计，不进入视频图片占位。对首帧可见性进行人工目检，程序不自动猜测图片内容。

每条源镜可指定 `generation_mode`。默认 adaptive 将同场相邻镜头按时长和上传图片容量合并。在相同请求数下优先保护 `continuity_group` 相同的相邻动作或对话，再减少补时。independent 或 force_independent=true 保持独立。continuous_take 要求一条连续源镜，不能通过切镜重置摄影机。示例配置多镜 30 秒，连续单镜 45 秒。超出普通容量的可拆镜必须提供 `split_points_ms` 和以时间字符串为键的 `split_states`，续段由新起态制作首帧。长镜超过单次上限时交导演调整。

完整计划由 `video_flow.production_runtime.plan_from_inputs(packet["inputs"], packet["production"])` 生成。每个 source span 对应一张 single_frame，角色 first_frame，时间严格等于 span 起点。分段后仅给视频工作者当前切片，禁止重新编号源镜。实际上传槽位由每段的分镜顺序和去重后的补充视图确定。图片与声音分别按 01_、02_ 编号。brief.distribution 为 vertical 时独立首帧按 720×1280 输出，其他情况沿用默认横幅 1280×720。

## 动态视频提示词

每个任务对应一个 V。复制任务给出的 task_id、schema_version、item、video_id、mode、references，type 为 video_prompt，duration_ms 取 generation_duration_ms。每条 timeline 原样保留 local_start_ms、local_end_ms 和 span_id 或 padding_id。非补时行写以下字段。

- action 用一句或数句连贯描述动作发展，人物当下语气、原台词、同步音效和对方反应直接跟随动作。首帧已经展示的环境、服装和姿势不复述。
- camera 只写主运镜，景别与机位来自已批准分镜。sound 记录复核用声画信息，不另拼一段声音说明。
- transition 写在同段相邻两镜的前一镜，包含发生条件和切换方式，例如“笔尖触纸时硬切”。末镜留空。跨 V 后期剪辑点保留在 edit_sound。一镜到底不写切镜。
- 补时行由渲染器固定为保持结束姿态。禁止正文手写上传编号、素材 token、单独说话人标签。全局设置、音轨摘要和限制只供内部复核，必须听见的台词和音效要直接写入 action。

程序在第一行按片段内序号声明分镜图，第二行按需声明补充素材，有声音才追加音色声明。导出时在 run 的 `artifacts/voice_handoff/1.json` 读取 voices 和 cues。voices 每项含 voice_id、speaker_id、character_id、canonical_name、file、sha256、format、duration_ms；cues 每项含 cue_id、speaker_id、text、video_ids 和可选 voice_id。沿用 MP3 文件验证，声音只声明一次，台词保留在动作中。

`分镜板/V###/` 内只交付本段实际素材和单个视频提示词 TXT。映射信息留在包级 `_校验/manifest.json`。交付后用 verify-package 独立验证文件、时序及绑定，实际平台标签在上传后再核对。

## 审查与诚实边界

review的criteria以packet为准，coverage精确列items。视觉评审必须实际查看所有目标图，记录证据；文件哈希和解码检查不证明外貌一致。作者与评审身份隔离，automatic仍独立评审。媒体验收、平台绑定和视频效果分别记录，交付不宣称视频已经生成。

当前基础专业包中production-plan与prop-visual-design为draft；深度知识包和真实创作行为测试的进度单独记录。合成端到端测试验证执行与交付，不代替真实创意质量。

## 旧版任务包到候选的具体映射（仅限未启用 dynamic）

逐片段工作者遵循下表，不沿用0.1逐镜字段：

| 候选字段 | 类型 | 唯一依据 |
| --- | --- | --- |
| task_id | string | packet.task_id |
| schema_version | string | 固定0.2.0，与packet一致 |
| type | string | video_prompt |
| item | string | packet.fanout.item，例如PROMPT-V001 |
| video_id | string | packet.fanout.spec.segment.video_id |
| mode | string | 同一segment.mode |
| duration_ms | 正整数 | 同一segment.generation_duration_ms |
| references | 数组 | packet.fanout.references原样复制，含reference_key、canonical_name、file、sha256、media_revision、planned_slot、role |
| global_setting | 非空中文 | brief/style与当前场景约束，正文引用用受控token |
| timeline | 有序数组 | 同一segment.timeline原样保留边界与span/padding身份，逐项增加action/camera/sound |
| audio | 非空中文 | edit_sound和用户需求；明确静音或后期制作也是合法值 |
| constraints | 非空中文 | 本段相关约束，不删除用户明确需求 |

timeline的local_start_ms和local_end_ms是本段相对整数毫秒；source_spans的source_start_ms/source_end_ms是源镜内部的范围。跨段承接由segment.continuity_in/out给定，可能是含state的对象；程序渲染其state。作者不能用全片秒数替代本段毫秒，不能把padding写成源剧本新事件。

例如任务确有reference_key为CHAR001.work.front时，可写 `{{ref:CHAR001.work.front}}抬起右手，手指停在门把前`。任意未知key、未解析token、作者自行写的@图片序号或改动references均应被拒绝。每段planned_slot从1重新分配，不复用上段编号。

普通交谈的自然语言提示词与0.1逐镜候选继续使用原契约；本表仅适用于明确启用的0.2任务。candidate.json中的prompt可省略；显式提供时必须等于程序渲染。receipt.output_sha256由作者计算实际候选文件字节，不手抄哈希，不把内部对象重新序列化后的哈希冒充文件哈希。

## 旧版交付与独立校验的边界（仅限未启用 dynamic）

导出读取已接受并经run审计的产物，生成剧本、详细分镜、分类图片、分镜板、角色声音参考和每V对应TXT。每个 `分镜板/V###/` 是扁平、自包含的生成单元，直接包含板图、视频提示词、参考素材映射、该段实际引用的场景、人物和物品图片，还包含该段所有出场角色对应的声音参考文件，不得在段目录内再建分类子目录。角色即使本段无台词，只要出现在参考图中也必须复制声音。外层分类目录和 `声音参考` 保留全量素材总览。包内只引用相对路径，规范名称等于图片文件名去扩展名。

声音交接文件位于run内 `artifacts/voice_handoff/1.json`，逐项登记voice_id、speaker_id、character_id、规范名、源文件、MP3哈希和时长，并用 `dialogue_cues[].video_ids` 明确每个cue所属的V片段。每份视频提示词必须先输出 `声音参考声明`，列出本段所有出场角色、实际声音文件和用途。每句台词必须带 `[说话人：角色名]`。

场景图保留在V目录并写入素材映射，但视频提示词不得写场景参考声明，不得使用场景图片位，也不得在正文用 `{{ref:...}}` 引用场景资产。`asset_kind=space` 的引用只作为后台上传参考。独立verify-package重读全部文件、重算hash、解码图片和MP3、检查场景声明缺席、同屏角色声音齐全、说话人标记、声音副本和段目录文件集合，并核对片段时间覆盖、板格顺序、素材映射及锁定的有限平台容量。

manifest与可重算的validation_report不进入payload哈希集合，避免自引用。源码产物审计与包内完整性是两项不同检查；无签名manifest的包内一致性不提供身份认证。导出器不能用自己写入的passed=true代替独立复验。

正式素材包写production_package_ready；mock或test_only来源写synthetic_package_ready，并说明图像只为协议测试。两者均保留平台绑定pending、外部视频结果unverified。图片视觉通过与视频实际效果通过也分别记录。

## 导入身份与宿主适配

宿主职责见[宿主接口契约](../adapters/host-contract.md)。人工提供已有图片可以通过明确的导入路径进入媒体处理，但必须保留来源、文件hash与独立审查。当前没有专用导入执行者时，不能伪造一个真实agent_id来绕过bind。后续import actor契约应与真正的worker身份分别登记，不能把字符串标签当成认证证明。

DeepSeek接入状态见[DeepSeek Harness适配说明](../adapters/deepseek-harness.md)。文档描述能力映射与待执行验收，不代表已在该宿主完成试跑。工具名称由实际环境发现，不从其他平台推断。
