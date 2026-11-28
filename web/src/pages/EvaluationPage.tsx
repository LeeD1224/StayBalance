import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  api,
  type AcceptancePayload,
  type EvaluationPayload,
} from "../api";
import {
  Bar,
  Card,
  Empty,
  ErrorNote,
  Field,
  Stat,
  formatNumber,
} from "../components";

type Result = { kind: "evaluate"; data: EvaluationPayload } | { kind: "acceptance"; data: AcceptancePayload };

function toIso(value: string): string {
  return new Date(value).toISOString();
}

export default function EvaluationPage() {
  const [cutoff, setCutoff] = useState("2025-06-01T00:00");
  const [k, setK] = useState(10);
  const [estimate, setEstimate] = useState(true);
  const [result, setResult] = useState<Result | null>(null);
  const run = useMutation({
    mutationFn: async (mode: "evaluate" | "acceptance"): Promise<Result> => {
      const iso = toIso(cutoff);
      if (mode === "evaluate") {
        return { kind: "evaluate", data: await api.evaluate(iso, k, estimate) };
      }
      return { kind: "acceptance", data: await api.acceptance(iso, k, estimate) };
    },
    onSuccess: setResult,
  });

  const evaluation = result
    ? result.kind === "evaluate"
      ? result.data
      : result.data.comparison.personalized
    : null;
  const acceptance = result?.kind === "acceptance" ? result.data : null;

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <p className="eyebrow">验收</p>
          <h1>时间切分离线评估</h1>
          <p className="muted">
            禁止随机切分。默认先按 cutoff 前历史重估参数，再评估之后的下一次预订。
          </p>
        </div>
      </div>

      <Card>
        <form
          className="form-grid"
          onSubmit={(event) => {
            event.preventDefault();
            run.mutate("evaluate");
          }}
        >
          <Field label="Cutoff (本地时间)" hint="只有此前的未取消预订参与估计">
            <input
              type="datetime-local"
              value={cutoff}
              onChange={(event) => setCutoff(event.target.value)}
              required
            />
          </Field>
          <Field label="Top-K" hint="NDCG@K / Hit@K，1–100">
            <input
              type="number"
              min={1}
              max={100}
              value={k}
              onChange={(event) => setK(Number(event.target.value))}
            />
          </Field>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={estimate}
              onChange={(event) => setEstimate(event.target.checked)}
            />
            先重估参数（推荐）
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" disabled={run.isPending || !cutoff}>
              {run.isPending && run.variables === "evaluate" ? "评估中…" : "离线评估"}
            </button>
            <button
              className="btn"
              type="button"
              disabled={run.isPending || !cutoff}
              onClick={() => run.mutate("acceptance")}
            >
              {run.isPending && run.variables === "acceptance" ? "对比中…" : "基线对比 + α 漂移"}
            </button>
          </div>
        </form>
        <ErrorNote error={run.error} />
      </Card>

      {result && evaluation && (
        <div className="stack">
          <div className="stat-grid">
            <Stat label="评估样本" value={evaluation.cases} hint="唯一的下一次预订" />
            <Stat
              label={`NDCG@${evaluation.k}`}
              value={formatNumber(evaluation.overall_ndcg, 4)}
              hint="主指标"
            />
            <Stat
              label={`Hit@${evaluation.k}`}
              value={formatNumber(evaluation.overall_hit, 4)}
              hint="真实酒店是否在 Top-K"
            />
            <Stat
              label="个性化样本"
              value={evaluation.personalized_cases}
              hint="有用户参数的案例"
            />
          </div>

          <Card title="分桶报告" subtitle="稀疏用户桶是核心验收对象；聚合值会掩盖冷启动失败。">
            {evaluation.buckets.length === 0 ? (
              <Empty>没有可评估样本。检查 cutoff、预订时间和酒店是否已入库。</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>预订数桶</th>
                      <th className="num">案例</th>
                      <th className="num">个性化案例</th>
                      <th>NDCG</th>
                      <th className="num">Hit</th>
                    </tr>
                  </thead>
                  <tbody>
                    {evaluation.buckets.map((bucket) => (
                      <tr key={bucket.label}>
                        <td>{bucket.label}</td>
                        <td className="num">{bucket.cases}</td>
                        <td className="num">{bucket.personalized_cases}</td>
                        <td className="bar-cell">
                          <Bar value={bucket.ndcg} />
                          <span>{formatNumber(bucket.ndcg, 4)}</span>
                        </td>
                        <td className="num">{formatNumber(bucket.hit, 4)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {evaluation.notes.length > 0 && (
              <ul className="notes">
                {evaluation.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            )}
          </Card>

          {acceptance && (
            <>
              <Card
                title="个性化 vs 群体先验"
                subtitle="同一批案例、同一 K；只有用户参数不同。"
              >
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>预订数桶</th>
                        <th className="num">案例</th>
                        <th className="num">个性化 NDCG</th>
                        <th className="num">群体先验 NDCG</th>
                        <th className="num">Δ NDCG</th>
                        <th className="num">Δ Hit</th>
                      </tr>
                    </thead>
                    <tbody>
                      {acceptance.comparison.buckets.map((bucket) => (
                        <tr key={bucket.label}>
                          <td>{bucket.label}</td>
                          <td className="num">{bucket.cases}</td>
                          <td className="num">{formatNumber(bucket.personalized_ndcg, 4)}</td>
                          <td className="num">{formatNumber(bucket.group_prior_ndcg, 4)}</td>
                          <td
                            className={`num ${
                              bucket.delta_ndcg > 0
                                ? "positive"
                                : bucket.delta_ndcg < 0
                                  ? "negative"
                                  : ""
                            }`}
                          >
                            {bucket.delta_ndcg > 0 ? "+" : ""}
                            {formatNumber(bucket.delta_ndcg, 4)}
                          </td>
                          <td
                            className={`num ${
                              bucket.delta_hit > 0
                                ? "positive"
                                : bucket.delta_hit < 0
                                  ? "negative"
                                  : ""
                            }`}
                          >
                            {bucket.delta_hit > 0 ? "+" : ""}
                            {formatNumber(bucket.delta_hit, 4)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>

              <Card
                title="α 情境漂移"
                subtitle="同一用户在高价格类型上的 α 是否系统性更高；方向正确不等于显著。"
              >
                <div className="stat-grid">
                  <Stat
                    label="多类型用户"
                    value={acceptance.alpha_drift.users_with_multiple_types}
                  />
                  <Stat label="可比较对" value={acceptance.alpha_drift.pairs} />
                  <Stat
                    label="正向对"
                    value={acceptance.alpha_drift.positive_pairs}
                    hint="高价格类型 α 更高"
                  />
                  <Stat
                    label="负向对"
                    value={acceptance.alpha_drift.negative_pairs}
                  />
                </div>
                {acceptance.alpha_drift.pair_rows.length === 0 ? (
                  <Empty>没有可比较的用户 × 类型对。</Empty>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>用户</th>
                          <th>低价格类型</th>
                          <th>高价格类型</th>
                          <th className="num">α 低</th>
                          <th className="num">α 高</th>
                          <th className="num">Δ</th>
                        </tr>
                      </thead>
                      <tbody>
                        {acceptance.alpha_drift.pair_rows.map((pair) => (
                          <tr key={`${pair.user_id}-${pair.low_type}-${pair.high_type}`}>
                            <td>{pair.user_id}</td>
                            <td>{pair.low_type}</td>
                            <td>{pair.high_type}</td>
                            <td className="num">{formatNumber(pair.low_alpha, 4)}</td>
                            <td className="num">{formatNumber(pair.high_alpha, 4)}</td>
                            <td className={`num ${pair.delta > 0 ? "positive" : pair.delta < 0 ? "negative" : ""}`}>
                              {pair.delta > 0 ? "+" : ""}
                              {formatNumber(pair.delta, 4)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {acceptance.alpha_drift.notes.length > 0 && (
                  <ul className="notes">
                    {acceptance.alpha_drift.notes.map((note) => (
                      <li key={note}>{note}</li>
                    ))}
                  </ul>
                )}
              </Card>
            </>
          )}
        </div>
      )}
    </div>
  );
}
