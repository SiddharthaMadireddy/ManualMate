import { useState } from 'react';
import './Styles.css';

interface Manual {
  manual_id: number;
  make: string;
  model: string;
  year: string;
  market: string;
  source: string;
  created_at: string;
  sections_count: number;
}

interface Props {
  manuals: Manual[];
  onManualSelect: (manual: Manual) => void;
}

export default function CarSelection({ manuals, onManualSelect }: Props) {
  const [search, setSearch] = useState('');

  // Filter manuals
  const filteredManuals = manuals.filter(manual =>
    manual.make.toLowerCase().includes(search.toLowerCase()) ||
    manual.model.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <div className="car-selection">
      <div className="selection-header">
        <h1>Select Your Car</h1>
        <p className="subtitle">Choose a manual from your library or upload a new one</p>
      </div>

      {/* Search */}
      <div className="search-box">
        <input
          type="text"
          placeholder="Search by make or model..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="search-input"
        />
      </div>

      {/* Loaded Manuals */}
      {manuals.length > 0 && (
        <div className="manual-list">
          <h2>Your Manuals</h2>

          {filteredManuals.map((manual) => (
            <button
              key={manual.manual_id}
              className="manual-card"
              onClick={() => onManualSelect(manual)}
            >
              <h3 className="manual-title">
                {manual.year} {manual.make} {manual.model}
              </h3>
              <p className="manual-market">{manual.market}</p>
              <p className="manual-meta">
                {manual.sections_count} sections • {new Date(manual.created_at).toLocaleDateString()}
              </p>
              <button className="select-btn">Select</button>
            </button>
          ))}

          {filteredManuals.length === 0 && (
            <p className="no-results">No manuals match your search.</p>
          )}
        </div>
      )}

      {/* Upload CTA */}
      <div className="upload-section">
        <div className="upload-cta">
          <h2>No manual yet?</h2>
          <p>Upload an owner manual to get started with AI-powered Q&A</p>
          <button
            onClick={() => window.location.hash = '#upload'}
            className="upload-btn primary"
          >
            Upload PDF
          </button>
        </div>
      </div>
    </div>
  );
}
