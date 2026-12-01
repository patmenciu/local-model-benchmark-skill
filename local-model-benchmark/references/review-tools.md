# 离线复评、性能与基线

`scripts/review.py` 只处理明确指定的 JSON 文件，不运行模型。运行前在当前工作目录准备输入文件，输出使用不存在的相对路径。脚本不覆盖文件、不联网。工具输出供复核，不自动替换原有 `report.py` 的评分或排名。

## 证据复评

只有用户明确同意后才在本机保存原始回答；默认保存摘要或代号。不得使用真实私人材料作为公开样例。证据示例 `examples/evidence-demo.json` 与 `examples/rules-demo.json` 是独立演示，不代表八题完整评分规则。

```bash
python3 local-model-benchmark/scripts/review.py score evidence.json rules.json --output scored.json
```

证据 `schema=local-benchmark-evidence-1`，`tasks` 每项含唯一 `id`、`status` 和可选 `answer`。规则 `schema=local-benchmark-rules-1`，含非空 `version` 和以任务 ID 为键的 `tasks`：`mode=exact` 时提供 `expected` 与 `max_score`；`manual` 表示人工复核。精确匹配仅去除首尾空白，支持中英文字符串，不处理语义等价；不完整、未覆盖和待人审结果不得视为已评分。新结果绑定两个输入文件的 SHA-256，保留原文件；改变评分规则另写新结果。

## 性能汇总

```bash
python3 local-model-benchmark/scripts/review.py performance performance.json --output performance-summary.json
```

输入示例见 `examples/performance-demo.json`。每份文件只装同一配置，`configuration` 须写模型身份、量化、后端、设备、合同及计时定义；信息未知可填 `unknown` 并说明限制。每条记录须有唯一 `run_id`、`phase`（`cold`、`warmup`、`warm`）及 `status`（`completed`、`incomplete`、`invalid`）。数值可选：`load_seconds`、`ttft_seconds`、`input_tokens`、`input_seconds`、`output_tokens`、`output_seconds`、`memory_bytes`。未知用 null，禁止猜测；只对完成的轮次分阶段给出数量、中位数和范围，无效轮单列。各轮保留时间起止、首 token 定义、测量来源、设备和运行合同，首个文本块不一定等于首 token；内存说明采样对象及口径。独立完整轮次至少两次用于替换决策；预热不计入暖运行摘要。脚本不采集指标，不推算吞吐或显著性。

## 历史基线

```bash
python3 local-model-benchmark/scripts/review.py baseline baseline.json candidate.json --output comparison.json
```

样例见 `examples/baseline-demo.json`。两份输入的 `schema=local-benchmark-baseline-1`、`status=completed`，需提供题库哈希、评分版本、硬件代号、合同代号、指标定义和数据类型；同时记录模型、指纹、量化和后端版本。变化或未知会显示；题库、评分、硬件、合同、指标或数据类型不同，以及配置字段缺失时，指标标记 `incomparable`。模型及后端改变可作为研究变量，但应检查其他条件，差值不证明因果或显著性。零基线的百分比为 null。输入指标需同名同单位、非负有限值，缺值标记 unknown；人工判断是否推荐替换。

原 `local-benchmark-result-1` 和 `report.py` 的同批次榜单不变。历史比较采用单独格式，需要使用者根据已核实的旧结果填写，未知字段不得编造。`suite_sha256` 应对应实际题库快照；不要将不同哈希当作同一版本。
