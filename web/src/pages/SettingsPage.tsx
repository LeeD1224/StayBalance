import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type SettingsPayload, type SettingsValue } from "../api";
import { Badge, Card, ErrorNote, Field, formatNumber } from "../components";

type FieldKind = "text" | "number" | "select" | "csv" | "features";

interface FieldDef {
  key: string;
  label: string;
  hint?: string;
  kind: FieldKind;
  step?: string;
  nullable?: boolean;
  options?: string[];
  placeholder?: string;
}

const featuresKey = "estimator_features";

const sections: { title: string; subtitle?: string; fields: FieldDef[] }[] = [
  {
    title: "供应商与抓取",
    subtitle: "酒店数据按目的地分页拉取；预算同时限制页数与酒店数。",
    fields: [
      {
        key: "provider",
        label: "供应商",
        kind: "select",
        options: ["local_json", "http"],
      },
      {
        key: "provider_endpoint",
        label: "HTTP 端点",
        kind: "text",
        nullable: true,
        placeholder: "https://api.example.com/hotels",
      },
      {
        key: "provider_local_path",
        label: "本地 JSON 路径",
        kind: "text",
        nullable: true,
        placeholder: "fixtures/hotels.sample.json",
      },
      {
        key: "provider_field_map_path",
        label: "字段映射文件",
        kind: "text",
        nullable: true,
        placeholder: "可选：字段映射 JSON",
      },
      { key: "page_size", label: "页大小", kind: "number", step: "1" },
      { key: "max_pages", label: "最大页数", kind: "number", step: "1" },
      { key: "max_hotels", label: "最大酒店数", kind: "number", step: "1" },
      {
        key: "request_timeout",
        label: "请求超时（秒）",
        kind: "number",
        step: "0.5",
      },
    ],
  },
  {
    title: "目的地类型",
    subtitle: "固定切点避免增量数据改变已有参数键；标签顺序需要与切点数 +1 对齐。",
    fields: [
      {
        key: "type_price_cutoffs",
        label: "价格切点",
        hint: "逗号分隔；例如 150, 300",
        kind: "csv",
      },
      {
        key: "type_labels",
        label: "类型标签",
        hint: "逗号分隔；数量应为切点数 + 1",
        kind: "csv",
      },
      {
        key: "unknown_type_label",
        label: "未知类型标签",
        kind: "text",
      },
      {
        key: "min_variance_reduction",
        label: "个性化触发阈值",
        hint: "后验方差相对先验的下降比例，0–1；越小越早个性化",
        kind: "number",
        step: "0.01",
      },
    ],
  },
  {
    title: "估计器",
    subtitle: "用户 × 目的地类型的分层收缩；稀疏单元会回退群体先验。",
    fields: [
      {
        key: featuresKey,
        label: "估计器特征",
        hint: "至少保留一个；特征集合与训练时一致，否则旧模型可能不兼容",
        kind: "features",
      },
      {
        key: "estimator_max_alternatives",
        label: "最多候选数",
        hint: "每次参数估计采样的候选上限；留空恢复默认",
        kind: "number",
        step: "1",
      },
      { key: "estimator_l2", label: "L2 正则", kind: "number", step: "0.01" },
      {
        key: "estimator_max_iterations",
        label: "最大迭代",
        kind: "number",
        step: "1",
      },
      {
        key: "estimator_tolerance",
        label: "收敛容差",
        kind: "number",
        step: "0.000001",
      },
      {
        key: "estimator_min_user_choices",
        label: "最少用户选择数",
        kind: "number",
        step: "1",
      },
      {
        key: "estimator_prior_var_floor",
        label: "先验方差下限",
        kind: "number",
        step: "0.0001",
      },
      {
        key: "estimator_random_seed",
        label: "随机种子",
        kind: "number",
        step: "1",
      },
      {
        key: "residual_model_path",
        label: "残差模型路径",
        hint: "路径存在即启用；留空关闭残差链",
        kind: "text",
        nullable: true,
        placeholder: "tmp/staybalance-residual-model.json",
      },
    ],
  },
];

const allFields = sections.flatMap((section) => section.fields);

function textValue(value: SettingsPayload["values"][string]): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

function buildValues(data: SettingsPayload) {
  const values: Record<string, string> = {};
  for (const def of allFields) {
    values[def.key] = textValue(data.values[def.key]);
  }
  return values;
}

