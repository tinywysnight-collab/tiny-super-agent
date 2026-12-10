export interface ModelUsage {
  model: string;
  requests: number;
  calls: number;
  input: number | null;
  output: number | null;
  cached_input: number;
  priced_calls: number;
  estimated_usd: number | null;
}

export interface Usage {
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
