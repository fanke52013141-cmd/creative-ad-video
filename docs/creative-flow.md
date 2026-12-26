# 新版 Codex 制作流程

新项目运行 init-brief --mode codex 默认启用。历史项目、直接使用 init 的工程和 --legacy-flow 保留既有协议。实际生图与独立评审由 Codex 执行，命令行只负责任务派发、校验和记录。

## 入口

在仓库根目录执行。示例不包含风格参数，剧本确认后必须先生成五张样片。

~~~powershell
$env:PYTHONUTF8='1'
python -m video_flow init-brief ../video-flow-runs/demo --title "雨后" --goal brand --form standalone --distribution vertical --duration 24 --constraint "保留原包装" --mode codex
python -m video_flow drive
~~~

| 建单参数 | 用途 |
|---|---|
| --explore-ideas | 在正式编剧前并行提出故事、视觉、主题三个方向，用户选择后只传中选方向 |
| --style-text "低饱和胶片，柔和暖光" | 提取用户视觉意图，制作一张确认样片 |
| --style-reference "D:\refs\style.png" | 可重复，允许与文字组合，默认只用于风格 |
| --style anime | 指定编剧路由的视觉类别，在没有细化文字时也作为风格输入 |
| --legacy-flow | 保留旧版逐镜任务及原有审核方式 |

没有指定风格类别时，realism 仅为编剧路由兼容值，不代表用户选择了写实。自定义配置须支持 dynamic 和 generate 或 hybrid。未授权任何付费服务。

## 剧本与风格

编剧交稿后，观众只看可见动作、对白和时间等信息，编剧评因果和删场损失，导演评表达和执行。品牌与转化项目额外使用 ABCD 广告策略评审。各角色独立打 0–4 分，每项至少 3 分且没有 P0/P1 才能通过。正式评审汇总证据，仍由用户做关键确认。AI 盲审不能代替真实消费者调研。

风格未定时，艺术总监根据实际剧本设计一个固定场景和五个差异明确的视觉方向。样片限批并行，五张均成功登记后展示 style/style_selection.html。用户明确选定后执行例如：

~~~powershell
python -m video_flow style-lock ../video-flow-runs/demo STYLE_OPTION_03
~~~

选定前可在上述命令末尾添加 --adjustments "保留主体，改用柔和的侧光" 生成调整版，须再次选择。选定后查看 style/style_board.html。所有正式媒体卡均引用已选样片和原始风格参考，不能拿风格图中人物替换主角。整体改风格需要 invalidate 重新开放 style 并复核下游。

## 四宫格与返修

同场景、连续组相同的四个原始首帧组成一个生图任务。高精度特写可在分镜标 high_detail 为 true。独立镜头、余下不足四张和返修镜头按单图执行。不同场景可以并发，同一场景等待上一组完成。上一组末镜首帧仅作视觉参考，动作按预计结束状态承接。视频生成段与生图组各自独立。

按任务卡执行 bind、prepare、finish。四格按左上、右上、左下、右下拆分，各自单独验收，原生拆分记录在 quad 子目录。拆分只保证像素位置，须目检串格、方向、角色、动作和清晰度。尺寸归一化无法恢复低分辨率细节。需要逐帧高清生成或已有本地图时，在绑定前使用 single_frame_fallback。

~~~powershell
python -m video_flow invalidate ../video-flow-runs/demo board_media --item SB002 --reason "右手持瓶，其他内容保持不变"
python -m video_flow drive
~~~

审核时打开项目根目录 index.html 查看证据和资产。被修改的格子引用旧图并独立生成新版本。修改叙事、动作或场景布局时，需要先修订上游分镜。交付时执行 drive 提供的 package 与 verify-package。平台包只含平台所需素材，内部评审和风格板保留在项目目录。
