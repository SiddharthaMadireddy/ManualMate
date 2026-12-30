import { useState } from 'react';

interface Props {
  source: string;
  manualId?: number;
  loading: boolean;
}

export default function PdfViewer({ source }: Props) {
  const [iframeLoaded, setIframeLoaded] = useState(false);

  // Create a simple viewer using PDF.js if possible, or iframe as fallback
  if (!source) {
    return (
      <div className="pdf-viewer-overlay">
        <div className="pdf-content">
          <p>No PDF source available</p>
        </div>
      </div>
    );
  }

  return (
    <div className="pdf-viewer-overlay">
      <iframe
        src={source}
        title="Manual PDF"
        className="pdf-iframe"
        frameBorder="0"
        onLoad={() => setIframeLoaded(true)}
      />
      {/* Loading indicator */}
      {!iframeLoaded && (
        <div className="pdf-loading">
          <div className="loading-spinner"></div>
          <p>Loading PDF...</p>
        </div>
      )}
      {/* Close button */}
      <button
        className="close-pdf"
        onClick={() => {}}
      >
        ✕
      </button>
    </div>
  );
}
