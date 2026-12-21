# Changelog

## 2026-12-21 - 分镜、返修与多目标交付优化

- **分镜与首帧**：新版制作的单源镜不得超过 30,000 毫秒；整片时长、平台单次生成容量独立计算。规则须明确作用范围，同镜拆段时只向当前首帧传该切点的起态、视图及机位。六个角色 Skill 补了具象化与自然视点的正反例。
- **声画交接**：新版 Codex 配置独立核对已批准对白的说话人、原句和片段，不依赖音色文件。必需同期声进提示词，后期声音单列交接。Seedance、通用和可灵均可本地验包。
- **看板与返修**：逐切片显示起态和缺图；返修附用户意见及上一版，未受影响的首帧及评审成对保留。混合模式支持用本地图接管未开工的生图预留。
- **兼容与验证**：新项目锁定新版，不自动迁移历史运行。179 项离线测试通过；未做真实平台上传和成片验证。见[本次发布说明](docs/2026-12-21-release-notes.md)。

## 2026-12-20 - v0.3.0 Codex 通用视频 Agent Flow 与防漂移强驱动改造

### Added
- [driver] 新增状态机单步强驱动模块 `video_flow/driver.py` 与 `python -m video_flow drive`（支持 `--new`、`--use`、`--no-auto-dispatch`、`--limit`）：反转控制权，由程序自动维护 `.video_flow_active_run` 活跃指针、自动派发就绪批次、在 `standard` 档位自动穿透执行 `auto-plan`、在 `awaiting_approval` 自动渲染可视化审片看板并下发 `STOP_FOR_USER_APPROVAL` 硬刹车，同时在最新上下文实时注入 `directive`、`forbidden_now` 与现成 `spawn_args.prompt`。
- [driver] 新增 `workspace_hygiene_check` 防越轨探测：每次 `drive` 前扫描仓库根目录，若检测到主 Agent 绕过状态机写入的未登记 `story.md`、`storyboard.md`、`*.png`、`outputs/` 或 `checkpoint.json`，立刻返回 `PROTOCOL_VIOLATION` 硬阻断。
- [driver] 新增零阻力建单命令 `python -m video_flow init-brief`：支持命令行参数直建 `brief.json`、原子初始化 `--mode codex`（可选 `--story-file` 同步导入原稿）并锁定活跃 run。
- [templates] 新增刚性填空模板生成器 `video_flow/templates.py`：每次派单自动在 `tasks/<TASK_ID>.template.json` 生成精确骨架（预填 `frame_rule_scope`、`assets` 全部绑定 ID/状态、`edit_sound` 逐镜项、`video_prompts` 精确 `references`/`timeline`、所有评审的 `target_sha256`/`coverage`/`criteria` 与媒体评审带真实 `media_sha256` 的 `observations` 骨架，占位词 `"待补"` 未替换将被自检严格拒收）。
- [codex-media] 新增 `--mode codex`（`config/production.codex.yaml` + `config/providers/codex-image.yaml`）：打通 `codex_native` 原生生图与 `import-media` 本地导入混合模式（`hybrid`）；新增 `video_flow/media.py` 的 `normalize_image`（`image_fit: cover|contain` 无损居中裁切/填充）、`prepare-media` / `normalize-image` 命令，并在 `board_media` 任务包透传关联资产图的绝对路径列表 `reference_images`。
- [cli] 新增低摩擦编排命令 `verify-candidate`（子 Agent 自检）、`complete --agent-id`（原子绑定 + 自动算哈希写 `receipt.json` + 提交验收）、`next`（控并发批次指引）、`auto-plan`（确定性分段规划与机械核验）、`inherit-assets`（连载续集一键复用上集已审资产图）。
- [routes] 放宽 `config/routes.yaml` 并新增通用编剧技能 `video_flow/skills/script-general/SKILL.md`：在保留 `script-ad` / `script-shortfilm` 写实专业包基础上，支持 `anime` / `3d` / `illustration` / `ink_wash` / `stylized` / `cyberpunk` / `claymation` / `documentary` 风格及连载单集、知识科普、产品展示与纪实短片（诚实标注 `capability_tier: specialized | generic`）。
- [preview & export] 新增可视化 HTML 审片看板 `video_flow/preview.py`（`python -m video_flow preview RUN`）与多目标资产包导出器 `video_flow/exporters.py`（`package --target seedance25 | universal | kling`、`config/platforms/universal.yaml`），通用/可灵包内嵌便携式 `00_审片看板.html`。
- [tests] 新增 `tests/test_codex_flow_optimizations.py` 与 `tests/test_driver_discipline.py`，全仓 160 项测试全部通过。

### Changed
- [governance] 重写 `AGENTS.md` 为 24 行硬门禁执行锁，同步收束 `.agents/skills/run-video-flow/SKILL.md`、`adapters/codex.md`、`README.md`、`docs/repository_policy.md` 与 `.github/workflows/validate.yml`。
- [skills] 将 16 个内部专业角色 Skill 从 `.agents/skills/` 迁入 `video_flow/skills/`，顶层 `.agents/skills/` 仅保留 `run-video-flow` 与 `skill-building-expert`，避免干扰 Codex 路由；`engine.skill_dir()` 保留 `.agents/skills/` 回退兼容测试夹具。

### Removed
- [legacy] 删除 12 个旧版 V8 广告 Skill（`advertising-*`、`run-ad-pipeline`、`plan-ad-assets` 等）、`config/pipeline.yaml`、旧 V8 流水线脚本、旧版文档（`docs/legacy-*`、`PIPELINE_FLOW.md`、`adapters/deepseek-harness.md` 等）、`examples/minimal_run`、`schemas/`、`checks/`、`inputs/` 与旧版回归测试 `tests/test_pipeline_hardening.py`。

### Compatibility
- 原 `--mode production`（仅导入 + `strict` 全审）、`--mode text`、`--mode legacy-media` 与既有的 `bind`/`submit`/`verify-package` 契约保持 100% 向后兼容。

