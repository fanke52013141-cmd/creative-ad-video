# 广告剧本输入输出契约

以锁定任务包和运行时 Schema 为准；作者不另设阶段标准。以下均为合成示例。

## 输入来源与消费者

`task_id` 来自调度任务；`objective` 来自需求中已经明确的传播目标；`audience` 来自客户研究或被标记为假设的受众描述；`facts` 来自被允许使用的证据原文及引用；`constraints` 来自需求、制作资源和渠道 profile；`input_refs` 保存上游 artifact 路径、revision 与 hash；`skill_ref` 保存已选 Skill 的版本与 hash。没有研究时只能说“暂定受众”，不能创造调查百分比。

认知广告可只让受众记住使用场景，不强加下单。公益行动写清谁做什么及适用边界；不确定面向公众还是员工时先澄清。

## 两种运行契约

先认锁定的任务版本，而不是照搬示例。v0.2 制作候选按任务填 task_id、type、schema_version 与 items；下列为五秒合成场，不含效果承诺：

```json
{
  "task_id": "synthetic-coffee-v02",
  "schema_version": "0.2.0",
  "type": "story",
  "items": [
    {
      "id": "sc01",
      "scene_goal": "顾客和观众从取杯号的吻合确认可以取杯",
      "action": "林澄在柜前自己核对杯签。店员报出十二号，她点头，拿走标着十二的杯子。",
      "location": "取餐台",
      "time": "午间",
      "characters": [
        "guest",
        "clerk"
      ],
      "duration_ms": 5000,
      "dialogue": [
        {
          "speaker_id": "clerk",
          "text": "十二号。",
          "delivery_note": "朝取餐口报号，等顾客回应"
        }
      ]
    }
  ]
}
```

这里的证据是“报号、匹配、取杯”这一条动作链，而不是人物举着手机给镜头看。若明确要求演示核验界面，需另给能解释展示对象与时机的行为；没有材料支持就不写“节省八成等候时间”。

## v0.1 秒制候选骨架（旧任务参考，不作为 v0.2 模板）

```json
{
  "task_id": "synthetic-coffee-story-r1",
  "type": "story",
  "revision": 1,
  "status": "candidate",
  "title": "先把这句说完",
  "objective": "让通勤者理解门店支持提前下单后到店取杯",
  "input_refs": [],
  "skill_ref": {"id": "script-ad", "version": "0.1.0"},
  "assumptions": [],
  "items": [
    {
      "id": "sc01",
      "scene_goal": "让观众识别被催促打断的处境",
      "location": "办公楼一层取餐台",
      "characters": ["林澄", "店员"],
      "duration_seconds": 5,
      "action": "林澄刚开口说明杯型，手机会议提醒响起。店员抬手指向已贴名字的纸杯。",
      "dialogue": [{"speaker": "林澄", "text": "我先说完这句。"}],
      "voiceover": "",
      "onscreen_text": [],
      "brand_role": "取杯流程触发动作变化",
      "evidence_refs": ["brief.fact.preorder"],
      "transition_reason": "已准备好的杯让她从等待转向确认领取",
      "production_notes": "使用虚构门店与包装，演员和店员在室内完成"
    }
  ],
  "total_duration": 5,
  "open_questions": []
}
```

旧版 duration_seconds 为有限正数，合计允许与 brief 相差半秒。dialogue 可为空，不能用“自行发挥”隐去关键台词。action 写谁做什么、结果如何；brand_role 与 evidence_refs 分别交代品牌作用和事实来源。

## 可选补充与权限

可按任务附 `strategy`、`logline`、`characters`、`claim_map`、`cta`、`alternatives`，但不得把这些补充当成分场的替代品。`claim_map` 建议逐条记录主张、出现的 item、证据与表述边界。情绪承诺如“放心”仍可能暗示安全或效果，应检查上下文；没有写数字并不意味着没有主张。

receipt 必填 `task_id`、`agent_id`、`skill_sha256`、`input_hashes`、`output_sha256`，并可记录产物路径、执行的检查和未执行的检查。它表达“我交付了什么、我检查了什么”，不能表达独立评审已通过。作者不能填写 `approved_by`、不能复制用户的签名、不能创建 review 产物或更新 approval registry。若任务包要求的 receipt 路径与本例不同，服从任务包。

## 失败返回

`needs_input` 说明阻塞字段、为何影响剧本和最小所需资料，例如缺少实际领取方式会导致片尾动作不可兑现。允许同时提交明确标为 exploratory 的路线建议，但不能把未知领取方式写进正式 candidate。事实冲突时引用两个来源位置并请求主代理裁定；时长冲突时给出删减方案。所有失败都要保留任务编号，便于调度继续，不应只说“资料不够”。
