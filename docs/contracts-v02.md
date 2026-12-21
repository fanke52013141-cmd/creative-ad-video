# Video Flow 0.2 制作契约

通过 init 的 --production-config 显式启用，必须同时 --media。未启用时继续使用0.1契约，旧run不原地升级。执行规则仍由本项目AGENTS与锁定工作流决定。

生产配置分别选择图片来源和视频平台参数，所有值写进run/standard/production.json并锁定哈希。user_supplied表示依据用户手册，并未确认实际账号入口；test_only只用于合成测试。平台执行标签仍需要用户实际上传时核对。

正式Schema位于 video_flow/schemas/v02；源码模块 registry、production_plan、prompts、media 负责跨字段检查。候选必需schema_version=0.2.0。story/storyboard只用整数duration_ms。brief保留duration_seconds，精确转换为毫秒后核对；不可同时为同一镜维护两个时间来源。


### 四宫格与生成段

新 Codex 配置启用 `segment_layout: quad_v1`。一个 V 对应一次生成计划、一条视频提示词、一版四宫格总览。成片逐镜全屏播放。总览不占模型参考位，图片上传仍按各镜独立首帧和实际补充素材计数。沿用原工作流、逐项审查与返修。未启用该字段的历史运行不迁移。

1. 分镜按剪辑需要记录真实场次与每个切点。对能共同生成的相邻动作，填 `generation_mode: adaptive` 和相同的 `generation_group`。同场都未填组时允许沿用同场合并。跨场要求两边同组且已有明确的 `transition_edges`，不同组必分开。保留原场次，V 的 scene_id 只标入口，完整场次按 source_spans 回查。不要把多个剪辑镜伪装成一镜到底。
2. 分组是允许合并的范围。每次请求含补时上限为 30 秒，平台时长、参考位、多镜支持有更严限制时从严。保留锁定转场规则。滚转接切、倒影接切、叠化、淡变和 J/L 声桥交给后期。精确控制或返工风险需要单独生成时，在 `independent` 或 `force_independent` 的源镜写明 `independent_reason`。不为凑满秒数跨越强制边界。
3. 每段默认第一镜占左上，之后可在至多三个镜头标 `quad_anchor: true`，按镜序依次放在右上、左下、右下。标记不足时，从余下真实切点中优先选离其他选点及终点较远者。五镜及以上可共用一格，每格显示该组第一镜，列出覆盖的全部镜号及段内时码。少于四个起态的段保留空位，不添加镜头、重复首帧或猜测中间状态。逐镜链接可查全部画面。
4. 例如同组五镜依次为 4、3、3、5、6 秒。可选第 1、2、4、5 镜作四格，格内区间依次为 0–4、4–10、10–15、15–21 秒。第二格包含两次独立起态，视频时间表仍有五行。平台支持时按一段 21 秒执行，不能误按四次或五次生成。
5. 制作计划审查须检查请求数、时长、补时、每个独立原因和跨段后期表。媒体审查逐首帧进行，视频提示词按 V 审查。看板和通用、可灵交接中的审片页展示总览。Seedance 格式另在根目录交付 `四宫格分段.html`，可跳转到段提示词和独立首帧。验包从源镜、时码和文件路径重建该页。未实测的平台只可声称通过本地校验。

### 动态首帧任务的最小输入

动态模式每个实际生成区间的入口只交一张独立首帧，不出现拼图；历史阶段名 `board_media` 和编号 `SB###` 只用于兼容，不能从名字判断是多格板。分段、补齐时间和声画仍由原 V 计划负责，不因逐镜出图而强制逐镜生成视频。

- 首发任务包内嵌的数据和媒体引用只给当前机位、轴线、光线、入点构图及批准使用的相关引用。不在内嵌数据里提供其它镜头的时间线、段尾状态、当前镜后续动作或剧情摘要。这是上下文投影，不是文件权限隔离；校验仍保存完整制品的路径和哈希，返修还可能带广泛审查意见。评审和视频提示词任务仍保有其各自所需的上下文。
- 角色看得见、摄影机看得见、摄影机能读到是不同判断。例如相机只见手机后壳时，手机仍是可见资产；对应绑定设 `visible_in_first_frame: true`，并按资产字典选择 `first_frame_view: back`。后入画道具设为 `false`：不将它的图片或信息面传给本张首帧，但视频段继续保留已批准的补充参考。写了 `first_frame_view` 却无该已批准的必需视图，不能静默改成其他角度。
- 原镜头的 `visible_in_first_frame` 只描述 t=0。时长分段后的续接首帧以明确的 `split_states` 为画面依据；旧契约没有逐分点的可见性字段，续段允许使用同镜已批准引用，须通过独立实图验收。不能把此例外解读为允许引用其他镜头或篡改首帧状态。
- 当道具开场可见、后段因剧情主动转向且需要新视面时，可同时声明不同的 `first_frame_view` 与 `supplemental_view`，例如开场 `back`、随后 `front`。归属明确且已批准的后段视面计入 V 片段的参考容量，不传给开场图。
- 机械审查验证输入与文件绑定；摄影机看到哪一面、人物手和视线合理、满分可读时机，必须看实际成图，被拒的单张只返工该张。

