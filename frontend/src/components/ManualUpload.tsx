import { useState, useRef } from 'react';
import './Styles.css';

interface Props {
  onUpload: (formData: FormData) => Promise<void>;
  disabled: boolean;
}

export default function ManualUpload({ onUpload, disabled }: Props) {
  const [make, setMake] = useState('');
  const [model, setModel] = useState('');
  const [year, setYear] = useState('');
  const [market, setMarket] = useState('North America'); // Default
  const [source, setSource] = useState('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    if (!selectedFile) {
      alert('Please select a PDF file');
      return;
    }

    const formData = new FormData();
    formData.append('file', selectedFile);
    formData.append('make', make);
    formData.append('model', model);
    formData.append('year', year);
    formData.append('market', market);
    formData.append('source', source);

    await onUpload(formData);
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      // Validate PDF
      if (!file.type.includes('pdf')) {
        alert('Only PDF files are allowed');
        return;
      }

      // Size limit (10MB)
      if (file.size > 10 * 1024 * 1024) {
        alert('File size exceeds 10MB limit');
        return;
      }

      setSelectedFile(file);
    }
  };

  const handleRemoveFile = () => {
    setSelectedFile(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  return (
    <div className="manual-upload">
      <div className="upload-header">
        <h1>Upload Owner Manual</h1>
        <p className="subtitle">Enter your car details and upload the PDF</p>
      </div>

      <form onSubmit={handleSubmit} className="upload-form">
        <div className="form-group">
          <label htmlFor="make">Make <span className="required">*</span></label>
          <input
            id="make"
            type="text"
            placeholder="e.g., Suzuki"
            value={make}
            onChange={(e) => setMake(e.target.value)}
            required
          />
        </div>

        <div className="form-group">
          <label htmlFor="model">Model <span className="required">*</span></label>
          <input
            id="model"
            type="text"
            placeholder="e.g., WagonR"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            required
          />
        </div>

        <div className="form-row">
          <div className="form-group">
            <label htmlFor="year">Year <span className="required">*</span></label>
            <input
              id="year"
              type="text"
              placeholder="e.g., 2020"
              value={year}
              onChange={(e) => setYear(e.target.value)}
              required
            />
          </div>

          <div className="form-group">
            <label htmlFor="market">Market</label>
            <select
              id="market"
              value={market}
              onChange={(e) => setMarket(e.target.value)}
            >
              <option value="North America">North America</option>
              <option value="Europe">Europe</option>
              <option value="Asia">Asia</option>
              <option value="Other">Other</option>
            </select>
          </div>
        </div>

        <div className="form-group">
          <label htmlFor="source">Source URL (optional)</label>
          <input
            id="source"
            type="url"
            placeholder="https://manufacturer.com/manual"
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
        </div>

        <div className="file-upload-group">
          <label>PDF File <span className="required">*</span></label>
          <input
            type="file"
            accept=".pdf"
            ref={fileInputRef}
            onChange={handleFileChange}
            style={{ display: 'none' }}
          />
          <button
            type="button"
            className="file-upload-btn"
            onClick={() => fileInputRef.current?.click()}
          >
            {selectedFile ? selectedFile.name : 'Choose PDF'}
          </button>
          {selectedFile && (
            <button
              type="button"
              className="remove-file-btn"
              onClick={handleRemoveFile}
            >
              Remove
            </button>
          )}
          {!selectedFile && (
            <p className="file-info">Select a PDF file (Max 10MB)</p>
          )}
        </div>

        <button
          type="submit"
          className="upload-submit-btn"
          disabled={disabled}
        >
          {disabled ? 'Uploading...' : 'Upload & Index'}
        </button>
      </form>
    </div>
  );
}
