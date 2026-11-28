# 架构与决策记录

## 1. 分层与依赖规则

```mermaid
flowchart TB
    subgraph Core["核心（可单测、无 I/O）"]
        D[domain<br/>模型/特征/类型/后验/打分/指标]
        A[application<br/>用例/端口/目录/评估]
    end
    subgraph Periphery["外围（可替换）"]
        P[providers<br/>http_json / local_json]
        S[storage<br/>sqlite / memory]
        C[cli]
        B[bootstrap 组合根]
    end
    A --> D
    B --> A
    B --> P
    B --> S
    B --> C
    C --> A
    P --> A
    S --> A
```

硬规则：

- `domain` 只依赖标准库，不 import `application`/`adapters`。
- `application` 只依赖 `domain` 和端口；不知道 SQLite、HTTP、argparse。
- `adapters` 实现端口；`bootstrap` 是唯一装配具体适配器的地方。
- 新增供应商、存储、召回、精排，只加适配器或在组合根换实现。

## 2. 模块职责

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `domain/models.py` | `Hotel`、`Booking`、`DestinationStats`、分位计算 | 目的地内分位；mid-rank ECDF |
| `domain/features.py` | 11 维二值属性向量、簇签名 | 连续值按目的地内分位离散 |
| `domain/destination_typing.py` | 目的地统计、价格中位数、类型标签 | 固定切点，增量入库不漂移 |
| `domain/params.py` | 正态共轭更新、群体先验、收缩解析、个性化判定 | 后验方差未显著下降则回退先验 |
| `domain/scoring.py` | WTP 加权 + 价格惩罚、贡献拆解 | 价格用目的地内分位 |
| `domain/metrics.py` | NDCG@k、Recall@k | 单相关项场景 |
| `application/catalog.py` | 只读目录快照：统计、类型、特征、签名 | 进程内构建；入库后重建 |
| `application/ingest.py` | 分页入库、预算、checkpoint、幂等 | 单次有上限，可续传 |
| `application/recall.py` | 属性簇召回 | 高频簇优先，低频补齐 |
| `application/ranking.py` | 线性 WTP 精排 | 参数一变，排序即变，无需重训 |
| `application/recommend.py` | 参数解析 → 召回 → 精排 → 修正链 | 可插拔 `RankAdjuster` |
| `application/updates.py` | 预订观测 → 后验更新 + 簇计数 | 只更新受影响单元 |
| `application/evaluation.py` | 时间切分、分桶指标 | 禁止随机切分；排除取消样本 |
| `adapters/providers/http_json.py` | 通用分页 JSON、字段映射、重试 | 供应商差异不进入核心 |
| `adapters/storage/sqlite.py` | 酒店/预订/参数/先验/checkpoint | 单机初始化默认 |
| `adapters/storage/memory.py` | 测试与演练 | 无持久化 |

## 3. 运行时流程

### 3.1 酒店入库（按目的地、可重复执行）

1. 调用方给出目的地、价格区间、星级、`updated_since`、单次页数与酒店数预算。
2. `HotelIngestionService` 从 checkpoint 读取游标，循环调用 `HotelProvider.fetch`。
3. 每页立即 `upsert_hotels`，写入新游标；达到预算或供应商无下一页时停止。
4. 下次执行从断点继续；重复拉取不会产生重复行。
5. 入库后由下次命令重建 `Catalog`。

时间约定：适配器边界统一归一为 **UTC naive**（`timeutil.parse_iso`），CSV/CLI 的 `Z` 或带偏移时间会被转换；避免 aware/naive 混用导致切分比较异常。

供应商不提供全区全量不会阻塞任何流程：目录统计只针对已入库目的地，类型由固定价格切点决定。

### 3.2 推荐

1. 用 `Catalog` 取目的地酒店、统计、类型、特征与签名。
2. 读 `(user_id, destination_type)` 参数；缺失则用群体先验。
3. 对每个 WTP/α 判断后验方差是否显著低于先验；否则回退先验均值。
4. 属性簇召回按用户簇频次排序候选；无历史时用群体簇权重，再退化为确定性顺序。
5. 线性打分：`Σ WTP_k · x_k − α · price_percentile`，输出贡献拆解。
6. 依次执行可选的 `RankAdjuster`（阶段 2 的残差模型即一个实现），截断 Top-K。

### 3.3 预订触发的参数更新

1. 离线估计器把一次预订转换成 `PreferenceObservation`（WTP 观测、α 观测、噪声方差、簇签名）。
2. `PreferenceUpdateService` 只读取该用户该类型的现有后验或先验。
3. 做正态共轭更新、簇计数 +1、写回。
4. 不重训召回/精排骨干；下一次推荐直接消费新参数。

