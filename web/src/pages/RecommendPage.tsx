import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, type RecommendationPayload } from "../api";
import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Field,
  formatNumber,
  formatPrice,
} from "../components";

export default function RecommendPage() {
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: api.catalog });
  const [userId, setUserId] = useState("u1");
  const [destination, setDestination] = useState("");
  const [k, setK] = useState(10);
  const [result, setResult] = useState<RecommendationPayload | null>(null);
  const run = useMutation({
    mutationFn: () => api.recommend(userId.trim(), destination, k),
    onSuccess: setResult,
  });

  useEffect(() => {
    if (!destination && catalog.data?.items.length) {
      setDestination(catalog.data.items[0].destination_id);
    }
  }, [catalog.data, destination]);

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <p className="eyebrow">推荐</p>
          <h1>生成候选排序</h1>
          <p className="muted">
            线性 WTP 打分：属性贡献减去价格分位惩罚。残差链仅在设置中启用模型时追加。
          </p>
        </div>
      </div>

      <Card>
        <form
          className="form-grid"
          onSubmit={(event) => {
            event.preventDefault();
            run.mutate();
          }}
        >
          <Field label="用户 ID" hint="例如 u1">
            <input
              value={userId}
              onChange={(event) => setUserId(event.target.value)}
              required
              autoComplete="off"
            />
          </Field>
          <Field label="目的地" hint="来自已入库目录">
            <select
              value={destination}
              onChange={(event) => setDestination(event.target.value)}
              required
              disabled={catalog.isLoading}
            >
              <option value="">选择目的地</option>
              {catalog.data?.items.map((item) => (
                <option key={item.destination_id} value={item.destination_id}>
                  {item.destination_id} · {item.type} · {item.hotels} 家
                </option>
              ))}
            </select>
          </Field>
          <Field label="Top-K" hint="1–100">
            <input
              type="number"
              min={1}
              max={100}
              value={k}
              onChange={(event) => setK(Number(event.target.value))}
            />
          </Field>
          <div className="form-actions">
            <button
              className="btn btn-primary"
              type="submit"
              disabled={run.isPending || !userId.trim() || !destination}
            >
              {run.isPending ? "计算中…" : "生成推荐"}
            </button>
          </div>
        </form>
        <ErrorNote error={catalog.error || run.error} />
      </Card>

      {result && (
        <div className="stack">
          <div className="stat-grid">
            <div className="stat">
              <span className="stat-label">个性化</span>
              <strong className="stat-value">
                <Badge ok={result.personalized}>
                  {result.personalized ? "用户参数" : "群体先验"}
                </Badge>
              </strong>
              <span className="stat-hint">后验方差未显著下降时自动回退</span>
            </div>
            <div className="stat">
              <span className="stat-label">目的地类型</span>
              <strong className="stat-value">{result.destination_type}</strong>
              <span className="stat-hint">{result.destination_id}</span>
            </div>
            <div className="stat">
              <span className="stat-label">候选</span>
              <strong className="stat-value">{result.candidate_count}</strong>
              <span className="stat-hint">召回后进入精排的酒店数</span>
            </div>
            <div className="stat">
              <span className="stat-label">修正链</span>
              <strong className="stat-value">
                {result.applied_adjusters.length > 0
                  ? result.applied_adjusters.join(", ")
                  : "仅线性"}
              </strong>
              <span className="stat-hint">残差模型可关闭回滚</span>
            </div>
          </div>

          <Card title={`Top ${result.items.length}`} subtitle="贡献按绝对值排序，最多展示前三项。">
            {result.items.length === 0 ? (
              <Empty>该目的地没有可排序候选；先入库酒店。</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th className="num">#</th>
                      <th>酒店</th>
                      <th className="num">价格</th>
                      <th className="num">星级</th>
                      <th className="num">分数</th>
                      <th className="num">价格分位</th>
                      <th>来源</th>
                      <th>主要贡献</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.items.map((item, index) => (
                      <tr key={item.hotel_id}>
                        <td className="num muted">{index + 1}</td>
                        <td>
                          <strong>{item.name || item.hotel_id}</strong>
                          <div className="muted mono">{item.hotel_id}</div>
                        </td>
                        <td className="num">{formatPrice(item.price)}</td>
                        <td className="num">{formatNumber(item.star, 1)}</td>
                        <td className="num">{formatNumber(item.score, 4)}</td>
                        <td className="num">{formatNumber(item.price_percentile, 3)}</td>
                        <td>
                          <span className="tag">{item.source}</span>
                        </td>
                        <td>
                          <div className="reasons">
                            {item.top_reasons.length === 0 && (
                              <span className="muted">无显著项</span>
                            )}
                            {item.top_reasons.map(([name, value]) => (
                              <span
                                key={name}
                                className={`reason ${value >= 0 ? "reason-pos" : "reason-neg"}`}
                                title={`${name}: ${value}`}
                              >
                                {name} {value >= 0 ? "+" : ""}
                                {formatNumber(value, 3)}
                              </span>
                            ))}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
