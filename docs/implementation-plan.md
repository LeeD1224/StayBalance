# 实施步骤与验收门

原则：每个阶段都有独立可验收产出；后一阶段不得在前一阶段验收未过时启动。所有指标按时间切分、按用户历史预订数分桶报告。

## 阶段 0：项目骨架（已完成）

交付：

- 六边形分层与端口/适配器接线。
- 酒店规范字段、目的地统计、固定切点类型。
- 价格三属性（`price_min/med/max`）与布尔三态（unknown 不等于 false）。
- 11 维属性向量、属性簇召回、线性 WTP 打分与贡献拆解。
- 分页/可续传/带预算的入库；SQLite 与内存存储。
- 通用 HTTP JSON provider + 字段映射；本地 JSON provider。
- 预订观测的参数后验更新契约。
- 时间切分 + 分桶 NDCG@10 离线评估。
- CLI：`init`、`ingest`、`import-bookings`、`catalog`、`recommend`、`evaluate`。
- 22 个阶段 0/1/2 核心自检（unittest，零依赖）。

本阶段**不**包含：PU 负采样、残差模型、两塔模型。在线 HTTP 与 Web 控制台在阶段 4 增量补齐，核心不依赖它们。

## 阶段 1：参数层与属性簇验收（最高优先级）

状态：估计器、群体先验、参数快照、群体均值基线对比、α 漂移报告均已实现；**验收门尚未通过**，缺真实数据审计，以及在真实数据上跑通验收。

### 步骤

1. **数据审计与字段补齐**
   - 抽样核对目的地、价格口径（含税/币种/晚数）、星级、评分、取消政策、早餐、距离单位。
   - 确认哪些维度覆盖率足以进入 11 维特征;未达标字段只存 `raw`。
   - 记录酒店 `first_seen` 或保留库存快照,否则增量入库后的负例会把 cutoff 后才出现的酒店泄漏进训练。
   - 校准 `STAYBALANCE_TYPE_PRICE_CUTOFFS`,使各类型内有足够目的地与预订量。
2. **估计器实现（已完成：批量版本）**
   - `domain/choice_model.py` 实现条件 logit：每次预订一个选择集，已订酒店 vs 同目的地确定性抽样的未订酒店；Newton 法 + L2，Hessian 对角给出系数方差。
   - `application/estimation.py` 按 `(user, destination_type)` 汇总 cutoff 前全部选择集，拟合一次，而不是逐预订拟合；逐预订系数噪声过大且会重复计数。
   - 价格变量直接用目的地内价格分位；`alpha = max(0, -price_coefficient)`，因此 WTP 的单位就是打分契约里的“属性激活一次带来的分数增量”，无需再做愿付价格比例换算。
   - `PreferenceObservation` 保留为在线单条更新契约；批量估计器直接产出 `ContextParams`，不逐条调用 `PreferenceUpdateService`。
3. **群体先验（已完成：仅目的地类型层）**
   - 按目的地类型汇总用户级系数：均值作为先验均值，用户级估计方差减去平均噪声方差得到超方差，带 floor。
   - 写入 `group_priors`，同时记录 `observations` 与 `feature_names`；缺失类型继续用退化先验。
   - 用户粗分群暂未实现，当前等价于 `segment = all`；证据表明分群有增益后再加。
4. **批量回填用户参数（已完成）**
   - `estimate` 命令默认按当前 cutoff 清空旧参数/先验后全量重建；`--keep-existing` 可保留。
   - 用户系数按正态共轭向群体先验收缩，写入 `context_params`；`evaluate` 默认先按自己的 cutoff 重估，避免未来泄漏，`--no-estimate` 才复用现有参数。
5. **聚类升级判断（未实现）**
   - 统计每目的地簇数与候选覆盖率；超过 20 簇或前 5 簇覆盖 < 60% 时换 k-means/k-medoids。
6. **离线验收（已实现，真实数据待跑）**
   - `application/evaluation.py` 已支持时间切分 + 分桶 NDCG@10/Recall@10，并在同一批评估案例上并排比较个性化方案与群体均值基线。
   - `application/acceptance.py` 已支持同一用户跨目的地类型的 α 方向性检查；`acceptance` 命令同时输出基线对比、分桶差值和 α 漂移报告。
   - 合成数据测试只覆盖管线与报告契约；真实数据上的置信区间、配对检验和分桶结论仍待执行。

### 验收门

