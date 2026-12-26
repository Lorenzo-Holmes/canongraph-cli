# CanonGraph v0 语义规范

状态：草案
规范版本：`canongraph/v0`

## 1. 范围

CanonGraph 把可读的 YAML、JSON 与 Markdown 资料编译为分支感知、证据可追溯、可重复生成的故事 Canon 图谱。v0 规定作者数据的共同语义；CLI、HTML 报告和 SQLite 索引都是该语义的实现，不是真值来源。

本规范明确区分四个维度：

1. **连续性作用域**：事实属于哪个共享或分叉片段；
2. **故事时间**：事件在虚构世界中的先后与有效区间；
3. **叙述位置**：事实在哪份资料、哪一行被讲述；
4. **资料修订**：本次构建读取的确切文件内容及其哈希。

## 2. 确定性与规范输入

- `canon/` 下的作者文件与被 `SourceDefinition.path` 引用的资料是规范输入。
- 编译器按规范化相对路径稳定排序，再合并各文件的顶层列表。
- 稳定 ID 区分大小写；同类对象不得重复 ID。
- 规范化 IR 使用确定性的字段与列表排序。相同输入、配置、编译器版本和规则版本必须产生相同构建哈希。
- `.canongraph/`、`build/`、SQLite、HTML 和 SARIF 均为可删除、可重建的派生产物。
- JSON Schema 2020-12 公共契约位于 `schemas/canongraph-v0.schema.json`；分文件契约位于同目录的 `*.schema.json`。

## 3. 共享片段与世界线路线

### 3.1 ContinuitySegment

`SegmentDefinition` 表示一段连续性历史，而不是完整世界线。根片段没有 `parent`；子片段通过 `parent` 连接到前驱：

- `edge: continues`：延续父片段；
- `edge: forks`：从父片段分叉；
- `boundary_event`：分叉或延续发生处的事件 ID。

v0 要求片段图无环。`forks` 子片段必须在语义上拥有单一父片段；多前驱合流留待后续规范。

### 3.2 WorldlineRoute

`WorldlineDefinition.route` 是从共享历史到专属历史的有序片段列表。若路线为 `[seg.common, seg.prime]`，则 `seg.common` 中的事件和 Claim 对 `prime` 可见，兄弟片段 `seg.echo` 中的数据不可见。

项目必须至少定义一条世界线，且每个片段必须被至少一条完整路线覆盖；否则该片段中的连续性规则没有可判定的世界线上下文，编译应失败。

分叉前的事实只记录一次。普通角色在分叉后继续使用同一实体 ID；只有平行宇宙中独立存在的对应体才使用不同 ID，并显式建立对应关系。

引用某事件或带类型值时，引用目标必须对当前片段所在路线可见。跨兄弟片段引用属于分支泄漏，不因名称相同而自动合法化。

## 4. 实体、事件与 Claim

### 4.1 Entity

实体只承载稳定身份：`id`、`kind`、规范名称、别名与说明。人物生死、位置、阵营、持有物状态等会变化的属性不得直接塞入实体，而应建模为 Claim。

别名可以带 `segment` 与有效时间。名称和别名经过 Unicode 规范化及实现定义的大小写折叠后若指向多个可见实体，编译器应报告歧义，但不得自动合并实体。

### 4.2 Event

事件是在一个连续性片段中发生的实例。事件可以拥有故事时间、地点、参与者、使用的物品、引用的事件和证据。相似事件若分别发生在两个分支，使用两个事件 ID；展示层可以另行把它们分组。

### 4.3 Claim

Claim 是图谱中的正式陈述，最小结构是：

```yaml
id: claim.prime.lin-dead
subject: character.lin-ya
predicate: life_status
value: dead
segment: seg.prime
valid:
  from: event.prime.lin-death
assertion_mode: fact
evidence:
  - source: src.prime
    line_start: 3
    quote: 'P01｜第 30 刻，林娅在裂闸前关闭防护门；医疗记录写道：“林娅确认死亡。”'
```

解释规则：

- `subject + predicate + value` 表示陈述内容；
- `segment` 表示连续性作用域；
- `valid` 使用 `[from, to)` 半开区间，`to` 事件发生时旧状态不再有效；同时提供两个边界即隐含严格的 `from < to`，明确倒置或同刻空区间属于时间矛盾；
- `assertion_mode: fact` 才默认参与世界事实冲突检查；信念、传闻、梦境、假设和反事实保留各自语境；
- `polarity: negative` 是否定陈述，不等价于删除正向 Claim；同一有效区间内的 `positive X` 与 `negative X` 构成直接矛盾；
- 更正通过新增 Claim 与 `supersedes` 表达，不原地篡改历史 Claim。Supersedes 关系不得自引用或成环，关系两端必须拥有相同 `subject` 与 `predicate`；在每条世界线上，只要更正 Claim 与目标 Claim 都可见，目标 Claim 就退出该世界线的活动事实集合，但仍保留在历史与证据图中。

