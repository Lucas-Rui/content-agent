const STEPS = [
  { key: "pending",      label: "Uploading",               icon: "📤" },
  { key: "transcribing", label: "Transcribing Audio",       icon: "🎙️" },
  { key: "analyzing",   label: "Analyzing Best Clip",      icon: "🧠" },
  { key: "processing",  label: "Cutting & Stitching",      icon: "✂️" },
  { key: "generating",  label: "Writing Title & Caption",  icon: "✍️" },
  { key: "completed",   label: "Done!",                    icon: "✅" },
];

const STATUS_ORDER = STEPS.map((s) => s.key);

export default function ProcessingStatus({ job }) {
  const currentIdx = STATUS_ORDER.indexOf(job.status);

  return (
    <div className="max-w-xl mx-auto text-center">
      <div className="mb-8">
        <div className="text-5xl mb-4 animate-bounce">
          {STEPS[currentIdx]?.icon ?? "⚙️"}
        </div>
        <h2 className="text-2xl font-bold text-promazo-navy mb-1">
          {STEPS[currentIdx]?.label ?? "Processing"}
        </h2>
        <p className="text-slate-500 text-sm">{job.message}</p>
      </div>

      {/* Progress bar */}
      <div className="w-full bg-slate-200 rounded-full h-3 mb-6 overflow-hidden">
        <div
          className="bg-promazo-navy h-3 rounded-full transition-all duration-700 ease-out progress-animated"
          style={{ width: `${job.progress}%` }}
        />
      </div>

      {/* Step indicators */}
      <div className="flex justify-between items-start px-2">
        {STEPS.slice(0, -1).map((step, idx) => {
          const done = idx < currentIdx;
          const active = idx === currentIdx;
          return (
            <div key={step.key} className="flex flex-col items-center gap-1 flex-1">
              <div
                className={`w-7 h-7 rounded-full text-xs flex items-center justify-center font-semibold transition-all duration-300 ${
                  done
                    ? "bg-promazo-navy text-white"
                    : active
                    ? "bg-promazo-gold text-white ring-4 ring-promazo-gold/30"
                    : "bg-slate-200 text-slate-400"
                }`}
              >
                {done ? "✓" : idx + 1}
              </div>
              <span
                className={`text-xs leading-tight text-center hidden sm:block ${
                  active ? "text-promazo-navy font-semibold" : "text-slate-400"
                }`}
              >
                {step.label.split(" ")[0]}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
