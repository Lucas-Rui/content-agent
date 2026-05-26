import { useState } from "react";

function CopyButton({ text }) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  return (
    <button
      onClick={handleCopy}
      className="text-xs text-promazo-navy-light hover:text-promazo-navy font-medium transition-colors"
    >
      {copied ? "Copied!" : "Copy"}
    </button>
  );
}

export default function ResultSection({ job, onRevise, onStartOver }) {
  const videoSrc = job.video_url;

  const fullCaption =
    job.caption +
    "\n\n" +
    (job.hashtags || []).map((h) => `#${h}`).join(" ");

  return (
    <div className="max-w-5xl mx-auto space-y-6">
      {/* Success banner */}
      <div className="bg-green-50 border border-green-200 rounded-xl px-5 py-4 flex items-center gap-3">
        <span className="text-2xl">🎉</span>
        <div>
          <p className="font-semibold text-green-800">Your clip is ready!</p>
          <p className="text-sm text-green-600">
            Review the content below. You can request revisions or download it directly.
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Left: Video player */}
        <div className="space-y-4">
          <div className="card p-0 overflow-hidden">
            <video
              src={videoSrc}
              controls
              className="w-full rounded-xl bg-black"
              style={{ maxHeight: "400px" }}
            />
          </div>
          <a
            href={videoSrc}
            download={`promazo_clip_${job.job_id.slice(0, 8)}.mp4`}
            className="btn-primary w-full block text-center"
          >
            Download Clip
          </a>
          <button onClick={onStartOver} className="btn-secondary w-full">
            Start Over
          </button>
        </div>

        {/* Right: Metadata */}
        <div className="space-y-4">
          {/* Thumbnail title */}
          <div className="card">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-xs font-bold uppercase tracking-widest text-slate-400">
                Thumbnail Title
              </h3>
              <CopyButton text={job.title || ""} />
            </div>
            <p className="text-promazo-navy font-bold text-lg leading-snug">
              {job.title}
            </p>
          </div>

          {/* Caption */}
          <div className="card">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-xs font-bold uppercase tracking-widest text-slate-400">
                Caption
              </h3>
              <CopyButton text={fullCaption} />
            </div>
            <p className="text-slate-700 text-sm leading-relaxed whitespace-pre-line">
              {job.caption}
            </p>
          </div>

          {/* Hashtags */}
          <div className="card">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-xs font-bold uppercase tracking-widest text-slate-400">
                Hashtags
              </h3>
              <CopyButton
                text={(job.hashtags || []).map((h) => `#${h}`).join(" ")}
              />
            </div>
            <div className="flex flex-wrap gap-2">
              {(job.hashtags || []).map((tag) => (
                <span
                  key={tag}
                  className="bg-promazo-navy/10 text-promazo-navy text-xs font-medium
                             px-3 py-1 rounded-full"
                >
                  #{tag}
                </span>
              ))}
            </div>
          </div>

          {/* Key quotes on-screen */}
          <div className="card">
            <h3 className="text-xs font-bold uppercase tracking-widest text-slate-400 mb-3">
              On-Screen Quotes
            </h3>
            <ol className="space-y-2">
              {(job.key_quotes || []).map((q, i) => (
                <li key={i} className="flex gap-3 text-sm">
                  <span className="shrink-0 w-5 h-5 rounded-full bg-promazo-gold text-white
                                   text-xs flex items-center justify-center font-bold mt-0.5">
                    {i + 1}
                  </span>
                  <span className="text-slate-700 leading-relaxed italic">"{q}"</span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      </div>

      {/* Revision panel */}
      <RevisionPanel jobId={job.job_id} onRevise={onRevise} />
    </div>
  );
}

function RevisionPanel({ jobId, onRevise }) {
  const [comments, setComments] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleRevise() {
    if (!comments.trim() || isSubmitting) return;
    setIsSubmitting(true);
    try {
      await onRevise(jobId, comments.trim());
    } finally {
      setIsSubmitting(false);
      setComments("");
    }
  }

  return (
    <div className="card border-dashed border-2 border-slate-200">
      <h3 className="font-semibold text-slate-700 mb-1">Request Revision</h3>
      <p className="text-sm text-slate-400 mb-3">
        Send feedback to the agent — it will re-select and re-generate the clip.
      </p>
      <textarea
        value={comments}
        onChange={(e) => setComments(e.target.value)}
        placeholder="e.g. Focus more on the leadership advice around minute 12. Make the caption more casual."
        rows={3}
        className="input-field resize-none mb-3"
      />
      <button
        onClick={handleRevise}
        disabled={!comments.trim() || isSubmitting}
        className="btn-gold"
      >
        {isSubmitting ? "Submitting..." : "Request Revision"}
      </button>
    </div>
  );
}
