# Repository Policy

提交前必须运行：

```powershell
python -m video_flow doctor
python scripts/check_document_references.py
python scripts/check_repository_policy.py
python -m unittest discover -s tests -v
```

该检查阻止 `local_runs/`、根级 `outputs/`、非示例媒体文件和疑似硬编码密钥进入仓库。真实剧本、品牌素材、生成图片、音频参考、审片看板、日志和 `checkpoint.json` 只属于仓库外的本地 run（建议置于 `../video-flow-runs/`）。

## 核心边界

- 仓库只保存可复用、可迁移的框架代码、规范配置、Skill 资产与合成回归测试。
- Codex 可以在授权模式下通过 `--mode codex` 执行原生生图，但所有生成的图片与运行态都保留在仓库外的 run 目录，严禁提交进 Git。
- 最终视频生成与后期剪辑仍在外部平台（如即梦 / Seedance / 可灵 / 剪映）完成；本项目交付的是可校验的**视频创作资产包**。

## 应该提交到仓库

- `README.md`、`AGENTS.md`、`adapters/codex.md`：总览与 Codex 协调手册。
- `.agents/skills/*/SKILL.md`：对外顶层入口 Skill（`run-video-flow`、`skill-building-expert`）。
- `video_flow/`：核心状态机引擎、契约 Schema、导出器、可视化审片看板与内部角色 Skill（`video_flow/skills/`）。
- `config/`：`workflow.yaml`、`routes.yaml`、`production.codex.yaml`、`production.example.yaml` 与平台/Provider 配置。
- `skills/raw_prompts/*.source.md`：可复用源提示词素材。
- `docs/`、`tests/`、`examples/`、`scripts/`、`.github/workflows/validate.yml`。

## 不应该提交到仓库

- `checkpoint.json`、`local_runs/`、`creative_runs/`、`runs/`、真实项目 `outputs/`。
- 任何真实项目图片、音频、视频、审片 HTML、个人账号凭据、`.env` 密钥或客户私有资料。