## 2026-10-25 - v0.2 导入与返修验收补齐

状态：离线核心已验证，完整制作验收待完成。发布备注与未完成清单见[更新状态说明](docs/v02-release-status.md)。

- 导入剧本原文同时进入作者和独立评审任务，源文件篡改会被派发检查与audit拒绝。
- 新增只读impact命令，按reference_key预览相关板图与V片段；回归确认局部重做后仍可审计和重新导出，旧包可独立验证。
- 不支持原生声音的模式将声音计划交到参考映射TXT，受控素材名称先解析再导出。
- status增加v0.2 ready_items，便于首次派发时取得准确媒体项名称。
- 全套116项离线测试通过；合成F01样例18阶段、29任务、10张测试图、4份片段提示词，审计clean。真实视觉和双宿主创作验收尚未运行。
- README、Codex与DeepSeek适配说明更新；检测到DeepSeek安装版本不等于运行兼容性已经通过。

## 2026-10-25 - Video Flow 0.2 制作层（生产计划、V 片段提示词、平台配置、交付校验）

### Added
- [contracts] 0.2 制作契约（`docs/contracts-v02.md`，正式 Schema 在 `video_flow/schemas/v02/`）：经 `init --production-config` 显式启用（必须同时 --media），未启用时维持 0.1 契约，旧 run 不原地升级；候选须带 `schema_version: 0.2.0`，story/storyboard 改用整数 `duration_ms`（brief 保留秒、精确换算核对，禁止双时间源）。
- [engine] 新模块：`production_plan`（segments/boards 计划，items 为 segments 逐项镜像）、`prompts`（`{{ref:reference_key}}` 素材绑定渲染）、`media`、`profiles`/`registry`（provider 与平台配置，`config/providers/`、`config/platforms/`，`user_supplied` 标注未经实际账号核实的平台参数）、`delivery`/`delivery_validation`（交付与 `verify-package` 包校验）、`imports`（`import-media`/`import-input`）、`dependency_index`、`production_runtime`。
- [workflow] 新增 production_plan / production_plan_review 阶段（`production_only`，随生产配置启用）；asset_media 扇出扩展 prop 类别（新技能 prop-visual-design）与 production.media_requirements 联动。
- [media] 图片按 reference_key 身份/状态/视图派发，返修递增 revision、不覆盖已接受旧图；候选须为可解码 PNG 且尺寸/哈希合任务，视觉一致性仍以独立看图评审为准。
- [video] 视频提示词从逐镜改为逐 V 片段：任务包携带 segment 计划与 references 绑定，timeline 逐项复制计划时间，素材引用一律 `{{ref:...}}`，平台语法由程序渲染，不手写 @ 序号。
- [cli] `validate`、`verify-package`、`import-media`、`import-input`；`package` 接入交付校验。
- [skills] 新增 production-plan 与 prop-visual-design（draft）；production-review、video-shot-prompts、基础规范/生产方法同步 v0.2 语义。
- [tests] 新增 6 个 v0.2 测试文件（契约、流水线、production_plan、prompts、交付、故障恢复），全套 113 个测试。
- [deps] requirements 增加 Pillow==10.4.0（PNG 解码校验）。

### Reason
- 0.1 交付止于逐镜文本与参考图；0.2 把「图片资产状态化 → 生产计划（V 片段/多格板）→ 素材绑定提示词 → 交付校验」接成可执行链路，为接入真实图片/视频平台做准备。

### Compatibility
- 0.1 契约与旧 run 完全兼容（不启用 --production-config 即不加载 0.2 层）；`user_supplied` 平台参数与 `test_only` 标签不得当作已核实账号能力；合成端到端测试不代替真实创作质量。

## 2026-10-25 - 吸收「广告创意总监」进 script-ad

### Changed
- [skill] script-ad 升级 0.2.0：吸收 skill_backup_repo 新增的「广告创意总监」1.0.0（commit a8ef98a，36 条路由评估用例）——执行第 3 步新增「机制预选」：先按八机制路由表（大创意/记忆/泰式/情感/幽默/病毒/品牌资产/直效）诊断主目标与起效机制，选择依据写入候选 strategy；约束优先于机制偏好。方法论全文存 references/creative-director/。
- [status] 各视频技能的源仓库快照核对：a8ef98a 相对 59abbc32 仅新增广告创意总监，已接入的 5 个视频技能无版本变化，无需刷新。

### Reason
- 用户的 skill 仓库是其自建专业方法层；script-ad 原缺显式的创意机制选择步骤（此前机制隐含在路线生成里），路由表 + 边界组合 + 评估用例补齐该层。

### Compatibility
- 不改变 story 候选契约与阶段结构；strategy 为既有附加字段。源技能为 draft（作者桌面自测，独立盲测待验证），下次广告路线试跑后据实登记。

## 2026-10-24 - 流程遵守保障（协议入口、事件哈希链、audit 取证）

### Added
- [engine] 事件哈希链：每条事件携带 seq/prev/digest，任何对已持久化历史的改动或重排都会在后续任意命令的 integrity 校验中断链；链化之前创建的旧 run 按 legacy 前缀处理。
- [engine] bind 升级为 run 级角色隔离：评审 Agent 不得与全 run 任何作者同 ID，作者 ID 也不得已担任过评审（原仅校验当前目标，现覆盖扇出全体）。
- [engine] `audit RUN` 取证命令：标准/产物/媒体文件哈希、回执绑定与完整性、按任务类型契约重放（含 review_check 与媒体文件哈希）、工作目录卫生（只允许 candidate+receipt）、全 run 作者/评审交叉比对；输出 clean/violations 清单。
- [engine] `protocol` 命令：一页强制协调协议（步骤+禁项），AGENTS/adapters/README 指向它作为接入入口。
- [tests] 链篡改检测、audit 先 clean 后抓两类伪造（夹带文件、事后改评审为作者）、protocol 内容，共 50 个。

