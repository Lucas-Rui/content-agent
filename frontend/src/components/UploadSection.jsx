import { useRef, useState } from "react";

export default function UploadSection({ onSubmit, isLoading }) {
  const [mode, setMode] = useState("file"); // "file" | "url"
  const [videoFile, setVideoFile] = useState(null);
  const [transcriptFile, setTranscriptFile] = useState(null);
  const [videoUrl, setVideoUrl] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const [fileError, setFileError] = useState(null);

  const videoInputRef = useRef(null);
  const transcriptInputRef = useRef(null);

  function setVideoFileChecked(file) {
    if (!file) return;
    setFileError(null);
    setVideoFile(file);
  }

  function handleVideoDrop(e) {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file && file.type.startsWith("video/")) {
      setVideoFileChecked(file);
    }
  }

  function handleSubmit(e) {
    e.preventDefault();
    if (mode === "file" && !videoFile) return;
    if (mode === "url" && !videoUrl.trim()) return;

    onSubmit({
      videoFile: mode === "file" ? videoFile : null,
      transcriptFile,
      videoUrl: mode === "url" ? videoUrl.trim() : null,
    });
  }

  const canSubmit =
    !isLoading &&
    ((mode === "file" && videoFile) || (mode === "url" && videoUrl.trim()));

  return (
    <div className="max-w-2xl mx-auto">
      <div className="text-center mb-8">
        <h1 className="text-3xl font-bold text-promazo-navy mb-2">
          Create Your Short-Form Clip
        </h1>
        <p className="text-slate-500 text-base">
          Upload an interview video and let AI find the best 60-second moment
          for TikTok.
        </p>
      </div>

      {/* Mode tabs */}
      <div className="flex rounded-lg border border-slate-200 overflow-hidden mb-6 bg-white">
        {["file", "url"].map((m) => (
          <button
            key={m}
            onClick={() => { setMode(m); setFileError(null); }}
            className={`flex-1 py-3 text-sm font-medium transition-colors duration-150 ${
              mode === m
                ? "bg-promazo-navy text-white"
                : "text-slate-500 hover:bg-slate-50"
            }`}
          >
            {m === "file" ? "Upload File" : "Video URL"}
          </button>
        ))}
      </div>

      <form onSubmit={handleSubmit} className="space-y-5">
        {mode === "file" ? (
          /* Drop zone */
          <div
            className={`card border-2 border-dashed cursor-pointer transition-colors duration-200 ${
              dragOver
                ? "border-promazo-gold bg-amber-50"
                : videoFile
                ? "border-promazo-navy bg-blue-50"
                : "border-slate-300 hover:border-promazo-navy-light"
            }`}
            onClick={() => videoInputRef.current?.click()}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
            onDragLeave={() => setDragOver(false)}
            onDrop={handleVideoDrop}
          >
            <input
              ref={videoInputRef}
              type="file"
              accept="video/mp4,video/*"
              className="hidden"
              onChange={(e) => setVideoFileChecked(e.target.files[0] || null)}
            />
            <div className="text-center py-6">
              <div className="text-4xl mb-3">{videoFile ? "🎬" : "📹"}</div>
              {videoFile ? (
                <div>
                  <p className="font-semibold text-promazo-navy">{videoFile.name}</p>
                  <p className="text-sm text-slate-400 mt-1">
                    {(videoFile.size / 1024 / 1024).toFixed(1)} MB — click to change
                  </p>
                </div>
              ) : (
                <div>
                  <p className="font-medium text-slate-600">
                    Drag &amp; drop your MP4 here
                  </p>
                  <p className="text-sm text-slate-400 mt-1">or click to browse</p>
                </div>
              )}
            </div>
          </div>
        ) : (
          /* URL input */
          <div className="card">
            <label className="block text-sm font-semibold text-slate-700 mb-2">
              Video URL
            </label>
            <input
              type="url"
              value={videoUrl}
              onChange={(e) => setVideoUrl(e.target.value)}
              placeholder="https://example.com/interview.mp4"
              className="input-field"
            />
            <p className="text-xs text-slate-400 mt-2">
              Direct link to an MP4 video file
            </p>
          </div>
        )}

        {fileError && (
          <p className="text-sm text-red-600 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
            {fileError}
          </p>
        )}

        {/* Optional transcript */}
        <div className="card">
          <div className="flex items-center justify-between mb-2">
            <label className="text-sm font-semibold text-slate-700">
              Transcript{" "}
              <span className="font-normal text-slate-400">(optional .txt)</span>
            </label>
            {transcriptFile && (
              <button
                type="button"
                onClick={() => setTranscriptFile(null)}
                className="text-xs text-slate-400 hover:text-red-500 transition-colors"
              >
                Remove
              </button>
            )}
          </div>
          {transcriptFile ? (
            <div className="flex items-center gap-2 text-sm text-promazo-navy bg-blue-50 rounded-lg px-3 py-2">
              <span>📄</span>
              <span className="font-medium">{transcriptFile.name}</span>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => transcriptInputRef.current?.click()}
              className="w-full border border-dashed border-slate-300 rounded-lg py-3 text-sm
                         text-slate-400 hover:border-promazo-navy-light hover:text-promazo-navy
                         transition-colors duration-150"
            >
              + Add transcript for better clip selection
            </button>
          )}
          <input
            ref={transcriptInputRef}
            type="file"
            accept=".txt,text/plain"
            className="hidden"
            onChange={(e) => setTranscriptFile(e.target.files[0] || null)}
          />
        </div>

        <button
          type="submit"
          disabled={!canSubmit}
          className="btn-primary w-full text-base py-4"
        >
          {isLoading ? "Starting..." : "Generate Short Clip"}
        </button>
      </form>
    </div>
  );
}