估计器不在核心内，因为其方法（多阶段离散选择）需要单独验证；契约先固定，避免管线返工。

### 3.4 打分尺度契约

`score = Σ WTP_k · x_k − α · price_percentile` 中：

- `x_k ∈ {0,1}`，WTP 的单位是“属性激活一次带来的分数增量”。
- `price_percentile ∈ [0,1]`，α 的单位是“价格分位每增加 1 的分数惩罚”。

估计器若按“愿付价格比例”输出 WTP，必须在写入 `PreferenceObservation` 前换算到上述尺度。两种尺度混用会让价格项与属性项不可比，是参数层最常见的静默错误。

## 4. 端口与替换点

| 端口 | 当前实现 | 可替换为 | 替换成本 |
|---|---|---|---|
| `HotelProvider` | HTTP JSON、本地 JSON | 各供应商 SDK、消息流 | 新适配器 + 字段映射 |
| `HotelRepository` | SQLite、内存 | PostgreSQL、数据仓库 | 新适配器 |
| `BookingRepository` | SQLite、内存 | 业务库只读视图 | 新适配器 |
| `ParamsRepository` | SQLite、内存 | Redis/特征服务 | 新适配器 |
| `PriorRepository` | SQLite、内存 | 离线训练产物存储 | 新适配器 |
| `CheckpointStore` | SQLite、内存 | 对象存储/kv | 新适配器 |
| `RecallStrategy` | 属性簇 | 两塔 ANN、混合召回 | 新实现，注入组合根 |
| `Ranker` | 线性 WTP | GBDT/浅层 MLP | 新实现，保持 `RankContext` |
| `RankAdjuster` | 无 | 残差修正链 | 新实现，追加到列表 |

## 5. 关键决策记录

| 决策 | 选择 | 理由 | 何时重审 |
|---|---|---|---|
| 目的地类型边界 | 固定价格切点（环境变量） | 数据无法全量；分位数会漂移并破坏参数键 | 能稳定获得完整城市清单后，换持久化分位注册表 |
| 参数单元 | 用户 × 目的地类型 | 单目的地观测过少；完全合并又抹平情境差异 | 单用户单类型观测稳定超过阈值后可细分 |
| 稀疏回退 | 后验方差相对先验下降不足 10% 即用先验 | 避免用噪声伪装个性化，无需硬编码样本数 | 有验证集后按 NDCG@10 调阈值 |
| 属性簇 | 激活属性签名 | 零依赖、确定、可解释 | 候选供给过薄或簇数失控时换 k-means/k-medoids |
| 精排 | 线性 WTP + 可选修正链 | 可解释、参数更新即时生效、抗过拟合 | 稀疏桶稳定不劣于基线且残差有增益时 |
| 负例 | 阶段 2 的 PU 混合采样 | 未预订 ≠ 负例；当前线性打分不需要负例 | 残差模型上线前必须完成 |
| 存储 | SQLite 默认 | 单机可跑、事务简单、零依赖 | 并发写入或多实例部署时换 PG |
| 配置 | 环境变量 | 容器友好，不引入 dotenv | 配置项继续膨胀时引入统一配置中心 |

## 6. 有意的简化（及升级触发条件）

- `ponytail:` 属性簇召回没有 ANN 索引，候选上限只是截断。目的地酒店上万且 P99 延迟不达标时接两塔 ANN。
- `ponytail:` `Catalog` 每次进程启动全量重建，未做缓存/物化。酒店数达到十万级时改为按目的地物化并增量刷新。
- `ponytail:` SQLite 全表读取用于统计；未做流式聚合。数据量增大后把统计下推到 SQL 或离线任务。
- `ponytail:` 目的地类型是固定切点；未实现类型注册表。切点需要按市场维护，是已知人工成本。
- `ponytail:` 群体先验更新后，已有用户后验不会自动重新收缩；先验刷新需要批量重建参数或单独的 re-shrink 作业。
- `ponytail:` 更新入口没有按 `booking_id` 去重；阶段 4 由事件管线或幂等表保证每个预订观测只应用一次。
- `ponytail:` 群体先验目前是退化先验（WTP=0，弱价格偏好）；真实先验必须由阶段 1 估计器写入 `group_priors`。

## 7. 非目标（当前阶段）

- 不做浏览/点击/搜索行为建模。
- 不做在线学习或嵌入级流式刷新。
- 不做微服务拆分、消息总线、向量数据库。
- 不在数据规模未验证前引入深度学习排序骨干。