### Reason
- 实践中接入的 Agent 不一定自觉遵守协调协议；机械检查此前只保证「做对时能通过」，缺「违规事后必被发现」与「入口即告知义务」。验收级边界不变：全权限 Agent 仍可篡改本地文件，audit 让篡改可检测，强阻止需宿主隔离。

### Compatibility
- 旧 run（未链化事件）audit 按 legacy 处理可正常通过；新 run 全链化。bind 角色隔离对真实 run 无影响（三次 run 的 12+14+26 个绑定全部通过重验）。

## 2026-10-24 - 输入最小化审计修复

### Changed
- [engine] 资产扇出切片改为完整条目记录：invariant_features/continuity_rules 等锚点字段随任务包下发（此前只发 description，角色参考图丢失外观锚点——跨图一致性缺陷的制度性原因之一）。
- [engine] video_prompts 按镜切片：任务包只带本镜完整记录 + edit_sound 单条 + 本镜所在板单条（此前设计会携带 edit_sound 全量约 34KB 与板图清单全量约 10KB，18 倍冗余且有跨镜串味风险）；per_shot 队列携带完整镜头字段。
- [workflow] style 创作者包去除 route（仅 story 保留出处、story_review 保留 route_fit 判分依据）。
- [contracts] 新增「输入最小化政策」段：切片与 input_refs 全量哈希的分工、brief 在媒体包的有意保留、修订轮只带评审。
- [tests] 新增 route 裁剪断言、切片全字段断言、per-shot 切片断言，共 47 个。

### Reason
- 核心原则核查：每个子 Agent 的输入必须必要且最小。少给（丢锚点）压制能力，多给（兄弟镜头）污染上下文。

### Compatibility
- 任务包 inputs 语义不变（切片）；input_refs 仍为全量哈希，回执与审计不受影响。旧 run 锁定快照不受影响。

## 2026-10-24 - 引入外部专业知识包与逐镜视频提示词阶段

### Added
- [skill] 自 skill_backup_repo（commit 59abbc32，出处与 draft 状态记于各 package.json provenance）引入 4 个方法知识包：character-visual-design / scene-visual-design / storyboard-panel-prompts / video-shot-prompts（各约 1.0–1.2 万字，含基础规范/生产方法/专家来源/案例验收）。
- [skill] art-direction 升级 0.2.0：吸收「视频视觉开发总监」方法论（references/ 与 evaluation/），保留本仓库 style 输出契约，新增跨轴次序自查强制条款（两次试用教训）。
- [engine] 扇出分派 `skill_by_kind`：媒体项任务包按条目类别锁定对应专业知识包（character/scene/board），skill 快照与哈希校验照常；新增 per_shot 模式与文本型扇出项（video_prompt/fanout_set 契约与校验）。
- [workflow] `--media` run 新增 video_prompts（逐镜视频提示词，依赖板图评审与声画评审）及其独立评审。
- [scripts] validate_pipeline_contract 孤儿扫描纳入 fanout.skill_by_kind。
- [tests] 新增 skill_by_kind 路由与逐镜文本扇出测试，共 46 个。

### Reason
- 本仓库生成类技能只有协议壳（约 500 字），提示词方法论薄弱；外部知识包与流水线契约互补（知识包负责"怎么写提示词"，generate-media 负责协议与工具调用），并补上缺失的视频提示词阶段。

### Compatibility
- 文本 run（无 --media）行为不变；旧 run 锁定快照不受影响。外部知识包为 draft（原仓库未做独立前向测试），下次媒体 run 试跑后据实登记评估状态。

## 2026-10-24 - 媒体扇出层全链路真实试用

### Changed
- [trial] `--media` run 端到端：文本 10 阶段 + asset_media 4 项 + board_media 5 板 + 两份媒体评审全部 accepted，交付包含 9 张 SHA256 绑定的参考图（delivery_level: preproduction_text_and_reference_media）。记录见 `docs/development-status.md`。
- [trial] 单项修订回环首次真实触发：首轮板图评审（真实目检）判 revise（P1：肢体接触违背锁定、道具空间漂移），引擎只重开被点名三板、兄弟板保留；修订版复审 pass。
- [skill] generate-media 升级 `initial_real_trial_passed`（9 项生成 + 3 项修订重生成，一任务一图零违例）。实测缺陷模式登记：双人接触动作的肢体粘连、跨板道具位置/形制漂移。

### Compatibility
- 无代码变更；run 与包在仓库外。

## 2026-10-24 - 媒体扇出层（逐项子 Agent 生成）

### Added
- [engine] 扇出阶段：`init --media` 启用 asset_media（按 assets 的 character/space 项）与 board_media（按 storyboard 场板分组）；`dispatch RUN STAGE ITEM` 单项任务包只含该项切片与全局约束（最小必要输入）；单项 submit 校验图片哈希并登记，全部完成后汇总为 media 清单产物；review revise 只重开被点名 item；`invalidate --item` 单项重生成；bind 对扇出目标校验评审员与全部作者隔离。
- [contracts] 新增 `media_item`（item/file/sha256/prompt）与 `media` 汇总清单校验；review 覆盖集合兼容 media 清单的 item 键。
- [skill] 新增 `generate-media`：单项图像生成协议（一任务一图、派生提示词、调用宿主 toapis 工具、候选与回执、修订轮规则），baseline。
- [cli] `init --media`、`dispatch` 位置参数 item、`invalidate --item`；status 对扇出阶段输出 items_pending/items_done。
- [workflow] media_profile（gpt-image-2.5-flare-vip/low/png）与四个媒体阶段（含人工门禁评审）；文本 run 默认不含媒体阶段，行为不变。
- [tests] 新增 6 个媒体扇出测试（profile 选择、最小任务包、汇总与打包哈希、坏哈希拒绝、revise 单项重开、单项 invalidate），共 44 个。

### Reason
- 核心要求：即时生成（资产图/分镜板图）必须由全新上下文子 Agent 承担，输入最小且必要；修改也按生成单元走子 Agent，不混入主上下文。旧 V8 的单任务分发器模式迁移到新协议（任务包/bind/回执/哈希）。

