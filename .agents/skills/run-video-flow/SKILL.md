---
name: run-video-flow
description: 当用户要求运行视频创作流程时，按Video Flow标准协调路由、独立子Agent、阶段审查和前期交付；支持广告与单篇叙事短片。
metadata:
  version: "0.1.0"
---

# Video Flow 协调

读取本项目AGENTS.md、adapters/codex.md与docs/contracts.md。用户选择本流程即授权按规定委派子Agent；未配置付费媒体生成与发布。

用户选择逐镜首帧和外部视频提示词制作包时，用 --mode production 启用动态 v0.2（默认仅导入，支持显式 --production-config）；纯文字用 --mode text；仅在明确需要旧版兼容时用 --mode legacy-media。续跑请直接查原 run 的 status，不新建、不改锁定协议。读取docs/contracts-v02.md并执行preflight。动态制作模式以毫秒分镜、逐镜独立首帧、三类资产、智能组合的V片段和动态提示词交接。production.prompt_style=dynamic时，分镜可标adaptive、independent或continuous_take，连续问答或递接动作可共享continuity_group。首帧只画起始状态，V可联合生成多个低风险同场镜，连续长镜仅限单源镜并服从配置能力。默认图片导入，import-input可在首次story派发前登记已有剧本，作者和评审都必须读取原文并保留已知事实与对白。图片导入使用import-media及真实导入身份，仍需独立目检。generate能力未注册时报告缺口，不擅自调用付费工具。

修订媒体前用impact查看消费者，按reference_key局部invalidate；旧图和旧交付包保持可追溯。所有阶段accepted后用package --format external-production导出，再verify-package。mock包仅为合成协议样例；真实图片质量和外部视频效果分别记录。

先收集需求与事实来源，按examples/video_flow的brief结构归一，未知关键字段询问；不要虚构事实。运行doctor确认能力，init创建独立run并锁定工作流与Skill快照。默认关键决策由用户批准；用户明确选择自动模式时可在init使用automatic，质量审查仍独立执行。

按status的ready节点dispatch，用全新上下文spawn指定Skill任务，仅给packet与必要规范。bind真实agent_id后告诉工作者；等待完成，检查candidate与receipt再submit。独立review使用全新Agent，不能复用作者。review要求revise时修复回环有预算；内容返工走 retry --kind rework；同一任务等待输入或工具用 --kind needs_input / tool_blocked，恢复使用 resume，不重派、不自动耗返工额度；输入版本变更按 invalidate 处理。预算耗尽报告阻塞。

awaiting_approval时展示作品及验收结果，只有用户具体决定后才approve，不把启动流程当作批准未来作品。全部accepted后package。动态V目录只保留实际引用的图片、声音和视频提示词，不输出素材映射或制作说明。交付前验证manifest每个文件大小/hash并展示文本作品与限制；不能把合成单测通过说成创作质量保证。

### 交接前做一次反向核对

1. 从交付 V 倒查本段有哪些源镜片段，每个片段是否有且仅有本次起点对应的独立首帧。正常镜一镜一图；合法拆长镜后的续段另有起态。禁止用四宫格拼图交片，不能因多镜同属一个 V 就只交首张图。
2. 抽看高风险交互的已审证据（拿手机、读试卷、换手、反打、主动展示等），并确认独立审核已覆盖全部目标；审查者未实际打开的素材不能算已看。无法读取、审核失败、或缺输入，分别报告具体对象/阻塞层；用已接受的 reference_key 查消费者，不扩大向所有任务返工。
3. 报告分开列“机械校验”“实图目检”“外部执行”。verify-package 成功只证明包内契约；导入用真实来源，mock 标为合成。外部上传标签未核实时写 pending；没看输出视频就写未验证，不生成空白截图或推断成功。制作包的授权不等于付费生成、外发素材或上线。

本版支持brand/conversion广告和standalone艺术/娱乐/公共短片，realism风格；连载、纪录片、未知风格需能力建设，返回具体缺口。开发新能力时调用skill-building-expert，研究→方法卡→编译→独立试用→发布；不要在现有run中静默替换锁定Skill。