function canonicalFeatures(data: SettingsPayload): string[] {
  const raw = data.values[featuresKey];
  const selected = new Set(Array.isArray(raw) ? raw.map(String) : []);
  return data.options.features.filter((name) => selected.has(name));
}

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [values, setValues] = useState<Record<string, string>>({});
  const [initialValues, setInitialValues] = useState<Record<string, string>>({});
  const [features, setFeatures] = useState<string[]>([]);
  const [initialFeatures, setInitialFeatures] = useState<string[]>([]);
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!settings.data) return;
    const nextValues = buildValues(settings.data);
    const nextFeatures = canonicalFeatures(settings.data);
    setValues(nextValues);
    setInitialValues(nextValues);
    setFeatures(nextFeatures);
    setInitialFeatures(nextFeatures);
  }, [settings.data]);

  const save = useMutation({
    mutationFn: (payload: { set: Record<string, SettingsValue>; unset: string[] }) =>
      api.patchSettings(payload.set, payload.unset),
    onSuccess: (data) => {
      queryClient.setQueryData(["settings"], data);
      queryClient.invalidateQueries({ queryKey: ["status"] });
      setLocalError(null);
    },
  });

  const dirty =
    JSON.stringify(values) !== JSON.stringify(initialValues) ||
    JSON.stringify(features) !== JSON.stringify(initialFeatures);

  function collect(): { set: Record<string, SettingsValue>; unset: string[] } {
    const set: Record<string, SettingsValue> = {};
    const unset: string[] = [];
    for (const def of allFields) {
      if (def.kind === "features") continue;
      const raw = (values[def.key] ?? "").trim();
      const initialRaw = (initialValues[def.key] ?? "").trim();
      if (raw === initialRaw) continue;
      if (!raw) {
        if (def.nullable) {
          unset.push(def.key);
          continue;
        }
        throw new Error(`${def.label}不能为空`);
      }
      if (def.kind === "number") {
        const number = Number(raw);
        if (!Number.isFinite(number)) throw new Error(`${def.label}必须是数字`);
        set[def.key] = number;
        continue;
      }
      if (def.key === "type_price_cutoffs") {
        const parts = raw.split(",").map((part) => Number(part.trim()));
        if (parts.some((part) => !Number.isFinite(part))) {
          throw new Error("价格切点必须是逗号分隔的数字");
        }
        set[def.key] = parts;
        continue;
      }
      if (def.key === "type_labels") {
        const parts = raw
          .split(",")
          .map((part) => part.trim())
          .filter(Boolean);
        if (parts.length === 0) throw new Error("类型标签不能为空");
        set[def.key] = parts;
        continue;
      }
      set[def.key] = raw;
    }
    if (JSON.stringify(features) !== JSON.stringify(initialFeatures)) {
      if (features.length === 0) throw new Error("估计器特征不能为空");
      set[featuresKey] = features;
    }
    if (Object.keys(set).length === 0 && unset.length === 0) {
      throw new Error("没有需要保存的改动");
    }
    return { set, unset };
  }

  function submit() {
    try {
      setLocalError(null);
      save.mutate(collect());
    } catch (error) {
      setLocalError(error instanceof Error ? error.message : String(error));
    }
  }

  function resetOverrides() {
    if (!settings.data) return;
    if (!window.confirm("移除所有设置覆盖，恢复环境变量与默认值？此操作可撤销，但不会保留旧覆盖。")) {
      return;
    }
    save.mutate({ set: {}, unset: settings.data.editable });
  }

  if (settings.error) return <ErrorNote error={settings.error} />;
  if (settings.isLoading || !settings.data) {
    return <div className="loading">读取设置…</div>;
  }
  const data = settings.data;

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <p className="eyebrow">设置</p>
          <h1>运行参数</h1>
          <p className="muted">
            覆盖写入 <code>{data.config_path}</code>；存储、数据库路径与供应商凭据只能由环境变量提供。
          </p>
        </div>
        <div className="page-actions">
          <button
            className="btn"
            type="button"
            onClick={resetOverrides}
            disabled={save.isPending || data.editable.length === 0}
          >
            恢复默认覆盖
          </button>
          <button
            className="btn btn-primary"
            type="button"
            onClick={submit}
            disabled={save.isPending || !dirty}
          >
            {save.isPending ? "保存中…" : "保存改动"}
          </button>
        </div>
      </div>

      <Card title="不可编辑的运行项" subtitle="由环境变量决定，避免 UI 误改凭据或存储位置。">
        <dl className="kv">
          <div>
            <dt>存储</dt>
            <dd>{String(data.values.storage ?? "—")}</dd>
          </div>
          <div>
            <dt>数据库路径</dt>
            <dd>
              <code>{String(data.values.db_path ?? "—")}</code>
            </dd>
          </div>
          <div>
            <dt>供应商令牌</dt>
            <dd>
              <Badge ok={data.provider_token_set}>
                {data.provider_token_set ? "已配置" : "未配置"}
              </Badge>{" "}
              <span className="muted">STAYBALANCE_PROVIDER_TOKEN</span>
            </dd>
          </div>
          <div>
            <dt>静态参数</dt>
            <dd className="muted">STAYBALANCE_PROVIDER_STATIC_PARAMS</dd>
          </div>
        </dl>
      </Card>

      <Card title="覆盖项" subtitle="只展示已保存的覆盖，不包含环境变量与令牌。">
        {Object.keys(data.overrides).length === 0 ? (
          <p className="muted">当前没有覆盖项，全部使用默认值或环境变量。</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>字段</th>
                  <th>值</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(data.overrides).map(([key, value]) => (
                  <tr key={key}>
                    <td>
                      <code>{key}</code>
                    </td>
                    <td>
                      <code>
                        {Array.isArray(value) ? value.join(", ") : String(value)}
                      </code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {sections.map((section) => (
        <Card key={section.title} title={section.title} subtitle={section.subtitle}>
          <div className="form-grid">
            {section.fields.map((def) => {
              if (def.kind === "features") return null;
              const value = values[def.key] ?? "";
              return (
                <Field key={def.key} label={def.label} hint={def.hint} wide={def.kind === "csv"}>
                  {def.kind === "select" ? (
                    <select
                      value={value}
                      onChange={(event) =>
                        setValues((previous) => ({ ...previous, [def.key]: event.target.value }))
                      }
                    >
                      {def.options?.map((option) => (
                        <option key={option} value={option}>
                          {option}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type={def.kind === "number" ? "number" : "text"}
                      step={def.step}
                      value={value}
                      placeholder={def.placeholder}
                      onChange={(event) =>
                        setValues((previous) => ({ ...previous, [def.key]: event.target.value }))
                      }
                      autoComplete="off"
                      spellCheck={false}
                    />
                  )}
                </Field>
              );
            })}
          </div>
          {section.fields.some((def) => def.key === featuresKey) && (
            <div className="checkbox-grid">
              {data.options.features.map((name) => (
                <label key={name} className="checkbox">
                  <input
                    type="checkbox"
                    checked={features.includes(name)}
                    onChange={(event) =>
                      setFeatures((previous) =>
                        data.options.features.filter((feature) =>
                          feature === name ? event.target.checked : previous.includes(feature),
                        ),
                      )
                    }
                  />
                  {name}
                </label>
              ))}
            </div>
          )}
        </Card>
      ))}

      <div className="note note-info">
        特征列表使用上面的复选框；其余 CSV 字段用逗号分隔。保存后设置覆盖立即对下一次请求生效，已加载的
        App 不会热重建。
      </div>
      <ErrorNote error={localError || save.error} />
      {save.isSuccess && <div className="note note-ok">设置已保存。</div>}
      <Card title="说明" subtitle="设置边界">
        <ul className="notes">
          <li>
            残差模型没有独立开关：<code>residual_model_path</code> 指向存在文件时自动启用；清空则回退纯线性打分。
          </li>
          <li>
            供应商凭据、静态参数、存储与数据库路径属于环境变量，不在设置覆盖内，避免泄漏与重启后状态不一致。
          </li>
          <li>
            估计器特征顺序由服务端统一；这里只控制启用集合。当前选择数：
            <strong>{features.length}</strong> / {data.options.features.length}
          </li>
          <li>
            价格切点与类型标签属于版本化基线，改动会让已有参数键对不上新类型；一次上线前固定值。
          </li>
        </ul>
      </Card>
      <div className="muted small">
        可编辑字段 {data.editable.length} 个 · 当前覆盖 {Object.keys(data.overrides).length} 个 ·
        阈值 {formatNumber(Number(values.min_variance_reduction), 2)}
      </div>
    </div>
  );
}