### 4.4 PredicateDefinition

谓词注册表给 Claim 提供类型与时间语义：

- `subject_kinds` 限制主体类型；
- `value_type` 和 `value_kinds` 或 `enum` 限制值；
- `cardinality: one` 表示同一世界线、同一有效时间只能有一个不同值；该约束同时适用于区间状态与 timeless 单值事实；
- `temporal: timeless | state | instant` 分别表示恒定关系、区间状态与瞬时事实。

## 5. 偏序时间

故事时间不是叙述行号，也不要求所有事件可比较。

`TimeExpression` 支持：

- `exact`：精确标量；
- `range`：闭合的不确定上下界；
- `ordinal`：仅在项目自定义纪元中的序数；
- `unknown`：没有可用标量时间。

`TemporalConstraintDefinition` 支持 `before`、`after`、`same_time` 与 `overlaps`。编译器将可确定的约束转换为有向关系，检测环并传播可比较边界。未知或不可比较不是冲突；查询应区分 `definite`、`possible`、`ambiguous` 与 `contradictory`。

状态区间由 Claim 的 `valid.from` 和 `valid.to` 事件锚定。两个 `cardinality: one` 状态只有在同一路线可见、有效区间确实重叠且值不同时才构成冲突。

Claim 与带时间的 Alias 在同时提供起止事件时都会向时间图贡献隐含的严格先后边。由该边、显式 TemporalConstraint、`same_time` 等价类或数字时间共同形成的环必须报告 CG003；诊断证明应列出造成环的 Claim、Alias 与 Constraint，并链接这些 owner 的可用证据。

## 6. 证据与资料修订

`SourceDefinition` 指向工作区内的资料文件。每次编译创建不可变的 SourceRevision，至少记录来源 ID、规范化路径、SHA-256 与行数。

`EvidenceRef` 使用 1-based、两端包含的行号：

- 未填 `line_end` 时等于 `line_start`；
- `quote` 若存在，去除首尾空白并统一换行后必须与所选行范围的完整文本一致；
- 编译器保存所选文本和 quote 哈希，形成 EvidenceSpan；
- 越界、来源缺失或 quote 不匹配产生失效证据诊断；不得静默改绑到相似文字。

正式 Claim 应至少有一条 `supports` 证据。纯人工设计同样应引用设计文档；`contradicts` 与 `mentions` 只能描述证据角色，不能替代支持证据。

## 7. AI 边界

AI 提取器只生成 Proposal：候选载荷、证据范围、来源修订、模型信息、提示词哈希、Schema 哈希与审核状态。未经人工接受的 Proposal 不进入规范 Canon，不影响构建结果。AI 不生成最终稳定 ID、不执行任意查询语言，也不裁定哪个分支是真正 Canon。

Proposal 审核以项目级跨进程锁串行化。接受 Claim 前必须验证候选 ID、Claim ID 与当前审核状态；随后先持久化可幂等重放的事务意图，再原子替换 Canon 和决策日志。进程在任一步终止时，下一次 `canon review` 会在锁内完成同一事务；事务日志存在期间，编译器拒绝读取可能处于中间状态的 Canon。

无模型、无密钥、无网络时，人工作者文件必须仍可完成验证、构建、检查和报告。

## 8. 最小一致性诊断

v0 实现至少检查：

1. 重复、无效或悬空 ID；
2. 片段图或时间约束成环；
3. 单值状态的重叠冲突；
4. 人物在死亡状态开始后仍参与事实事件；
5. 已销毁物品在之后的事实事件中被使用；
6. 兄弟分支之间的不可见引用；
7. 可见范围内的名称或别名歧义；
8. 证据缺失、越界或 quote 不匹配。

每条诊断必须包含稳定 code、严重度、最小相关对象集、证据 ID、证明数据与稳定 fingerprint。

## 9. Harbor-9 规范夹具

`examples/harbor-9/` 是完全原创的 v0 夹具，包含共享片段与 `prime`、`echo` 两条路线、33 条人工 Claim 和可点击行级证据。它刻意保留死亡后行动、位置重叠、销毁后使用、分支泄漏与别名歧义，用于确认这些问题会被发现，同时确认 echo 中的存活和完好物品不会与 prime 的死亡和销毁互相误报。
