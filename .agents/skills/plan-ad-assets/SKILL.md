---
name: plan-ad-assets
description: Legacy advertising V8 only. Convert an approved story and storyboard into stable character, scene and key-prop plans without generating media.
---

# Plan Ad Assets

> **适用范围：** 历史广告 V8。新建 Video Flow 动态逐镜首帧项目由 `run-video-flow` 按锁定生产配置调度，不加载本页的旧 board/秒数契约。

Read `outputs/story.md`, `outputs/storyboard.json` and `outputs/style_bible.md`. Produce only `outputs/asset_manifest.json` and `outputs/shot_asset_map.json`, conforming to their schemas.

Use `references/asset-rules.md`. Do not write media paths, hashes, revisions or approval state into the asset plan. Complete the stage only after both manifests cover every storyboard shot.

Every prop must declare `business_role` as `advertised_product`, `story_prop` or `set_dressing`. Only the advertised product is eligible for an independent video-model reference; an advertised product must set `generation_required=true`. Ordinary props and set dressing are resolved into storyboard boards and must not become video references.

## 准备可用的参考面

相同道具复用同一身份，只有锁定的外形、材质或可见状态确实不同才开新状态。把信息面、背面和阅读方向的需求写入现有描述/关联；不要把普通道具擅自升级为独立视频参考。