## 资产

assets.items 每项含id、kind、description、display_name、continuity_rules、invariant_features数组、shot_ids、states和media_requirements。state含state_id、description、shot_ids；媒体需求含reference_key、state_id、view、required、coverage_policy。当前运行队列支持independent策略，scene_reference未实施，遇到时明确反馈。人物、空间、物品均按需求独立派发；没有人物或物品时清单注明不适用。

同一个reference_key表示身份/状态/视图，返修递增revision。图片必须放在任务指定路径，不覆盖已接受旧图。实际可解码PNG、尺寸与哈希符合任务才可提交，视觉审查仍需独立看图。

## 分镜与制作计划

storyboard.items 每镜有id、order、scene_id、beat、action、start_state、end_state、duration_ms、shot_size、camera_position、primary_camera_motion、axis、cut_motivation、lighting、sound、asset_bindings。binding含asset_id、state_id、purpose、start_state、end_state。

### 动态模式（新项目默认）

在生产配置中设置 `prompt_style: dynamic` 和 `board_max_panels: 1`，选定支持原生声音的配置。所有资产绑定都明确 `visible_in_first_frame`。该属性表示该镜首帧是否能看见绑定物。后入画的人物和关键道具设为 false，可用 `supplemental_view` 指定已批准的视图。未指定时选当前状态首个必需视图。场景参与首帧设计，不进入视频图片占位。对首帧可见性进行人工目检，程序不自动猜测图片内容。

每条源镜可指定 `generation_mode`。默认 adaptive 将同场相邻镜头按时长和上传图片容量合并。在相同请求数下优先保护 `continuity_group` 相同的相邻动作或对话，再减少补时。independent 或 force_independent=true 保持独立。continuous_take 要求一条连续源镜，不能通过切镜重置摄影机。新建制作 run 冻结 `source_shot_max_duration_ms: 30000`，任何单源镜（含 continuous_take）均不得超过 30 秒；一个场次或成片可更长。生成段 V 的限时仍取自所选模式：若平台单次容量小于一个合规源镜且该镜允许拆段，提供 `split_points_ms` 与以时间字符串为键的 `split_states`，为每个续段另做首帧；同一源镜被拆成多个请求，仍不改变该源镜的叙事时长。原已锁定且没有源镜政策字段的历史 run 继续按原契约核验。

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

Codex 协调方式见[Codex 协调适配指南](../adapters/codex.md)。使用 `--mode codex` 时启用 `codex_native` 生图与本地混合导入（`hybrid`），并支持通过 `prepare-media` 自动画幅归一化与 `complete` 一步收口；纯离线仅导入流程继续使用 `--mode production`。

### 首帧契约 scoped_v1（新动态项目）

新版示例锁定 `frame_contract: scoped_v1`；已有运行不因升级改变。分镜导演在生产分镜顶层一次性分类原约束，不增设逐镜全量问卷：
`"frame_rule_scope":{"brief":{"0":"all","1":[]},"style":{"LIGHT":"all","REVEAL":{"S001":[12000]}}}`。brief 键为 constraints 从 0 开始的索引，style 键为规则 id。`all` 发给所有首帧；镜号数组如 `["S009"]` 发给该源镜的所有开拍点；精确对象如 `{"S001":[12000]}` 只发给该源镜 12000 毫秒开拍的续段（时间只能填 0 或该镜已声明的 `split_points_ms`）；`[]` 表示不适用于首帧。模板用不可提交的 `null` 提醒逐条分类，不默认把后镜剧情打给前面。原文混有全局与后镜揭示时，先按原义拆分再分类。

对于涉及翻面、读屏、正反试卷等的绑定，标 `view_sensitive:true` 并指定 `first_frame_view`。批准的多视图绑定在可见首帧只进一个匹配视图。可拆长镜有实际切点时，仅对多视图、晚入画或视角敏感绑定明确切点状态（例如 `"split_visibility":{"10000":{"visible":true,"view":"back"},"20000":{"visible":true,"view":"front"}}`；仍未入画填 `{"visible":false}`）。`split_states` 仍描述各切点动作起态，机位确实变了才用 `"split_camera_positions":{"12000":"孩子右侧过肩"}`；文字不能代替引用选择。允许有动机的亮屏，不设置「所有屏幕禁拍」规则。普通单视图且已入画的绑定无须逐切点重复声明，消失时仍应标 false。