- 在 `1–3` 条历史桶上，个性化方案 NDCG@10 **优于**群体均值基线；差异需给出置信区间或配对检验。
- `4–10`、`11–50`、`51+` 桶不出现显著退化。
- 参数覆盖率与回退率可解释：回退到先验的单元比例过高时，先查数据而不是调模型。
- α 在不同目的地类型上存在方向性差异，或给出“数据不足以识别”的明确结论。

## 阶段 2：PU 感知的残差精排

状态：最小实现已完成，**验收门尚未通过**。合成数据只证明训练与持久化链路可用；稀疏桶增益、负例消融和真实数据回滚尚未验证。

### 步骤

1. **候选集（已完成）**
   - 每个 cutoff 前未取消预订只从同目的地未订酒店采负例；目的地类型由同一目的地目录派生，因而不跨类型采样。
2. **负例池分层与调权（已完成：简化版）**
   - 按属性余弦相似度排序，较高相似度进入硬负例池，其余进入弱负例池；硬负例基础权重 1.5，弱负例 1.0。
   - 以 `positive_prior` 和线性分差估计“隐藏正例”概率，负例权重按该概率下调；这是 SCAR 假设下的 PU 重加权，不是 PGRM 的完整 spy 机制。
3. **PU 辅助损失与 spy（部分实现）**
   - 主任务仍是预订正样本的二分类；隐藏正例概率由可配置先验控制，没有单独 spy 样本集或辅助头。
   - 若真实数据上负例噪声明显，再补 spy 估计 `positive_prior`，不要手工调先验冒充估计。
4. **残差模型（已完成：单隐层）**
   - `application/residual.py` 使用一层 tanh 隐层，输入为用户 WTP、酒店属性、α、目的地内价格分位、目的地类型 one-hot；输出经 `residual_scale` 限幅，只加到线性分数上。
   - `RecommendationService` 通过 `RankAdjuster` 链执行；不配置 `STAYBALANCE_RESIDUAL_MODEL` 时链路为空，排序与阶段 1 完全一致。
5. **取消记录辅助任务（未实现）**
   - 当前取消记录只被排除在正样本之外，没有作为辅助任务。
6. **时间切分（已完成）**
   - 训练只取 `booked_at < cutoff` 的未取消预订；模型 JSON 持久化，加载后可重复推荐。

### 命令

```bash
python3 -m staybalance.adapters.cli train-residual \
  --cutoff 2025-06-01T00:00:00 \
  --output /tmp/residual.json \
  --db "$DB"
STAYBALANCE_RESIDUAL_MODEL=/tmp/residual.json \
  python3 -m staybalance.adapters.cli recommend \
  --user u1 --destination dest-alpha --k 3 --db "$DB"
```

### 验收门

- 稀疏桶 NDCG@10 较阶段 1 有稳定提升；热用户桶不退化。**未验证**：需真实时间切分数据。
- 关闭残差时结果与阶段 1 完全一致。**已验证**：不设置模型路径即空修正链。
- 负例策略消融：混合负采样 vs 随机负例，至少在稀疏桶有增益。**未验证**。
- 无未来信息泄漏：特征生成与参数构建都在 cutoff 前完成。**已实现**，训练过滤在 `booked_at < cutoff`。

## 阶段 3：两塔 ANN 补充召回

### 步骤

1. 用户塔输入：WTP、α、簇频次分布、目的地类型嵌入；物品塔输入：属性向量、目的地内价格分位。
2. InfoNCE + batch 内负例 + 随机负例（MNS）；负例同样限定同目的地/同类型。
3. 离线训练后用 ANN 建索引；按目的地分片，避免全局索引混入跨城市价格差异。
4. 与属性簇召回合并：配额在时间切分验证集上确定；初始偏向属性簇，两塔只做覆盖补充。
5. 监控召回来源占比与延迟。

### 验收门

- Recall@10 提升，重点看 `4–10` 条桶。
- 合并召回不降低阶段 2 的 NDCG@10。
- P99 召回延迟满足业务预算；索引更新频率与酒店入库频率匹配。

## 阶段 4：在线接入与增量更新

状态：HTTP 入站、`/api/v1` API、静态托管的 Web 控制台已实现；事件驱动异步更新、按 booking_id 幂等、灰度与 P99 监控仍未实现，因此验收门未通过。

### 步骤