### Compatibility
- 默认 `init`（无 --media）的 run 与 V1 行为完全一致；package 对含媒体 run 附加图片文件哈希并将交付等级标为 preproduction_text_and_reference_media。

## 2026-10-24 - 首次真实媒体生成

### Changed
- [media] 通过宿主 toapis-image-gen skill（ToAPIs gpt-image-2.5-flare-vip，low 质量、像素尺寸）为 shortfilm-demo run 生成首批三张资产参考图（父亲/女儿/店堂），存于 run 目录 media/，提示词从已打包 assets.json 逐字派生、一任务一图。记录见 `docs/development-status.md`。

### Reason
- 媒体生成通道首次真实打通（提交→轮询→下载→机械校验），为后续把媒体阶段接入 workflow 与 manifest 体系提供实测依据。

### Compatibility
- 不改变 workflow、引擎与 schema；V1 交付等级仍为 preproduction_text；API 密钥存宿主 skill 目录，不进 git。

## 2026-10-24 - Video Flow 0.1 shortfilm 路线真实试用

### Changed
- [trial] 完成第二次真实子 Agent 端到端试用（shortfilm-brief《最后一盏灯》，shortfilm/art 路线，90 秒无对白）：12 任务、12 个全新上下文子 Agent、10 阶段全部 accepted 并 package（含 style revise→修订→复审回环）。记录见 `docs/development-status.md`。
- [status] 7 个两次执行的 Skill 升级为 `behavioral_evaluation: 2_real_trials_passed`；script-shortfilm 首次执行记 `initial_real_trial_passed`。
- [trial-fix-verified] 首次试用的两条改进在本轮全部见效：工作者脚本复制哈希（0 次手抄拦截）、按标量类型写必填字段（0 次类型拦截）。

### Reason
- script-shortfilm 路线此前从未真实执行；两次 run 的 revise 均为 art-direction 跨轴声画次序矛盾，已登记为该技能最需加固的自检环节。

### Compatibility
- 不改变阶段结构、schema、引擎与审批动作；已完成 run 的锁定快照不受影响。

## 2026-10-24 - Video Flow 0.1 首次真实试用

### Changed
- [trial] 完成 Video Flow 0.1 首次真实子 Agent 端到端试用（coffee-brief，advertising/realism 路线，automatic 模式）：12 任务、12 个全新上下文子 Agent、10 阶段全部 accepted 并 package；含一次 style revise→修订→复审回环。记录见 `docs/development-status.md`。
- [status] 更新 8 个已试 Skill 的 package.json（behavioral_evaluation=initial_real_trial_passed，附 last_trial），为 script-ad/script-shortfilm/storyboard-direction 补建 package.json 使 README 的状态登记声明成立；script-shortfilm 保持 pending。
- [docs] `docs/contracts.md` 补字段类型说明：除 shot_ids（字符串数组）与 duration_seconds（正数）外必填字段均为非空字符串——试用中 asset-planning 曾把 continuity_rules 写成结构化对象被门禁拦截。
- [skill] 补齐 storyboard-direction 声明但缺失的机械层：新增 evaluation/ 两份合成输入与两份分镜样例（coffee 8 镜 30s、silent 10 镜 60s）、schemas/storyboard-artifact.schema.json、scripts/validate_package.py（对接 contracts.py，六类故障注入全部被拒），修复 `audit_video_skills.py` 报告的 5 处断链；evaluation/README 验证状态改为与实际一致。

### Reason
- 试用暴露两类真实缺陷：工作者手抄哈希两次错 1 字符（门禁均拦截）、契约文档未钉死标量类型导致结构化误写；均属文档/协议层可消除的摩擦。

### Compatibility
- 不改变阶段结构、schema、引擎与审批动作；已完成 run 的锁定快照不受影响。
- 单元测试、doctor、validate_pipeline_contract、check_document_references 全部通过。

## 2026-08-07 - v8.6

### Changed
- [docs] 删除 5 个零引用孤岛文档：`docs/audio_reference_protocol.md`（无音频 stage）、`docs/portable_skill_spec.md`、`docs/asset_reference_rules.md`、`docs/character_three_view_protocol.md`、`docs/video_prompt_loop_protocol.md`。
- [docs] 合并 `docs/quality_gate_matrix.md`（P0/P1 阻塞等级表）和 `docs/phase_state_machine.md`（状态机表）进 `docs/flow.md`，删除原文件。
- [docs] 删除 `docs/storyboard_loop_protocol.md`（标题与文件名不一致、残留 V6 废弃路径、内容与 SKILL 重叠）。
- [docs] `docs/iteration_protocol.md` 阶段列表改为指向 `config/pipeline.yaml`，不再重复维护 11 阶段清单；更新状态机引用从 `phase_state_machine.md` 改为 `flow.md`。

### Reason
- 5 个文档零外部引用，内容已被 SKILL 或流程文档吸收；quality_gate_matrix 与 phase_state_machine 内容独有但薄，并入 flow.md 后消除多份维护；storyboard_loop_protocol 带历史包袱且标题不一致；iteration_protocol 的阶段列表与 config/pipeline.yaml 三处重复维护。

### Compatibility
- 纯文档清理，不改变脚本、schema、阶段结构或审批动作。

## 2026-08-07 - v8.5

### Changed
- [refactor] 抽取 `scripts/manifest_io.py` 公共 helper（`read_json`/`write_json`/`resolve_aspect_ratio`），消除三个 `build_*` 脚本中逐字重复的 JSON 读写和画幅解析代码。
- [refactor] 合并 `scripts/import_generated_media.py` 与 `scripts/register_storyboard_result.py` 为统一的 `scripts/register_media_result.py --kind asset|storyboard`，消除两个导入器 8 步逐行同构的重复代码。
- [skill] 同步更新 `fulfill-image-generation/SKILL.md` 和 `execute_storyboard_image_queue.py` 的登记命令引用。
- [tests] 更新 3 处测试引用至新统一入口。

