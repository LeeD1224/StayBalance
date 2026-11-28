# StayBalance

纯预订记录下的酒店个性化排序。核心是“用户 × 目的地类型”的分层贝叶斯偏好参数；检索用属性簇，精排用可解释 WTP 加权，第三方酒店数据按目的地分页增量入库。

## 当前状态

| 能力 | 状态 |
|---|---|
| 六边形分层骨架、端口/适配器 | 已实现 |
| 酒店字段规范、目的地统计、类型分层 | 已实现（固定价格切点） |
| 价格三属性与布尔三态 | 已实现（`price_min/med/max`；`unknown` 不等于 `false`） |
| 属性向量 + 属性簇召回 + 线性 WTP 打分 | 已实现 |
| 预订触发的后验增量更新入口 | 已实现（在线单条更新） |
| SQLite / 内存存储、通用 HTTP JSON provider、本地 JSON provider | 已实现 |
| 时间切分 + 分桶 NDCG@10 离线验收 | 已实现（评估默认按 cutoff 重估参数） |
| WTP 估计器（条件 logit 简化版） | 已实现（经验贝叶斯收缩） |
| PU 负采样 + 浅层残差精排 | 已实现（最小版：硬/弱负例 + PU 权重 + 单隐层残差） |
| 两塔 ANN 补充召回 | 待实现（阶段 3） |
| 内置 Web 控制台（React + TanStack Query） | 已实现（状态 / 推荐 / 评估 / 运营 / 设置） |
| 在线 HTTP 入站 + 静态托管 | 已实现（标准库 `http.server`） |
| 消息驱动的实时参数刷新 | 未实现（阶段 4） |

阶段 1 的估计器、群体先验、参数快照与验收报告已落地；**验收门尚未通过**：还缺真实数据字段审计，以及用真实数据跑通基线对比和 α 漂移检查。阶段 2 的残差链已接入推荐并可关闭回滚；合成数据只证明管线可训练，不能证明稀疏桶增益。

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
python3 -m staybalance.adapters.cli estimate --cutoff 2025-06-01T00:00:00 --db "$DB"
python3 -m staybalance.adapters.cli recommend --user u1 --destination dest-alpha --k 3 --db "$DB"
python3 -m staybalance.adapters.cli evaluate --cutoff 2025-03-01T00:00:00 --k 3 --db "$DB"
python3 -m staybalance.adapters.cli acceptance --cutoff 2025-03-01T00:00:00 --k 3 --db "$DB"
python3 -m staybalance.adapters.cli train-residual --cutoff 2025-06-01T00:00:00 --output /tmp/residual.json --db "$DB"
STAYBALANCE_RESIDUAL_MODEL=/tmp/residual.json python3 -m staybalance.adapters.cli recommend --user u1 --destination dest-alpha --k 3 --db "$DB"
```

自检：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Web 控制台（前端构建后由同一个 Python 服务托管）：

```bash
cd web
npm install
npm run build
cd ..
PYTHONPATH=src python3 -m staybalance.adapters.cli serve --host 127.0.0.1 --port 8787
```

打开 <http://127.0.0.1:8787>。前端开发模式用 `cd web && npm run dev`，Vite 会把 `/api` 代理到 8787。控制台覆盖状态、推荐、评估、酒店入库/预订导入/残差训练、运行设置；设置页只写可编辑覆盖，存储、数据库路径和供应商凭据仍由环境变量控制。

`estimate` 默认按 cutoff 全量重建参数与先验；`evaluate`/`acceptance` 默认也先按自己的 cutoff 重建，避免未来数据泄漏，`--no-estimate` 才复用现有参数。`train-residual` 默认同样先重估参数；`STAYBALANCE_RESIDUAL_MODEL` 指向模型 JSON 时推荐才走残差链，不设置则完全保持阶段 1 排序。

`fixtures/*` 是合成数据，只用于验证管线，不代表真实分布。

## 结构

```text
src/staybalance/
├── domain/              # 纯逻辑：模型、特征、类型、后验、打分、指标
│   ├── choice_model.py  # 条件 logit + Newton 优化
│   └── ...
├── application/         # 用例与端口：入库、估计、推荐、更新、评估、目录
│   ├── ports.py         # 所有可替换边界
│   ├── catalog.py
│   ├── ingest.py
│   ├── estimation.py    # 条件 logit 拟合 + 经验贝叶斯先验/收缩
│   ├── acceptance.py    # 群体基线对比 + α 漂移报告
│   ├── residual.py      # PU 负采样 + 单隐层残差修正
│   ├── recommend.py
│   ├── updates.py
│   └── evaluation.py
├── adapters/            # I/O：provider、存储、CLI
│   ├── providers/       # http_json / local_json
│   ├── storage/         # sqlite / memory
│   └── cli.py
├── bootstrap.py         # 组合根：唯一知道具体适配器的地方
└── config.py            # 环境变量配置
web/                     # React + Vite 控制台；构建产物由 adapters/web 托管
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
