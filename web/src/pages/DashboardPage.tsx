import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api";
import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Stat,
  formatNumber,
  formatPrice,
} from "../components";

export default function DashboardPage() {
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: api.catalog });

  if (status.error) return <ErrorNote error={status.error} />;
  if (status.isLoading || !status.data) {
    return <div className="loading">读取服务状态…</div>;
  }
  const data = status.data;

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <p className="eyebrow">概览</p>
          <h1>服务状态</h1>
          <p className="muted">
            更新时间 <code>{data.server_time}</code> · 当前进程内缓存目录与参数
          </p>
        </div>
        <button className="btn" onClick={() => status.refetch()}>
          刷新
        </button>
      </div>

      <div className="stat-grid">
        <Stat label="酒店" value={data.counts.hotels} hint="已入库，按目的地增量抓取" />
        <Stat label="预订" value={data.counts.bookings} hint="正样本，取消记录不计分" />
        <Stat label="目的地" value={data.counts.destinations} hint="目录中的目的地数" />
        <Stat label="参数单元" value={data.counts.params} hint="用户 × 目的地类型" />
        <Stat label="群体先验" value={data.counts.priors} hint="目的地类型级先验" />
      </div>

      <div className="split">
        <Card title="数据连接" subtitle="环境变量决定存储与凭据，设置页只覆盖可编辑项。">
          <dl className="kv">
            <div>
              <dt>存储</dt>
              <dd>{data.storage}</dd>
            </div>
            <div>
              <dt>数据库路径</dt>
              <dd>
                <code>{data.db_path}</code>
              </dd>
            </div>
            <div>
              <dt>酒店数据源</dt>
              <dd>
                <span>{data.provider.kind}</span>{" "}
                <Badge ok={data.provider.available}>
                  {data.provider.available ? "可用" : "未配置"}
                </Badge>
              </dd>
            </div>
            <div>
              <dt>残差模型</dt>
              <dd>
                <Badge ok={data.residual_model.active}>
                  {data.residual_model.active ? "已启用" : "未启用"}
                </Badge>{" "}
                <code>{data.residual_model.path || "未设置"}</code>
              </dd>
            </div>
          </dl>
        </Card>

        <Card title="下一步" subtitle="按阶段推进；没有数据时先入库。">
          <div className="quick-links">
            <Link to="/operations">
              <strong>酒店入库 / 预订导入</strong>
              <span>按目的地分页抓取、CSV 导入、训练残差</span>
            </Link>
            <Link to="/recommend">
              <strong>生成推荐</strong>
              <span>查看 WTP 打分、价格分位与召回来源</span>
            </Link>
            <Link to="/evaluation">
              <strong>时间切分验收</strong>
              <span>NDCG@k、分桶报告、群体基线对比、α 漂移</span>
            </Link>
            <Link to="/settings">
              <strong>运行参数</strong>
              <span>供应商、分页预算、估计器、类型切点</span>
            </Link>
          </div>
        </Card>
      </div>

      <Card
        title="目的地目录"
        subtitle="类型由固定价格切点决定，增量入库不会让已有参数键漂移。"
        actions={
          <button className="btn btn-ghost" onClick={() => catalog.refetch()}>
            刷新目录
          </button>
        }
      >
        <ErrorNote error={catalog.error} />
        {catalog.isLoading && <div className="loading">读取目录…</div>}
        {catalog.data && catalog.data.items.length === 0 && (
          <Empty>
            还没有酒店。到 <Link to="/operations">运营</Link> 选择目的地并执行一次入库。
          </Empty>
        )}
        {catalog.data && catalog.data.items.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>目的地</th>
                  <th>类型</th>
                  <th className="num">酒店数</th>
                  <th className="num">价格中位数</th>
                  <th className="num">连锁占比</th>
                </tr>
              </thead>
              <tbody>
                {catalog.data.items.map((item) => (
                  <tr key={item.destination_id}>
                    <td>
                      <code>{item.destination_id}</code>
                    </td>
                    <td>{item.type}</td>
                    <td className="num">{item.hotels}</td>
                    <td className="num">{formatPrice(item.median_price)}</td>
                    <td className="num">{formatNumber(item.chain_ratio, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
