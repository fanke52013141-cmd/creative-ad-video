---
name: generate-video-prompts
description: Legacy advertising V8 only. Generate one Chinese video prompt per video segment from explicit board and approved media relationships.
---

# Generate Video Prompts

> **适用范围：** 历史广告 V8。新建 Video Flow 动态逐镜首帧项目由 `run-video-flow` 按锁定生产配置调度，不加载本页的旧 board/秒数契约。

Read `video_segment_plan.json` and `storyboard_board_manifest.json`. When media stages were fulfilled, consume only approved storyboard boards, character assets and assets whose `business_role` is `advertised_product`; a configured draft-only skip may omit media references. Never reference scenes, set dressing, effects, style boards or non-product props. Write `outputs/video_prompts/V###.md` using `skills/raw_prompts/seedance_video_prompt.source.md`.

Use the project aspect ratio from `checkpoint.json`; when it is absent, use the PipelineSpec default `16:9`, and state the ratio explicitly in every prompt. Treat scene, composition, decoration, static effects and advertising text as locked by the storyboard board. Describe only motion, performance, camera, timing and sound. If the board declares advertising text, require it to remain unchanged and forbid new text; never suggest post-production replacement.

After all prompts exist, run:

```text
python scripts/build_video_prompt_manifest.py RUN_DIR
```

Do not create `video_prompts.json` or infer relationships from filenames.

## 动态提示只写发生的事

对每个时间段分清动作、运镜、切换机位三件事。映射已锁定时不要重复描述静态布景；如下一镜看见屏幕是因为切过肩，不能在视频动作里擅自让角色先把手机转给观众。以已批准的既有 V8 板图和映射为准。
