export interface Manual {
  manual_id: number;
  make: string;
  model: string;
  year: string;
  market: string;
  source: string;
  created_at: string;
  sections_count: number;
}

export interface ChatRequest {
  question: string;
  manual_id?: number;
}

export interface ChatResponse {
  answer: string;
  sources: Array<{
    page: number;
    text: string;
    heading?: string;
    warnings?: string;
    full_content?: string;
  }>;
  confidence: number;
}

export interface UploadResponse {
  status: string;
  message: string;
  manual_id: number;
  sections_count: number;
  make: string;
  model: string;
  year: string;
  market: string;
  source?: string;
  created_at?: string;
}
