interface LoadingScreenProps {
  message?: string;
}

export default function LoadingScreen({ message = 'Processing...' }: LoadingScreenProps) {
  const stages = ['Uploading', 'Reading', 'Indexing', 'Ready'];

  return (
    <div className="loading-screen">
      <div className="loading-content">
        <h2>{message}</h2>
        <div className="loading-spinner"></div>
        <div className="stages">
          {stages.map((stage, index) => (
            <div key={index} className={`stage ${index < 4 ? 'active' : ''}`}>
              <div className="dot"></div>
              <span>{stage}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