### Reason
- 三个 build 脚本各自内联了相同的 JSON 读写和画幅解析；两个媒体导入器 8 步逻辑逐行同构，仅 id 字段名/路径/stage 可参数化。合并后消除真实重复，不改变运行时行为。

### Compatibility
- 不改变 manifest 文件格式、schema、阶段结构或审批动作。
- `register_image_result.py` 保留为队列调度层，内部改为调用 `register_media_result.py --kind asset`。
- schema 合并不做：合并两个 media manifest schema 需改 manifest 文件格式+十几处引用，省的只是一个 20 行 schema 文件，投入产出比不成立。

## 2026-08-07 - v8.4

### Changed
- [repo] 退役 V6/V7 迁移链路：删除 `scripts/migrate_run_v6_to_v7.py`、`scripts/migrate_run_v7_to_v8.py`、`docs/migrations/v6-to-v7.md`、`docs/migrations/v7-to-v8.md` 及 `docs/migrations/` 目录；删除 `tests/test_pipeline_hardening.py` 中两个迁移测试用例；`README.md` 的"旧 Run 迁移"改为"已退役"说明；`CHANGELOG.md` 历史条目中的迁移脚本引用加"已废弃"注记。

### Reason
- 用户确认不再支持 V6/V7 老版本用户迁入；仓库内 example/template 已全部 V8，迁移脚本仅服务历史遗留 run，属纯历史包袱。

### Compatibility
- 不影响 V8 流水线；测试从 23 降至 21（迁移用例已删）。

## 2026-08-07 - v8.3

### Changed
- [docs] 修正三处文档里已被 `--level` 取代的旧 `--phase` 校验命令,统一为推荐的 `--level structure|draft|production|delivery`:`docs/quality_gate_hardening_protocol.md`(8 条逐 phase 命令)、`docs/repository_policy.md`、`docs/storyboard_loop_protocol.md`。
- [skill] 修复 `fulfill-image-generation/SKILL.md` 资产图循环的断链:补上前置步骤 `python scripts/build_image_queue.py RUN_DIR`,使"建队列 → 逐个执行"完整衔接,不再直接 execute 一个可能尚未生成的队列。
- [docs] 消除 `docs/flow.md` 与 `PIPELINE_FLOW.md` 的重复:创意审查回环、V8 视频生成规则、画幅默认值等统一由 `PIPELINE_FLOW.md` 维护,`docs/flow.md` 只保留阶段-产物-Gate 契约表并指向前者,去除双份派生文档。
- [docs] 为 `CHANGELOG.md` 历史条目中已失效的引用(`--phase all`、已删除的 `validate_seedance_video_prompts.py`)加 HTML 注释标注"已废弃",保留历史原貌的同时避免被当作可执行示例复制。

### Reason
- `--phase` 逐子命令虽仍可运行,但与 README/AGENTS 定的唯一推荐接口 `--level` 不一致,易误导;`fulfill-image-generation` 资产循环缺 `build_image_queue.py` 前置,存在"队列从未生成"的执行断链;`docs/flow.md` 与 `PIPELINE_FLOW.md` 内容高度重叠,属典型冗余文档,双份维护易失步。

### Compatibility
- 纯文档与说明修正,不改变脚本行为、阶段结构、schema 与审批;旧 Run 无需迁移。

## 2026-08-07 - v8.2

### Changed
- [skill] 重写 `.agents/skills/fulfill-image-generation/SKILL.md`：新增"单任务生成协议（强制）"，把资产图和分镜板图都固化为"队列逐个取任务 → 一任务一张图 → 立即登记 → 再取下一个"的循环，并新增"硬规则：禁止合并生成"与"允许的板内/图内多画面"说明，明确区分正常的板内拼接（≤4 分镜）、角色转面多视角与违规的跨板/跨资产合并。
- [script] 新增 `scripts/execute_storyboard_image_queue.py`：为分镜板补上与资产图对称的单任务分发器，一次只返回一个未完成的 `SB###` 板及其 `prompt_path`，从源头杜绝执行方一次性面对整份 `storyboard_board_manifest.json` 而批量合图。
- [script] `scripts/execute_image_queue.py` 的 `codex_builtin` 输出新增 `expected_output: exactly_one_image` 与 `contract` 字段，把"一调用一图、禁止合并"从提示词约束升级为脚本下发的显式契约。
- [skill] 强化 `.agents/skills/generate-storyboard-prompts/SKILL.md` 与 `.agents/skills/generate-asset-prompts/SKILL.md`：新增"逐板隔离/逐资产隔离（强制）"，要求逐个 packet/资产生成独立提示词，禁止在一条提示词里描述多个 `SB###` 板或多个资产。

### Reason
- 生图环节此前缺少强制护栏：分镜板链路甚至没有单任务分发器，执行方直接面对整份 manifest，容易把所有分镜板、所有资产排版进同一张图，严重打乱生产节奏。本次通过"最小必要输入"原则——每次生图只暴露单个 `IMG-####` / `SB###` 的 `prompt_path`——从结构上根治批量合图。

### Compatibility
- 不改变阶段结构、DAG、schema 与审批动作，属纯护栏与文档加固。
- 旧 Run 无需迁移；新增脚本为可选分发器，不影响既有 `execute_image_queue.py` 流程。

### Validation
- `python scripts/validate_pipeline_contract.py`
- `python -m unittest discover -s tests -v`
- `python scripts/validate_project.py examples/minimal_run --level draft`
- `python scripts/check_document_references.py`
- `python scripts/check_repository_policy.py`

## 2026-08-03 - v8.1

