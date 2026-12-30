import { useState, useRef, useEffect } from 'react';
import './Styles.css';

interface Manual {
  manual_id: number;
  make: string;
  model: string;
  year: string;
}

interface Props {
  messages: Array<{role: string; content: string}>;
  onSendMessage: (question: string) => void;
  manual: Manual | null;
  loading: boolean;
}

export default function ChatInterface({ messages, onSendMessage, manual, loading }: Props) {
  const [input, setInput] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Auto-scroll to bottom
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || loading) return;

    onSendMessage(input.trim());
    setInput('');
  };

  return (
    <div className="chat-container">
      {/* Manual Header */}
      <div className="chat-header">
        <h1>Chat About Your Manual</h1>
        {manual && (
          <p className="manual-info">
            {manual.year} {manual.make} {manual.model}
          </p>
        )}
      </div>

      {/* Message List */}
      <div className="messages-list">
        {messages.length === 0 && (
          <div className="no-messages">
            <p>Ask a question about your manual:</p>
            <p className="suggestions">
              "How do I start the engine?"<br />
              "What's the maintenance schedule?"<br />
              "Where are the buttons located?"
            </p>
          </div>
        )}

        {messages.map((msg, index) => (
          <div key={index} className={`message ${msg.role}`}>
            <div className="message-content">{msg.content}</div>
          </div>
        ))}

        {loading && (
          <div className="message assistant">
            <div className="message-content loading">
              <span className="dot"></span>
              <span className="dot"></span>
              <span className="dot"></span>
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Input Area */}
      <form onSubmit={handleSubmit} className="chat-input-area">
        <input
          type="text"
          placeholder="Ask a question about the manual..."
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={loading}
          className="chat-input"
        />
        <button
          type="submit"
          disabled={!input.trim() || loading}
          className="send-btn"
        >
          Send
        </button>
      </form>
    </div>
  );
}
