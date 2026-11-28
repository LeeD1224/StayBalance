export class ApiError extends Error {
  status: number;
  code: string;
  field?: string;
  line?: number;

  constructor(
    status: number,
    payload: { code?: string; message?: string; field?: string; line?: number },
  ) {
    super(payload.message || `HTTP ${status}`);
    this.status = status;
    this.code = payload.code || "http_error";
    this.field = payload.field;
    this.line = payload.line;
  }
}

const BASE = "/api/v1";

function isErrorPayload(value: unknown): value is { error: Record<string, unknown> } {
  if (!value || typeof value !== "object" || !("error" in value)) return false;
  return typeof value.error === "object" && value.error !== null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });
  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const error = isErrorPayload(payload) ? payload.error : {};
    throw new ApiError(response.status, {
      code: typeof error.code === "string" ? error.code : undefined,
      message: typeof error.message === "string" ? error.message : undefined,
      field: typeof error.field === "string" ? error.field : undefined,
      line: typeof error.line === "number" ? error.line : undefined,
    });
  }
  return payload as T;
}

function json(method: string, body: unknown): RequestInit {
  return { method, body: JSON.stringify(body) };
}

export interface StatusPayload {
  server_time: string;
  storage: string;
  db_path: string;
  provider: { kind: string; available: boolean };
  residual_model: { path: string | null; active: boolean };
  counts: {
    hotels: number;
    bookings: number;
    destinations: number;
    params: number;
    priors: number;
  };
}

export interface CatalogItem {
  destination_id: string;
  type: string;
  hotels: number;
  median_price: number;
  chain_ratio: number;
}

export interface RecommendationItem {
  hotel_id: string;
  name: string;
  price: number | null;
  price_min: number | null;
  price_med: number | null;
  price_max: number | null;
  star: number | null;
  score: number;
  price_percentile: number;
  source: string;
  top_reasons: [string, number][];
}

export interface RecommendationPayload {
  user_id: string;
  destination_id: string;
  destination_type: string;
  personalized: boolean;
  candidate_count: number;
  applied_adjusters: string[];
  items: RecommendationItem[];
}

export interface EvaluationBucket {
  label: string;
  cases: number;
  ndcg: number;
  hit: number;
  personalized_cases: number;
}

export interface EvaluationPayload {
  cutoff: string;
  k: number;
  cases: number;
  overall_ndcg: number;
  overall_hit: number;
  personalized_cases: number;
  buckets: EvaluationBucket[];
  notes: string[];
}

export interface ComparisonBucket {
  label: string;
  cases: number;
  personalized_ndcg: number;
  group_prior_ndcg: number;
  delta_ndcg: number;
  personalized_hit: number;
  group_prior_hit: number;
  delta_hit: number;
  personalized_cases: number;
}

export interface ComparisonPayload {
  cutoff: string;
  k: number;
  cases: number;
  personalized: EvaluationPayload;
  group_prior: EvaluationPayload;
  buckets: ComparisonBucket[];
  notes: string[];
}

export interface AlphaObservation {
  user_id: string;
  destination_type: string;
  alpha: number;
  alpha_var: number;
  personalized: boolean;
}

export interface AlphaPair {
  user_id: string;
  low_type: string;
  high_type: string;
  low_alpha: number;
  high_alpha: number;
  delta: number;
}

export interface AlphaDriftPayload {
  users_with_multiple_types: number;
  pairs: number;
  positive_pairs: number;
  negative_pairs: number;
  zero_pairs: number;
  observations: AlphaObservation[];
  pair_rows: AlphaPair[];
  notes: string[];
}

export interface AcceptancePayload {
  comparison: ComparisonPayload;
  alpha_drift: AlphaDriftPayload;
}

export type SettingsValue = string | number | string[] | number[] | null;
export type SettingsValues = Record<string, SettingsValue>;

export interface SettingsPayload {
  config_path: string;
  values: Record<string, SettingsValue>;
  overrides: Record<string, SettingsValue>;
  editable: string[];
  provider_token_set: boolean;
  options: {
    storage: string[];
    provider: string[];
    features: string[];
  };
}

export interface IngestPayload {
  pages: number;
  fetched: number;
  upserted: number;
  exhausted: boolean;
  next_cursor: string | null;
}

export interface ResidualPayload {
  model: string;
  report: {
    cutoff: string;
    bookings: number;
    examples: number;
    positives: number;
    negatives: number;
    hidden: number;
    epochs: number;
    loss: number;
    notes: string[];
  };
  config: Record<string, unknown>;
}

export interface IngestInput {
  destination_id: string;
  price_min?: number;
  price_max?: number;
  stars: string;
  updated_since?: string;
  provider_file?: string;
  resume: boolean;
  max_pages?: number;
  max_hotels?: number;
}

export interface ResidualInput {
  cutoff: string;
  output: string;
  estimate: boolean;
  negatives: number;
  hidden: number;
  epochs: number;
  learning_rate: number;
  seed: number;
}

export const api = {
  status: () => request<StatusPayload>("/status"),
  catalog: () => request<{ items: CatalogItem[] }>("/catalog"),
  settings: () => request<SettingsPayload>("/settings"),
  patchSettings: (set: Record<string, SettingsValue>, unset: string[]) =>
    request<SettingsPayload>("/settings", json("PATCH", { set, unset })),
  recommend: (userId: string, destinationId: string, k: number) => {
    const query = new URLSearchParams({
      user_id: userId,
      destination_id: destinationId,
      k: String(k),
    });
    return request<RecommendationPayload>(`/recommend?${query}`);
  },
  estimate: (cutoff: string) =>
    request<Record<string, unknown>>(
      "/estimate",
      json("POST", { cutoff, replace: true }),
    ),
  evaluate: (cutoff: string, k: number, estimate: boolean) =>
    request<EvaluationPayload>(
      "/evaluate",
      json("POST", { cutoff, k, estimate }),
    ),
  acceptance: (cutoff: string, k: number, estimate: boolean) =>
    request<AcceptancePayload>(
      "/acceptance",
      json("POST", { cutoff, k, estimate }),
    ),
  ingest: (input: IngestInput) =>
    request<IngestPayload>("/ingest", json("POST", input)),
  importBookings: (csv: string) =>
    request<{ imported: number; total: number }>("/bookings/import", {
      method: "POST",
      body: csv,
      headers: { "Content-Type": "text/csv" },
    }),
  trainResidual: (input: ResidualInput) =>
    request<ResidualPayload>("/residual/train", json("POST", input)),
};