### Changed
- [skill] 新增 `.agents/skills/advertising-idea-review/`（含 `SKILL.md`、`agents/openai.yaml`）与 `skills/raw_prompts/idea_review.source.md`：在 `idea_generation` 产出 `brief.md`/`story.md` 后、人工审批前自动执行八维创意审查（世界规则提取、内部逻辑、台词、人物、品牌必然性、情绪节奏、视听叙事、AI 制作优势、文化与伦理），对话中输出分级诊断报告，并把问题清单写入 `outputs/idea_review_feedback.md`。
- [process] 审查只出意见、不放行；放行永远由人工 `approve` / `reject` 决定。
- [process] `reject` 后进入修订轮：`advertising-idea-strategy` 自动读取 `outputs/idea_review_feedback.md` 逐条响应 P0/P1 问题，产出新 Artifact Revision；修订后不自动二次审查，仅在人工明确要求时重审（审查轮次 +1）。
- [process] `outputs/idea_review_feedback.md` 是流程状态文件：不进 Artifact/Approval Registry、不进最终包、不参与 `validate_project.py` 校验。
- [check] `validate_pipeline_contract.py` 的 orphan skill 白名单加入 `advertising-idea-review`（由 `run-ad-pipeline` 在审批前调用，不挂 stage executor）。
- [docs] 同步 README、`docs/flow.md`、`PIPELINE_FLOW.md`、`docs/quality_gate_matrix.md`、`docs/iteration_protocol.md`：审查回环 DAG、审批清单、产物目录、质量门矩阵。
- [tests] 新增 2 个回归测试：审查 skill 非 orphan、idea-strategy 修订模式已接线反馈文件。

### Reason
- 方案产出后缺少创意质量把关：下游 `style_bible`、分镜和全部提示词都从 `brief.md`/`story.md` 派生，逻辑断点、品牌虚假嵌入和情绪错位会被下游放大。现有审批只做非空检查，不审查创意质量。

### Compatibility
- 不改变阶段结构、不改变 `config/pipeline.yaml`、不升级 schema、不改变审批动作。
- 审查是可选项：不运行审查也可照常 `approve` 放行。
- 旧 Run 无需迁移。

### Validation
- `python scripts/validate_pipeline_contract.py`
- `python -m unittest discover -s tests -v`
- `python scripts/validate_project.py examples/minimal_run --level draft`
- `python scripts/check_document_references.py`
- `python scripts/check_repository_policy.py`

## 2026-08-03 - v8.0

### Changed
- [duration] `V###` 视频生成单元统一限制为 4–30 秒，PipelineSpec、Schema、Skill 和校验器共享相同边界。
- [aspect] 视频画幅未声明时默认 `16:9`，并写入分镜包、Video Prompt Manifest、提示词和最终生产包。
- [references] 视频模型参考缩减为分镜板、人物和广告商品；删除 `scene_assets`/`prop_assets`，新增 `product_assets`。
- [storyboard] 场景、构图、装饰、静态特效和广告文字全部在分镜板阶段固定。
- [text] `storyboard.json` 新增结构化 `advertising_text`；Board 审批要求逐字匹配并确认无额外文字，禁止后期补字回退。
- [assets] Prop 新增 `business_role`，只有 `advertised_product` 可以进入视频参考。
- [migration] 新增 V7→V8 dry-run/apply 迁移脚本和 `.v7.bak` 备份。
- [tests] 新增长度边界、默认画幅、场景污染、商品白名单、文字传播/审批和 V8 迁移回归测试。

### Compatibility
- V7 Run 必须执行 `migrate_run_v7_to_v8.py`；旧分镜、Board、Video Prompt 和最终包需要按 V8 语义复核或重建。 <!-- 已废弃：迁移脚本已移除，不再支持 V6/V7 迁入；本行为历史记录。 -->
- `video_prompt_manifest.json` 升级到 2.0，不再接受 `scene_assets` 和 `prop_assets`。

## 2026-08-01 - v7.0

### Changed
- [contracts] 将资产计划、资产媒体、Board 计划和 Board 媒体拆成不可变 Manifest，后续阶段不再写回上游计划。
- [approval] 所有媒体通过真实 Artifact Revision 审批；production 和打包会重新验证文件哈希与 Approval Registry。
- [pipeline] 每个阶段声明至少一个可追踪输出，checkpoint 阶段结构由 PipelineSpec 动态生成。
- [task] Stage Task 记录真实 Skill 路径、输入/输出 revision，并与 checkpoint 状态同步和幂等复用。
- [skills] 正式能力统一迁移到 `.agents/skills/<name>/SKILL.md`，删除旧式孤立 Skill 包装层。
- [cleanup] 删除旧 `video_prompts.json` Schema、示例和验证器，保留唯一 `video_prompt_manifest.json` 合同。
- [migration] 新增 V6→V7 dry-run/apply 迁移脚本和备份报告。
- [tests] 新增完整 Production/Delivery、媒体篡改、Board 重建、Task 同步和迁移回归测试。

### Compatibility
- V6 run 不再被运行时静默改写；必须先运行 `migrate_run_v6_to_v7.py`。 <!-- 已废弃：迁移脚本已移除，不再支持 V6/V7 迁入；本行为历史记录。 -->
- V7 最终包必须重新生成，不能复用 V6 package manifest。

### Validation
- `python scripts/validate_pipeline_contract.py`
- `python -m unittest discover -s tests -v`
- `python scripts/validate_project.py examples/minimal_run --level draft`

## 2026-08-01 - v6.0

### Changed
- [process] `config/pipeline.yaml` 成为阶段、依赖、executor、审批、skip 和产物的唯一事实源；运行时改为显式 DAG。
- [process] 恢复分镜审批；新增 hash 绑定的 Artifact Revision 与 Approval Registry。
- [process] 图片执行支持 `skipped` 草稿路径，但 production 禁止 `skip_effect=draft_only`。
- [outputs] 新增 `storyboard_board_manifest.json` 和 `video_prompt_manifest.json`，固定 V/SB/S 关系。
- [script] 新增 Pipeline Engine、确定性 Board/Video Manifest builder、媒体登记与审批工具。
- [script] 最终打包只消费 manifest，按视频携带正确 prompt/board/assets，并输出版本化 package 与完整 hash 清单。
- [validation] 改用标准 JSON Schema；校验分为 structure/draft/production/delivery；弃用并阻断歧义的 `--phase all`。
- [security] 模型或 manifest 提供的路径必须受限于 run 目录；资产图片使用稳定 asset_id 文件名。
- [ci] 修复 `.agents/skills/` 解析，安装锁定依赖并运行回归测试。

