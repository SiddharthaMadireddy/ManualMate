const API_BASE_URL = 'http://127.0.0.1:8000';

const api = {
  // Health check
  async health() {
    const response = await fetch(`${API_BASE_URL}/health`);
    if (!response.ok) {
      throw new Error('Health check failed');
    }
    return response.json();
  },

  // List all manuals
  async getManuals(): Promise<import('./types').Manual[]> {
    const response = await fetch(`${API_BASE_URL}/manuals`);
    if (!response.ok) {
      throw new Error('Failed to load manuals');
    }
    return response.json();
  },

  // Upload a PDF manual
  async uploadManual(formData: FormData): Promise<import('./types').UploadResponse> {
    const response = await fetch(`${API_BASE_URL}/upload-pdf`, {
      method: 'POST',
      body: formData,
    });

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || 'Upload failed');
    }

    return response.json();
  },

  // Ask a question about the manual
  async askQuestion(question: string, manualId?: number): Promise<import('./types').ChatResponse> {
    const response = await fetch(`${API_BASE_URL}/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ question, manual_id: manualId }),
    });

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || 'Failed to get answer');
    }

    return response.json();
  },
};

export default api;
