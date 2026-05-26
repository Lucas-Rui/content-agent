export default function Header() {
  return (
    <header className="bg-promazo-navy shadow-md">
      <div className="max-w-6xl mx-auto px-6 py-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-promazo-gold flex items-center justify-center">
            <span className="text-white font-bold text-base leading-none">P</span>
          </div>
          <div>
            <span className="text-white font-bold text-xl tracking-tight">ProMazo</span>
            <span className="text-promazo-gold-light font-medium text-sm ml-2 opacity-90">
              Content Agent
            </span>
          </div>
        </div>
        <p className="text-slate-300 text-sm hidden sm:block">
          AI-powered short-form clips from executive interviews
        </p>
      </div>
    </header>
  );
}