### Compatibility
- v4/v5 checkpoint 会在保存时升级到 PipelineSpec 版本，但旧项目需要生成 Board/Video Manifest 后才能通过 draft。
- `delivery_manifest.json` 不再是有效最终契约；统一使用 `final_package_manifest.json`。
- 自动生图被跳过的项目只能通过 draft，不能通过 production/delivery。

### Validation
- `python scripts/validate_pipeline_contract.py`
- `python -m unittest discover -s tests -v`
- `python scripts/validate_project.py examples/minimal_run --level draft`

## 2026-07-31 - v5.0

### Changed
- [skill] 视频提示词升级至 v5.0：新增全局设定公式（基础环境/视觉风格/镜头语言/主体造型/表演核心/禁止项）、时间戳分镜控制、动态禁止项触发表、7 维主体定义公式。
- [skill] 视频提示词输出结构改为三段：`素材：` / `提示词：` / `约束：`（替换旧的 `【自检通过项】/【资产声明区】/【中文视频提示词】`）。
- [skill] 新增单镜头/多镜头/时间戳分镜三种写作规则，按叙事复杂度和时长自动选择结构。
- [skill] 新增具象化转译规则（情绪→微表情、氛围→光影声音、事件→动作分解、关系→空间距离）。
- [skill] 内部自检项从 10 项扩展到 14 项。

## 2026-07-31 - v4.0

### Changed
- [process] 流程从 14 阶段（含 3 个 review）精简为 11 阶段：移除 storyboard_sequence_review、generated_asset_review、storyboard_visual_review。
- [process] 新增 video_segment_planner 阶段（在分镜板提示词之前），镜头合并逻辑上移至此阶段。
- [process] frame_role 在 video_segment_plan.json 中分配，不再在分镜板提示词或视频提示词中重新分配。
- [outputs] 分镜板提示词从单文件 `storyboard_prompts.md` 改为按 board_id 分文件 `outputs/storyboard_boards/SB###.md`（每板 ≤ 4 镜）。
- [outputs] 视频提示词从单文件 `video_prompts.md` 改为按 video_id 分文件 `outputs/video_prompts/V###.md`。
- [outputs] 人物资产图从 2x2 身份四宫格改为 21:9 转面参考图。
- [schema] 镜头组时长上限从 15 秒提升到 30 秒。
- [script] validate_project.py 全面重写：validate_storyboard_prompt_generation 改为校验 storyboard_boards/ 目录，validate_video_prompts 改为校验 video_prompts/ 目录，video_segment_plan 从可选改为强制。
- [script] 删除 validate_seedance_video_prompts.py（功能已合并到 validate_project.py）。
- [script] 删除 build_video_segment_candidates.py、migrate_checkpoint.py、build_storyboard_board_input.py（死代码）。
- [schema] 删除 7 个无引用的 schema（storyboard_sequence_review、storyboard_visual_review、continuity_report、generated_media_review、image_result_manifest、shot_result_manifest、voice_reference_manifest、generated_asset_review）。
- [templates] 删除全部 5 个 v3.0 模板文件。
- [skills] 删除 3 个 review skill 目录 + 根文件、storyboard_static_frame_variant.source.md、build_image_queue.md（死文件）。
- [docs] 删除 4 个过时文档（gap_audit、generated_media_review_protocol、generation_mode_protocol、storyboard_sequence_review_protocol）。
- [docs] 11 个文档批量更新 v4.0 路径和概念。
- [config] pipeline_runtime.py schema_version 从 "3.1" 更新为 "4.0"，移除 reviews/ 目录检查。
- [repo] .gitignore 删除 v3.0 编号路径忽略规则。

### Reason
- v3.0 流程中分镜板提示词阶段缺少镜头组规划前置，导致用户跑流程时跳过分镜板提示词直接进入视频提示词。
- review 阶段在实际广告生产中不必要，增加流程复杂度。
- 单文件输出难以管理多镜头组场景。

### Compatibility
- 旧 v3.0 产出的 `storyboard_prompts.md` 和 `video_prompts.md` 需迁移为目录结构。
- 旧 checkpoint.json 的 phase_order 需更新为 11 阶段。

### Validation
- `python scripts/validate_project.py examples/minimal_run --phase all` 全部通过。 <!-- 已废弃：`--phase all` 现会主动报错，请改用 `--level draft`；本行为历史记录，保留原貌。 -->

## 2026-07-10 - v1.0.4

### Changed
- [script] 加强 `scripts/validate_project.py`：支持 `exclusiveMinimum`，补充空/未知/重复 `source_shots` 防御，校验视频段时长必须等于 source shots 总和，并区分单镜头与合并策略。
- [script] 重写 `scripts/validate_seedance_video_prompts.py`，从旧 `outputs/05_video_prompts/shots/SHOT_XXX.md` 路径改为校验当前扁平产物 `outputs/video_prompts.md` 与 `outputs/video_prompts.json`。 <!-- 已废弃：该脚本后续已删除，视频提示词校验并入 validate_project.py 的 validate_video_prompts；本行为历史记录。 -->
- [schema] `storyboard.schema.json` 将 `duration_seconds` 收紧为 `>0` 且 `<=15`。
- [schema] `asset_manifest.schema.json` 将 `generation_required` 收紧为 boolean，避免字符串 `"true"` 造成假通过。
- [schema] 删除未被当前主流程使用且与 Skill 契约冲突的 `art_direction.schema.json` 和旧 `shot_video_prompt.schema.json`。
- [ci] GitHub Actions 同时编译两个校验器，并对 `examples/minimal_run` 执行主流程和视频提示词专项校验。
- [docs] 清理 README、质量门、迭代协议、一致性清单、仓库策略、资产引用规则和旧 loop 协议中的旧目录、旧 ID、旧阶段残留。
- [example] 对齐 `examples/minimal_run/checkpoint.json` 与 `checkpoint.template.json` 的结构。
- [repo] `.gitignore` 增加当前扁平 `outputs/*` 忽略规则。

