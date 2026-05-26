# ProMazo Short-Form Content Agent — MVP

AI-powered pipeline that converts a long-form interview video into a branded, publish-ready ~60-second short-form clip — complete with on-screen quote overlays, a thumbnail title, TikTok caption, and hashtags.

---

## How It Works

```
Video (MP4 upload or URL) + Transcript (optional .txt)
        │
        ▼
  FFmpeg          →  extract & compress audio
        │
        ▼
  Whisper API     →  parallel chunked transcription
                     timestamped raw segments {start, end, text}
        │
        ▼
  GPT-4o-mini     →  enrich: merge fragments into complete sentences
                     remove filler words (uh, um, you know)
        │
        ▼
  GPT-4o          →  Stage 1: score 5-6 candidate moments
  GPT-4o-mini     →  Stage 2: select best 2-3 forming a narrative arc
                     (hook → insight → takeaway)
        │
        ▼
  FFmpeg + Pillow →  cut & stitch clips (≤65 s total)
                     render quote overlays + ProMazo watermark
        │
        ▼
  GPT-4o-mini     →  generate title, caption, hashtags
        │                 (runs concurrently with video processing)
        ▼
  Manager reviews →  optionally requests revision
```

---

## Prerequisites

| Requirement | Notes |
|---|---|
| **Python 3.11+** | Backend |
| **Node.js 18+** | Frontend (Vite dev server) |
| **FFmpeg** | Must be in PATH — [ffmpeg.org](https://ffmpeg.org/download.html) |
| **OpenAI API key** | Whisper + GPT-4o + GPT-4o-mini |

### Install FFmpeg

```bash
# Windows
winget install Gyan.FFmpeg

# macOS
brew install ffmpeg

# Linux
sudo apt install ffmpeg
```

Verify: `ffmpeg -version` and `ffprobe -version` should both print version info.

---

## Setup

### 1. Backend

```bash
cd backend

# Create and activate virtual environment
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS / Linux

# Install dependencies
pip install -r requirements.txt

# Configure environment
copy .env.example .env       # Windows
# cp .env.example .env       # macOS / Linux
```

Edit `.env` and set your key:

```
OPENAI_API_KEY=sk-...
UPLOAD_DIR=./uploads
OUTPUT_DIR=./outputs
```

Optional environment variables:

| Variable | Default | Description |
|---|---|---|
| `ALLOWED_ORIGINS` | `http://localhost:5173,http://localhost:3000` | Comma-separated CORS origins |
| `OUTPUT_TTL_HOURS` | `48` | Hours before output files and job records are deleted |

### 2. Frontend

There are **two frontend options** — pick one:

| Option | File | Requires Node.js? | Best for |
|---|---|---|---|
| **Standalone HTML** | `frontend/index.html` | No | Quick testing, no toolchain |
| **React + Vite SPA** | `frontend/src/` | Yes (Node 18+) | Development, component editing |

#### Option A — Standalone HTML (zero dependencies)

No install step needed. The file talks directly to the backend on `http://localhost:8000`.

Simply open `frontend/index.html` in your browser **after** the backend is running. On Windows you can double-click it, or serve it from any static file server:

```bash
# Python one-liner (any platform)
cd frontend
python -m http.server 3000
```
Then open **http://localhost:3000/index.html**.

> **CORS note**: the backend's default `ALLOWED_ORIGINS` includes `http://localhost:3000`.
> If you open the file directly via a `file://` URL, the browser will block API calls due to
> CORS. Use the Python server (or any other static server on port 3000 / 5173) instead.

#### Option B — React + Vite SPA

```bash
cd frontend
npm install
```

> **Before running**, wire the React app into Vite's entry point by adding one line to
> `frontend/index.html` just before the closing `</body>` tag (replacing the inline `<script>`
> block), or create a separate `frontend/index.react.html` that points to `src/main.jsx`.
> The `src/` components use Vite's `/api` proxy (relative URLs), so they **must** run through
> the Vite dev server to reach the backend.

---

## Running

**Terminal 1 — Backend (required for both frontend options):**
```bash
cd backend
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS / Linux

uvicorn main:app --reload --port 8000
```

**Terminal 2 — Frontend (choose one option):**

**Option A — Standalone HTML via Python static server:**
```bash
cd frontend
python -m http.server 3000
```
Open **http://localhost:3000/index.html** in your browser.

**Option B — React + Vite SPA:**
```bash
cd frontend
npm run dev
```
Open **http://localhost:5173** in your browser.
The Vite dev server proxies all `/api` and `/outputs` requests to the backend at `http://localhost:8000` automatically.

---

## Usage

1. **Upload** your MP4 video (drag & drop or browse), or switch to the **Video URL** tab and paste a direct link to an MP4 file. No file size limit.
2. Optionally attach a **TXT transcript** — the pipeline will align it to Whisper's timestamps to improve clip selection accuracy.
3. Click **Generate Short Clip**.
4. Watch real-time progress through six stages:
   - Transcribing Audio (Whisper)
   - Building Context (GPT enrichment)
   - Analyzing Best Clips (GPT-4o two-stage selection)
   - Cutting & Stitching (FFmpeg)
   - Writing Title & Caption (GPT-4o-mini)
   - Done
5. **Review** the clip in the browser, **copy** the title / caption / hashtags, and **download** the MP4.
6. Use **Request Revision** to provide written feedback — the agent re-selects and re-generates the clip without re-uploading or re-transcribing.

---

## Project Structure

```
MVP/
├── backend/
│   ├── main.py                     # FastAPI app, routes, job orchestration
│   ├── models/
│   │   └── schemas.py              # Pydantic models (JobResult, JobStatus)
│   ├── services/
│   │   ├── whisper_service.py      # Audio extraction, Whisper transcription,
│   │   │                           #   transcript enrichment, transcript correction
│   │   ├── clip_selector.py        # Two-stage GPT-4o clip selection + timestamp snapping
│   │   ├── video_processor.py      # FFmpeg cut/stitch, Pillow overlay rendering
│   │   └── content_generator.py   # GPT-4o-mini title/caption/hashtags
│   ├── utils/
│   │   ├── file_handler.py         # Upload saving, URL download
│   │   └── job_store.py            # SQLite job persistence (WAL mode)
│   ├── requirements.txt
│   ├── .env.example
│   └── .env                        # Not committed — contains API key
├── frontend/
│   ├── index.html                  # ★ Standalone HTML frontend (Option A)
│   │                               #   Vanilla JS + CDN Tailwind, no build step.
│   │                               #   Talks directly to http://localhost:8000.
│   │                               #   Also serves as Vite's entry point when
│   │                               #   running `npm run dev` (Option B).
│   ├── src/                        # React + Vite SPA (Option B)
│   │   ├── App.jsx                 #   Root component, job state machine, polling
│   │   ├── components/
│   │   │   ├── UploadSection.jsx   #   File upload / URL input / transcript attach
│   │   │   ├── ProcessingStatus.jsx#   Animated progress bar and step indicators
│   │   │   ├── ResultSection.jsx   #   Video player, metadata, revision panel
│   │   │   └── Header.jsx
│   │   ├── services/
│   │   │   └── api.js              #   axios wrappers for /api/process, /status, /revise
│   │   ├── main.jsx                #   React entry point (ReactDOM.createRoot)
│   │   └── index.css               #   Tailwind directives + custom component classes
│   ├── tailwind.config.js          # ProMazo brand color tokens (navy, gold)
│   ├── postcss.config.js
│   ├── vite.config.js              # Vite proxy: /api + /outputs → localhost:8000
│   └── package.json
└── README.md
```

---

## API Reference

| Method | Path | Body / Params | Description |
|---|---|---|---|
| `POST` | `/api/process` | multipart: `video_file` \| `video_url`, optional `transcript_file` | Start a new clip job |
| `GET` | `/api/status/{job_id}` | — | Poll job status and progress |
| `GET` | `/api/result/{job_id}` | — | Get completed job result |
| `GET` | `/api/download/{job_id}` | — | Download the final MP4 |
| `POST` | `/api/revise/{job_id}` | form: `comments` | Request a revision |
| `GET` | `/health` | — | Health check |

### Job status values

`pending` → `transcribing` → `analyzing` → `processing` → `generating` → `completed` (or `failed`)

---

## Output Files

Each job writes several files to `OUTPUT_DIR` (default `./outputs/`):

| File | Description |
|---|---|
| `{job_id}_whisper_raw.json` | Raw Whisper segments — short fragments with audio-aligned timestamps |
| `{job_id}_whisper_enriched.json` | GPT-enriched sentences — merged, filler-free, sentence-level |
| `{job_id}_transcript.json` | Combined cache (`{raw, enriched}`) — reused by revisions to skip Whisper |
| `{job_id}_final.mp4` | Finished clip with quote overlays and ProMazo watermark |

All files older than `OUTPUT_TTL_HOURS` (default 48 h) are deleted automatically by a background cleanup task.

---

## Notes & Limitations

- **Two frontends**: `frontend/index.html` is the primary standalone app (no Node.js required). `frontend/src/` is a React component rewrite that shares the same UI design and API contract but must be wired into `index.html` (add `<script type="module" src="/src/main.jsx"></script>`) before `npm run dev` will serve it instead of the standalone page.
- **Job persistence**: jobs survive server restarts via a local SQLite database (`backend/jobs.db`). For production, replace with a shared database.
- **Single process**: background tasks run within the FastAPI process. For horizontal scale, use Celery + Redis workers.
- **Video format**: MP4 (H.264) input works best with FFmpeg. Other formats accepted but may require re-encoding.
- **Text overlays**: rendered as Pillow PNGs composited via FFmpeg's overlay filter. Requires Arial (Windows) or DejaVu/Liberation fonts (Linux/macOS) for crisp rendering; falls back to PIL's built-in bitmap font otherwise.
- **Transcript alignment**: the optional TXT transcript is useful when Whisper makes recognition errors on domain-specific terms, names, or accented speech. The file must contain ≥ 5 sentences to be treated as a real transcript (shorter strings are interpreted as revision notes).
- **Clip budget**: total stitched duration is capped at 65 seconds across all selected clips.
