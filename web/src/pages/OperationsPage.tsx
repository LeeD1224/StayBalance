import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type IngestInput, type ResidualInput } from "../api";
import {
  Card,
  ErrorNote,
  Field,
  JsonBlock,
  formatNumber,
} from "../components";

export default function OperationsPage() {
  const queryClient = useQueryClient();
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: api.catalog });
  const [destination, setDestination] = useState("");
  const [priceMin, setPriceMin] = useState("");
  const [priceMax, setPriceMax] = useState("");
  const [stars, setStars] = useState("");
  const [since, setSince] = useState("");
  const [providerFile, setProviderFile] = useState("");
  const [maxPages, setMaxPages] = useState("");
  const [maxHotels, setMaxHotels] = useState("");
  const [resume, setResume] = useState(true);

  useEffect(() => {
    if (!destination && catalog.data?.items.length) {
      setDestination(catalog.data.items[0].destination_id);
    }
  }, [catalog.data, destination]);

  const ingest = useMutation({
    mutationFn: () => {
      const payload: IngestInput = {
        destination_id: destination,
        stars: stars.trim(),
        resume,
      };
      if (priceMin.trim()) payload.price_min = Number(priceMin);
      if (priceMax.trim()) payload.price_max = Number(priceMax);
      if (since.trim()) payload.updated_since = new Date(since).toISOString();
      if (providerFile.trim()) payload.provider_file = providerFile.trim();
      if (maxPages.trim()) payload.max_pages = Number(maxPages);
      if (maxHotels.trim()) payload.max_hotels = Number(maxHotels);
      return api.ingest(payload);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog"] });
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });

  const [csv, setCsv] = useState("");
  const [csvName, setCsvName] = useState("");
  const importBookings = useMutation({
    mutationFn: () => api.importBookings(csv),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog"] });
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });

  const [cutoff, setCutoff] = useState("2025-06-01T00:00");
  const [output, setOutput] = useState("tmp/staybalance-residual-model.json");
  const [negative, setNegative] = useState(2);
  const [hidden, setHidden] = useState(4);
  const [epochs, setEpochs] = useState(80);
  const [learningRate, setLearningRate] = useState(0.05);
  const [seed, setSeed] = useState(42);
  const [estimateResidual, setEstimateResidual] = useState(true);
  const residual = useMutation({
    mutationFn: () => {
      const payload: ResidualInput = {
        cutoff: new Date(cutoff).toISOString(),
        output: output.trim(),
        estimate: estimateResidual,
        negatives: negative,
        hidden,
        epochs,
        learning_rate: learningRate,
        seed,
      };
      return api.trainResidual(payload);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });

  const csvPreview = useMemo(() => {
    const lines = csv.split(/\r?\n/).filter(Boolean);
    return lines.slice(0, 4);
  }, [csv]);

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <p className="eyebrow">运营</p>
          <h1>数据与模型操作</h1>
          <p className="muted">
            所有操作会写入当前进程的 SQLite；酒店按目的地分页抓取，避免一次拉取全量。
          </p>
        </div>
      </div>

      <Card
        title="酒店增量入库"
        subtitle="供应商按目的地查询；断点保存在数据库中，重跑会续传。"
      >
        <form
          className="form-grid"
          onSubmit={(event) => {
            event.preventDefault();
            ingest.mutate();
          }}
        >
          <Field label="目的地" hint="必填；目录来自已入库数据">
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
          <Field label="星级过滤" hint="逗号分隔，例如 4,5；留空不过滤">
            <input
              value={stars}
              onChange={(event) => setStars(event.target.value)}
              placeholder="4,5"
              autoComplete="off"
            />
          </Field>
          <Field label="价格下限" hint="传给供应商的可选参数">
            <input
              type="number"
              min={0}
              value={priceMin}
              onChange={(event) => setPriceMin(event.target.value)}
              placeholder="例如 200"
            />
          </Field>
          <Field label="价格上限" hint="同上">
            <input
              type="number"
              min={0}
              value={priceMax}
              onChange={(event) => setPriceMax(event.target.value)}
              placeholder="例如 1200"
            />
          </Field>
          <Field label="更新时间起点" hint="可选；只拉取该时间后变化的酒店">
            <input
              type="datetime-local"
              value={since}
              onChange={(event) => setSince(event.target.value)}
            />
          </Field>
          <Field label="本地 JSON 文件" hint="仅 local_json 供应商；覆盖配置中的文件">
            <input
              value={providerFile}
              onChange={(event) => setProviderFile(event.target.value)}
              placeholder="/path/to/fixtures/hotels.sample.json"
              autoComplete="off"
            />
          </Field>
          <Field label="页大小预算" hint="本次最多抓取页数">
            <input
              type="number"
              min={1}
              value={maxPages}
              onChange={(event) => setMaxPages(event.target.value)}
              placeholder="默认 50"
            />
          </Field>
          <Field label="酒店数预算" hint="本次最多 upsert 的酒店数">
            <input
              type="number"
              min={1}
              value={maxHotels}
              onChange={(event) => setMaxHotels(event.target.value)}
              placeholder="默认 10000"
            />
          </Field>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={resume}
              onChange={(event) => setResume(event.target.checked)}
            />
            使用断点续传
          </label>
          <div className="form-actions">
            <button
              className="btn btn-primary"
              disabled={ingest.isPending || !destination}
            >
              {ingest.isPending ? "抓取中…" : "执行入库"}
            </button>
          </div>
        </form>
        <ErrorNote error={catalog.error || ingest.error} />
        {ingest.data && (
          <div className="result">
            <div className="result-grid">
              <b>{ingest.data.fetched}</b> 抓取 ·{" "}
              <b>{ingest.data.upserted}</b> 写入 · <b>{ingest.data.pages}</b> 页 ·{" "}
              {ingest.data.exhausted ? "已取尽" : "仍有下一页"}
            </div>
            {ingest.data.next_cursor && (
              <p className="muted">
                下一游标 <code>{ingest.data.next_cursor}</code>
              </p>
            )}
          </div>
        )}
      </Card>

      <Card
        title="预订 CSV 导入"
        subtitle="表头至少包含 user_id, hotel_id, destination_id, price, booked_at；可选 cancelled。"
      >
        <div className="form-grid">
          <Field label="选择文件" hint="文件内容会直接发送到本地服务">
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={async (event) => {
                const file = event.target.files?.[0];
                if (!file) return;
                setCsvName(file.name);
                setCsv(await file.text());
              }}
            />
          </Field>
          <div className="form-actions">
            <button
              className="btn btn-primary"
              disabled={importBookings.isPending || !csv.trim()}
              onClick={() => importBookings.mutate()}
            >
              {importBookings.isPending ? "导入中…" : "导入预订"}
            </button>
          </div>
        </div>
        {csvName && (
          <p className="muted">
            已读取 <code>{csvName}</code> · {csv.length} 字符
          </p>
        )}
        {csvPreview.length > 0 && (
          <pre className="json preview">{csvPreview.join("\n")}</pre>
        )}
        <textarea
          value={csv}
          onChange={(event) => setCsv(event.target.value)}
          placeholder={
            "user_id,hotel_id,destination_id,price,booked_at,cancelled\nu1,h1,d1,300,2025-01-01T00:00:00Z,False"
          }
          rows={5}
          spellCheck={false}
        />
        <ErrorNote error={importBookings.error} />
        {importBookings.data && (
          <div className="result">
            导入 <b>{importBookings.data.imported}</b> 条；当前总预订{" "}
            <b>{importBookings.data.total}</b> 条。
          </div>
        )}
      </Card>

      <Card
        title="残差模型训练"
        subtitle="小容量线性残差；训练完在设置里指定模型路径并启用才生效。"
      >
        <form
          className="form-grid"
          onSubmit={(event) => {
            event.preventDefault();
            residual.mutate();
          }}
        >
          <Field label="Cutoff (本地时间)" hint="只用此前的未取消预订">
            <input
              type="datetime-local"
              value={cutoff}
              onChange={(event) => setCutoff(event.target.value)}
              required
            />
          </Field>
          <Field label="模型输出路径" hint="相对路径按项目根目录解析">
            <input
              value={output}
              onChange={(event) => setOutput(event.target.value)}
              required
            />
          </Field>
          <Field label="每正例负例数" hint="PU 风格混合负例">
            <input
              type="number"
              min={1}
              value={negative}
              onChange={(event) => setNegative(Number(event.target.value))}
            />
          </Field>
          <Field label="隐藏维度" hint="容量必须小；稀疏正例下易过拟合">
            <input
              type="number"
              min={1}
              value={hidden}
              onChange={(event) => setHidden(Number(event.target.value))}
            />
          </Field>
          <Field label="Epochs">
            <input
              type="number"
              min={1}
              value={epochs}
              onChange={(event) => setEpochs(Number(event.target.value))}
            />
          </Field>
          <Field label="学习率">
            <input
              type="number"
              min={0.0001}
              step="any"
              value={learningRate}
              onChange={(event) => setLearningRate(Number(event.target.value))}
            />
          </Field>
          <Field label="随机种子">
            <input
              type="number"
              value={seed}
              onChange={(event) => setSeed(Number(event.target.value))}
            />
          </Field>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={estimateResidual}
              onChange={(event) => setEstimateResidual(event.target.checked)}
            />
            训练前先重估参数
          </label>
          <div className="form-actions">
            <button
              className="btn btn-primary"
              disabled={residual.isPending || !cutoff || !output.trim()}
            >
              {residual.isPending ? "训练中…" : "训练残差模型"}
            </button>
          </div>
        </form>
        <ErrorNote error={residual.error} />
        {residual.data && (
          <div className="stack">
            <div className="result-grid">
              <b>{residual.data.report.examples}</b> 样例 ·{" "}
              {residual.data.report.positives} 正例 ·{" "}
              {residual.data.report.negatives} 负例 · loss{" "}
              {formatNumber(residual.data.report.loss, 4)}
            </div>
            <p className="muted">
              已写入 <code>{residual.data.model}</code>。到设置页填写该路径并启用
              residual_model / residual_model_path。
            </p>
            {residual.data.report.notes.length > 0 && (
              <ul className="notes">
                {residual.data.report.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            )}
            <JsonBlock value={residual.data.config} />
          </div>
        )}
      </Card>
    </div>
  );
}