### Reason
- 旧 13 阶段流程、`SHOT_XXX` 命名、`CHAR/ENV/PROP` 抽象 ID、旧 numbered outputs 目录和未实现的 final 阶段与当前 7 阶段扁平流程混用，容易导致维护者按旧文档生成当前校验器不认可的产物。
- 部分 schema 与校验器口径不一致，存在文件通过但内容不可生产的假通过风险。

### Compatibility
- 旧 `outputs/03_storyboard/`、`outputs/05_video_prompts/`、`SHOT_XXX` 和 `CHAR_001/ENV_001/PROP_001` 流程不再作为当前主流程维护。
- 旧项目若使用字符串形式的 `generation_required`，需要迁移为 JSON boolean。

### Validation
- CI 配置已更新为运行：`python scripts/validate_project.py examples/minimal_run --phase all` 和 `python scripts/validate_seedance_video_prompts.py examples/minimal_run`。 <!-- 已废弃：`--phase all` 现会报错、`validate_seedance_video_prompts.py` 已删除；当前 CI 见 .github/workflows；本行为历史记录。 -->

## 2026-07-04 - v1.0.3

### Changed
- [process] 简化第一阶段：`story_generation` 只输出 `outputs/story.md`，不再输出 `story.json` 或任何 story index。
- [process] 明确艺术总监先于导演出现，但只负责视觉方向；具体构图、景别、机位和镜头调度归 `storyboard_director`。
- [process] 沉淀人物状态资产规则：人物资产采用 `人物稳定名_状态`，例如 `林小满_雨夜接电话状态`。
- [process] 明确人物资产生产为一张 21:9 人物状态资产图，可在同一张图里包含特写、正面、侧面、后视图。
- [process] 简化资产提示词生成输入：使用 `story.md + style_bible.md + asset_type + asset_name + output_prompt_path`。
- [process] 增加分镜参考图规则：每个 `S###` 必须声明 `recommended_frame_role`，并判断是否引用上一分镜图片作为站位参考。
- [process] 沉淀视频分镜合并规则：合并对象是连续 `S###`，不是 `SC###`；同一 `scene_id` 内连续分镜且总时长 `<=15s` 才允许合并。
- [process] 明确视频提示词阶段必须输出 `frame_references`，说明每张分镜图在 `V###` 中承担首帧、尾帧或关键帧角色。
- [skill] 将 `image_generation_executor` 升级到 1.3.0：改为单资产图片执行契约。
- [skill] 将 `video_prompt_generator` 升级到 2.6.0：吸收最新中文视频提示词规则，新增锁定与补足、镜头可见、具象化转译、单运镜纯度和三段输出格式。
- [prompt] 更新 `skills/raw_prompts/seedance_video_prompt.source.md`。
- [script] `validate_project.py` 只校验当前生产链路。
- [schema] `video_prompt.schema.json` 只保留当前流水线视频生成计划。
- [docs] 更新 README、flow、local run 模板和质量门。
- [examples] 更新 `examples/minimal_run/`。

### Reason
- 资产提示词生成需要完整剧本上下文，否则人物、场景和道具只剩孤立名称，难以做准设定。
- 视频提示词必须把抽象情绪、氛围和事件转译为可见动作、光影、声音和空间关系，避免文学化描述。
- 强连续动作如果拆成多次生成，容易造成动作、手部、道具位置和人物姿态穿帮，因此在同场景且总时长不超过 15 秒时应优先合并。

### Validation
- 待 CI 验证：`python scripts/validate_project.py examples/minimal_run --phase all`。

## 2026-07-04 - v1.0.2

### Changed
- [ci] 新增 GitHub Actions workflow：编译 `scripts/validate_project.py`、解析 `checkpoint.template.json` 与全部 schema JSON、运行最小样例 `examples/minimal_run --phase all`。
- [examples] 新增 `examples/minimal_run/`，提供一套可跑通的最小本地 run，用作回归测试基线。
- [schema] 扩展 `schemas/video_prompt.schema.json`，要求 `video_prompts.json` 输出结构化 `V###` 计划。
- [script] `validate_project.py` 新增 `video_prompts.json` 校验。

### Reason
- 仅有 Markdown 提示词无法可靠校验 shot 覆盖、任务类型、操作对象和素材声明关系；结构化 JSON 可作为机器可验证的生产计划。

### Validation
- 已用本地最小样例跑通 `python scripts/validate_project.py examples/minimal_run --phase all`。

## 2026-07-04 - v1.0.1

### Changed
- [skill] 将 `video_prompt_generator` 升级到 2.1.0，补入早期 Seedance 视频提示词规则。

### Validation
- 已在本地构建新版 `validate_project.py` 并通过 Python 语法编译检查。

## 2026-07-04 - v1.0.0

### Changed
- [process] 将旧 13 阶段流程重构为 7 阶段即梦画布前置流程：`story_generation` → `art_direction` → `storyboard_director` → `asset_executor` → `asset_prompt_generation` → `storyboard_prompt_generator` → `video_prompt_generator`。
- [outputs] 将本地 run 输出目录改为扁平结构。
- [script] 重写 `validate_project.py`，按新扁平目录和新 schema 校验。

## 剧本先定转场，分镜与交付沿用同一决定

- 动态制作可登记剧本转场意图与相邻源镜的接点。不新增阶段，不强制花式转场。每镜仍是一张清晰首帧。
- 片段内按批准的切点生成提示词；跨生成段分别交付本镜出入动作和包根剪辑交接，复杂转场及 J/L 声桥交给后期。
- 独立复验检查镜序、切点是否只出现一次、跨段交接是否缺失或失真。保留未采用新协议的旧流程。真实生视频效果未验证。