1. 增加 HTTP 入站适配器（FastAPI/ASGI 等），只调用 application 服务；不复制业务逻辑。
2. 预订事件写入后，异步触发 `PreferenceObservation` 估计与 `PreferenceUpdateService`；同一 `(user, type)` 串行，保证后验更新顺序。
3. 更新幂等：以 booking_id 去重；失败可重放。
4. 参数读取加短 TTL 缓存；更新后主动失效，避免陈旧排序。
5. 监控：参数更新延迟、回退率、冷启动路由比例、推荐来源占比、接口 P99。
6. 灰度：先影子流量对比，再按用户桶逐步放量；保留群体先验兜底路径。

### 验收门

- 预订后参数在约定时限内生效；重复事件不改变最终状态。
- 更新失败不影响推荐可用性（读旧参数或先验）。
- 冷启动与稀疏用户的路由与离线分桶定义一致，不出现“线上按阈值、离线按另一阈值”的错位。

## 配置项

| 环境变量 | 默认 | 作用 |
|---|---|---|
| `STAYBALANCE_STORAGE` | `sqlite` | `sqlite` / `memory` |
| `STAYBALANCE_DB` | `staybalance.db` | SQLite 路径 |
| `STAYBALANCE_PROVIDER` | `http` | `http` / `local_json` |
| `STAYBALANCE_PROVIDER_ENDPOINT` | 空 | 三方接口地址 |
| `STAYBALANCE_PROVIDER_TOKEN` | 空 | Bearer token |
| `STAYBALANCE_PROVIDER_FIELD_MAP` | 空 | 字段映射 JSON 路径 |
| `STAYBALANCE_PROVIDER_STATIC_PARAMS` | 空 | 静态筛选参数 JSON |
| `STAYBALANCE_PROVIDER_LOCAL_PATH` | 空 | 本地快照路径 |
| `STAYBALANCE_PAGE_SIZE` | `100` | 分页大小 |
| `STAYBALANCE_MAX_PAGES` | `50` | 单次最大页数 |
| `STAYBALANCE_MAX_HOTELS` | `10000` | 单次最大拉取数 |
| `STAYBALANCE_TYPE_PRICE_CUTOFFS` | `150,300` | 目的地类型价格切点 |
| `STAYBALANCE_TYPE_LABELS` | `tier_low,tier_mid,tier_high` | 类型标签，数量 = 切点数 + 1 |
| `STAYBALANCE_MIN_VARIANCE_REDUCTION` | `0.1` | 个性化判定阈值 |
| `STAYBALANCE_ESTIMATOR_FEATURES` | 11 维全量 | 估计使用的属性维度，逗号分隔；可裁剪 |
| `STAYBALANCE_ESTIMATOR_MAX_ALTERNATIVES` | `10` | 每个选择集最多候选数；`0` 表示全部 |
| `STAYBALANCE_ESTIMATOR_L2` | `0.1` | 条件 logit L2 正则 |
| `STAYBALANCE_ESTIMATOR_MAX_ITERATIONS` | `50` | Newton 最大迭代 |
| `STAYBALANCE_ESTIMATOR_TOLERANCE` | `1e-6` | Newton 收敛阈值 |
| `STAYBALANCE_ESTIMATOR_MIN_USER_CHOICES` | `1` | 低于该选择集数的用户直接用群体先验 |
| `STAYBALANCE_ESTIMATOR_PRIOR_VAR_FLOOR` | `0.01` | 群体超方差下限 |
| `STAYBALANCE_ESTIMATOR_SEED` | `42` | 负例抽样种子 |
| `STAYBALANCE_RESIDUAL_MODEL` | 空 | 残差模型 JSON；设置后推荐追加残差修正 |
| `STAYBALANCE_REQUEST_TIMEOUT` | `15` | 单次请求超时（秒） |

## 当前阶段的运行边界

- Python 核心未安装第三方包；标准库 unittest（16 项核心自检）与 CLI/HTTP 冒烟均通过。前端依赖只存在于 `web/node_modules`。
- 前端构建后由同一个 Python 进程托管；Web 控制台覆盖状态、推荐、评估、入库/预订导入/残差训练与可编辑设置覆盖。前端依赖只在 `web/`，核心 Python 仍零第三方依赖。
- 阶段 2 已能训练、保存、加载残差模型并接入推荐；不设置 `STAYBALANCE_RESIDUAL_MODEL` 时完全回滚到阶段 1 排序。
- 未运行 `estimate`/`evaluate` 前，先验是退化的占位先验，`personalized=false` 是正常回退；运行后先验与用户参数来自当前 cutoff 前的历史。
- 样本数据是合成的；任何指标都不能外推到真实业务。阶段 1、2、4 验收门均未通过。
