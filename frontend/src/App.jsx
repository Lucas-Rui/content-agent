import { useCallback, useEffect, useRef, useState } from "react";
import Header from "./components/Header.jsx";
import ProcessingStatus from "./components/ProcessingStatus.jsx";
import ResultSection from "./components/ResultSection.jsx";
import UploadSection from "./components/UploadSection.jsx";
import { getStatus, requestRevision, startProcessing } from "./services/api.js";

const POLL_INTERVAL_MS = 2500;

export default function App() {
  // "upload" | "processing" | "completed" | "error"
  const [stage, setStage] = useState("upload");
  const [jobData, setJobData] = useState(null);
  const [error, setError] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const pollRef = useRef(null);

  function stopPolling() {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }

  const startPolling = useCallback((jobId) => {
    stopPolling();
    pollRef.current = setInterval(async () => {
      try {
        const status = await getStatus(jobId);
        setJobData(status);

        if (status.status === "completed") {
          stopPolling();
          setStage("completed");
        } else if (status.status === "failed") {
          stopPolling();
          setError(status.error || "Processing failed. Please try again.");
          setStage("error");
        }
      } catch (err) {
        stopPolling();
        setError("Lost connection to the server. Please refresh and try again.");
        setStage("error");
      }
    }, POLL_INTERVAL_MS);
  }, []);

  useEffect(() => () => stopPolling(), []);

  async function handleSubmit({ videoFile, transcriptFile, videoUrl }) {
    setIsSubmitting(true);
    setError(null);
    try {
      const { job_id } = await startProcessing({ videoFile, transcriptFile, videoUrl });
      setJobData({ job_id, status: "pending", progress: 0, message: "Starting..." });
      setStage("processing");
      startPolling(job_id);
    } catch (err) {
      setError(
        err.response?.data?.detail ||
          "Failed to start processing. Is the backend running?"
      );
      setStage("error");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleRevise(jobId, comments) {
    try {
      const { job_id: newJobId } = await requestRevision(jobId, comments);
      setJobData({ job_id: newJobId, status: "pending", progress: 0, message: "Starting revision..." });
      setStage("processing");
      startPolling(newJobId);
    } catch (err) {
      alert(err.response?.data?.detail || "Failed to start revision.");
    }
  }

  function handleStartOver() {
    stopPolling();
    setJobData(null);
    setError(null);
    setStage("upload");
  }

  return (
    <div className="min-h-screen flex flex-col">
      <Header />

      <main className="flex-1 px-4 py-10">
        {stage === "upload" && (
          <UploadSection onSubmit={handleSubmit} isLoading={isSubmitting} />
        )}

        {stage === "processing" && jobData && (
          <div className="flex items-center justify-center min-h-64">
            <ProcessingStatus job={jobData} />
          </div>
        )}

        {stage === "completed" && jobData && (
          <ResultSection
            job={jobData}
            onRevise={handleRevise}
            onStartOver={handleStartOver}
          />
        )}

        {stage === "error" && (
          <div className="max-w-xl mx-auto text-center">
            <div className="card border-red-200 bg-red-50 mb-6">
              <div className="text-4xl mb-3">❌</div>
              <h2 className="text-xl font-bold text-red-700 mb-2">
                Something went wrong
              </h2>
              <p className="text-red-600 text-sm">{error}</p>
            </div>
            <button onClick={handleStartOver} className="btn-primary">
              Try Again
            </button>
          </div>
        )}
      </main>

      <footer className="border-t border-slate-200 py-4 text-center text-xs text-slate-400">
        ProMazo Content Agent &mdash; Powered by OpenAI
      </footer>
    </div>
  );
}
