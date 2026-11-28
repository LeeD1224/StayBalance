# StayBalance

纯预订记录下的酒店个性化排序。核心是“用户 × 目的地类型”的分层贝叶斯偏好参数；检索用属性簇，精排用可解释 WTP 加权，第三方酒店数据按目的地分页增量入库。

## 当前状态

| 能力 | 状态 |
|---|---|
| 六边形分层骨架、端口/适配器 | 已实现 |
| 酒店字段规范、目的地统计、类型分层 | 已实现（固定价格切点） |
| 属性向量 + 属性簇召回 + 线性 WTP 打分 | 已实现 |
| 预订触发的后验增量更新入口 | 已实现（等待估计器产出观测） |
| SQLite / 内存存储、通用 HTTP JSON provider、本地 JSON provider | 已实现 |
| 时间切分 + 分桶 NDCG@10 离线验收 | 已实现 |
| 多阶段离散选择 / WTP 估计器 | 待实现（阶段 1） |
| PU 负采样 + 浅层残差精排 | 待实现（阶段 2） |
| 两塔 ANN 补充召回 | 待实现（阶段 3） |
| 在线 HTTP 入站、消息驱动的实时刷新 | 待实现（阶段 4） |

## 快速开始

无需安装第三方依赖，Python ≥ 3.10。

```bash
export PYTHONPATH=src
export STAYBALANCE_PROVIDER=local_json
export STAYBALANCE_PROVIDER_LOCAL_PATH=fixtures/hotels.sample.json
DB=/tmp/staybalance.db

python3 -m staybalance.adapters.cli init --db "$DB"
python3 -m staybalance.adapters.cli ingest --destination dest-alpha --db "$DB"
python3 -m staybalance.adapters.cli ingest --destination dest-beta --db "$DB"
python3 -m staybalance.adapters.cli import-bookings fixtures/bookings.sample.csv --db "$DB"
python3 -m staybalance.adapters.cli catalog --db "$DB"
python3 -m staybalance.adapters.cli recommend --user u1 --destination dest-alpha --k 3 --db "$DB"
python3 -m staybalance.adapters.cli evaluate --cutoff 2025-03-01T00:00:00 --k 3 --db "$DB"
```

自检：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

`fixtures/*` 是合成数据，只用于验证管线，不代表真实分布。

## 结构

```text
src/staybalance/
├── domain/              # 纯逻辑：模型、特征、类型、后验、打分、指标
├── application/         # 用例与端口：入库、推荐、更新、评估、目录
│   ├── ports.py         # 所有可替换边界
│   ├── catalog.py
│   ├── ingest.py
│   ├── recommend.py
│   ├── updates.py
│   └── evaluation.py
├── adapters/            # I/O：provider、存储、CLI
│   ├── providers/       # http_json / local_json
│   ├── storage/         # sqlite / memory
│   └── cli.py
├── bootstrap.py         # 组合根：唯一知道具体适配器的地方
└── config.py            # 环境变量配置
```

依赖方向：`domain` ← `application` ← `adapters`，`bootstrap` 负责装配。核心不 import 适配器。

## 文档

- [两次头脑风暴与收敛](docs/brainstorm.md)
- [架构与决策记录](docs/architecture.md)
- [酒店维度建议与三方接口契约](docs/hotel-dimensions.md)
- [实施步骤与验收门](docs/implementation-plan.md)

## 三条不可动摇的约束

1. **不做随机切分**：所有离线验收按时间切分，取消预订暂不作为正样本。
2. **参数单元是用户 × 目的地类型**：稀疏时自动收缩到群体先验，不硬编码冷启动开关。
3. **目的地类型不依赖全量数据**：价格切点是配置项，增量入库不会让已有参数键漂移。
