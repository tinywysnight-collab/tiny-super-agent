interface CacheUsage {
  cached_input: number | null;
  uncached_input: number | null;
  cache_partial: boolean;
}

export interface ModelUsage extends CacheUsage {
  model: string;
  requests: number;
  calls: number;
  input: number | null;
  output: number | null;
  priced_calls: number;
  estimated_usd: number | null;
}

export interface Usage extends CacheUsage {
  model_requests: number;
  requests_complete: boolean;
  model_calls: number;
  tool_calls: number;
  total: number | null;
  partial: boolean;
  priced_calls: number;
  estimated_usd: number | null;
  models: ModelUsage[];
  pricing_basis: string;
}