## 逐图片证据、返修与缺材料暂停（新锁定的制作 run）

新建 0.2 制作 run 把 `review_protocol: item-evidence-v1` 写入带哈希的 workflow 快照。旧 run 快照无这个标记，仍按旧规提交、复核与导出，不修改旧素材或回执。

媒体评审（资产和首帧）每张实际打开的图片都需一条 `observations`。例如：`{"target_id":"SB001","media_sha256":"<实际文件的64位摘要>","observation":"孩子的视线向下，机位只看到手机背面，屏上信息尚未揭晓。"}`。ID 必须完整且唯一；摘要要与该次收到并仍在磁盘上的图片一致。“已检查”“OK”等不能作为证据。对照目标参数判断观察，不把纸面倒字一概视为错误。重复规范镜头允许有相同的真实观察。程序只能验证绑定和明显占位，不能证明审片人真的看过或画质过关；打不开就暂停，不能打通过。

扇出返修的 `repair` 二选一：
- `{"scope":"items","target_ids":["SB001"]}`：每条问题写 `target_ids`，与上述集合一致。缺失、未知或重复 ID 直接退回，不猜测、不整批重做。重派单项只收到自身问题和观察，未改项保留旧回执。
- `{"scope":"all","reason":"全部资产错误地使用了黑底，具有共同成因"}`：确有共同原因才使用，勿另填选项列表。改完重新评审当前集合，之前导出的旧包不被覆盖。

缺资料或工具不可用：`retry RUN TASK_ID --kind needs_input --reason "..."`（工具不可用为 `tool_blocked`）。它暂停当前任务，不提供新额度、不会再派另一个 worker。人补好外部条件后用 `resume RUN TASK_ID --reason "..."` 续同一任务；如此前未 bind 仍须 bind，如已 bind 仍由原身份 submit。补充会改变锁定输入时，走修订/失效流程，不能偷偷换文件。真正内容失败使用原 `retry`，初次加配置的修订次数用完就停止。用 `status.blocked` 区分等待谁、缺什么、哪项耗尽预算；暂停和耗尽项均不列为可重新派工。
### 新契约中的剪辑与对白

- 连续镜头允许树叶真实遮挡镜头，也允许写“不硬切”；“身影掠过时遮挡转场”“笔落下时硬切”才是有触发点的剪辑。无法用受支持剪辑词表达时，写清“发生了什么动作＋硬切/匹配切/遮挡转场/叠化至下一镜”，不要拿单独的“遮挡”冒充转场。
- 有 voice_handoff 时，每条 cue 的 video_ids 只指向一个 V，另写该 V 的 `span_id`，相同台词的每次发声有自己的 cue_id。正文在该镜写明人物与原句，例如 `妈妈轻声问：“写完了吗？”`；最简无歧义句式是 `妈妈：“写完了吗？”`。音色资料用 `speaker_id: 妈妈`、`character_id: CHAR001` 分开登记。讲究自然时先写人物动作，再独立写有署名的短句。无法辨认的代词或复杂归属退回澄清，不猜是谁说的；这验证的是对白文本的归属，不验证合成音色或口型。

### 叙事接点协议（动态制作 `edge_v1`）

不新增运行阶段。剧本的 `transition_intents` 只登记影响叙事、观众知情或声画节奏的关键连接：场景 A/B、用途、感知桥梁、何时揭示。没有关键连接可以留空。分镜的 `transition_edges` 一旦采用，按既定镜序明确所有相邻源镜接点，每个只写一次（N 个源镜有 N−1 个接点）；普通连接用短直切，不为凑种类加特效。同一源镜内部的遮挡、滚转或平台时长续段不新增接点。每条关键意图由一个接点引用并接受复核。同一场景内也可以有关键意图。

每个接点记录出镜和进镜的可见动作、切换触发条件、方法；J/L 独立列声音方向及声音线索。分镜仍是一张独立干净首帧，不把人为遮罩或模糊拼进正式首帧。制作计划根据真正的 V 边界生成路由；叠化、淡变、滚转接切、倒影接切和 J/L 声桥走后期，必要时分段。同 V 内生成的切点由程序写到前一镜一次，后一镜加同镜入点。跨 V 的工人只接到自己那端的开场/收尾动作，不接到另一段的画面与转场命令，跨段剪辑指令（两端本地时码、衔接、声音、补时处理）进入交付包顶层 `剪辑交接.txt`。每个 V 继续只交一份平台提示词。

独立包复算路由，核对提示词中的前后动作和正式切点、剪辑交接文本；只验证结构和交付一致性，不证明实际成片对齐、遮挡完整、音频自然或包签名真实性。未启用协议的已锁定运行行为不变。完整制作决策参见[镜头接点决策卡](../video_flow/skills/storyboard-direction/references/镜头接点决策卡.md)。
