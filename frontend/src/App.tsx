import { useState, useEffect } from 'react';
import './App.css';

// Components
import CarSelection from './components/CarSelection';
import ManualUpload from './components/ManualUpload';
import ChatInterface from './components/ChatInterface';
import LoadingScreen from './components/LoadingScreen';
import PdfViewer from './components/PdfViewer';

// Types
import type { Manual } from './types';

// API Service
import api from './api';

function App() {
  const [activeTab, setActiveTab] = useState<'select' | 'upload' | 'chat' | 'pdf'>('select');
  const [selectedManual, setSelectedManual] = useState<Manual | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [messages, setMessages] = useState<Array<{role: string; content: string}>>([]);
  const [manuals, setManuals] = useState<Manual[]>([]);

  // Load manuals on mount
  useEffect(() => {
    loadManuals();
  }, []);

  // Load manuals from API
  const loadManuals = async () => {
    try {
      const data = await api.getManuals();
      setManuals(data);
    } catch (error) {
      console.error('Failed to load manuals:', error);
    }
  };

  // Handle manual selection
  const handleManualSelect = (manual: Manual) => {
    setSelectedManual(manual);
    setActiveTab('chat');
  };

  // Handle new manual upload
  const handleUpload = async (formData: FormData): Promise<void> => {
    setIsLoading(true);
    try {
      const response = await api.uploadManual(formData);
      const newManual: Manual = {
        manual_id: response.manual_id,
        make: response.make,
        model: response.model,
        year: response.year,
        market: response.market,
        source: '',
        created_at: new Date().toISOString(),
        sections_count: response.sections_count,
      };

      setManuals([...manuals, newManual]);
      setSelectedManual(newManual);
      setActiveTab('chat');
      setMessages([]);
    } catch (error) {
      console.error('Upload failed:', error);
      alert('Upload failed. Please try again.');
      throw error;
    } finally {
      setIsLoading(false);
    }
  };

  // Handle chat message
  const handleChat = async (question: string) => {
    if (!selectedManual) return;

    const userMessage = { role: 'user' as const, content: question };
    setMessages(prev => [...prev, userMessage]);

    try {
      const response = await api.askQuestion(question, selectedManual.manual_id);
      setMessages(prev => [...prev, {
        role: 'assistant' as const,
        content: response.answer
      }]);
    } catch (error) {
      console.error('Chat failed:', error);
      setMessages(prev => [...prev, {
        role: 'assistant' as const,
        content: 'Sorry, I encountered an error. Please try again.'
      }]);
    }
  };

  // Render based on active tab
  const renderContent = () => {
    switch (activeTab) {
      case 'select':
        return <CarSelection
          manuals={manuals}
          onManualSelect={handleManualSelect}
        />;
      case 'upload':
        return <ManualUpload
          onUpload={handleUpload}
          disabled={isLoading}
        />;
      case 'chat':
        return <ChatInterface
          messages={messages}
          onSendMessage={handleChat}
          manual={selectedManual}
          loading={isLoading}
        />;
      case 'pdf':
        return selectedManual ? (
          <PdfViewer
            source={selectedManual.source}
            manualId={selectedManual.manual_id}
            loading={isLoading}
          />
        ) : null;
      default:
        return null;
    }
  };

  return (
    <div className="app-container">
      {isLoading && <LoadingScreen />}

      {/* Main Content */}
      <div className="main-content">
        {renderContent()}
      </div>

      {/* Mobile Snackbar for PDF */}
      {activeTab === 'pdf' && selectedManual && (
        <button
          className="close-pdf-btn"
          onClick={() => setActiveTab('chat')}
        >
          Close
        </button>
      )}
    </div>
  );
}

export default App;
