import axios from "axios";

const BASE = "";  // Vite proxy handles /api and /outputs

export async function startProcessing({ videoFile, transcriptFile, videoUrl }) {
  const form = new FormData();
  if (videoFile) form.append("video_file", videoFile);
  if (transcriptFile) form.append("transcript_file", transcriptFile);
  if (videoUrl) form.append("video_url", videoUrl);

  const { data } = await axios.post("/api/process", form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return data; // { job_id }
}

export async function getStatus(jobId) {
  const { data } = await axios.get(`/api/status/${jobId}`);
  return data;
}

export async function requestRevision(jobId, comments) {
  const form = new FormData();
  form.append("comments", comments);
  const { data } = await axios.post(`/api/revise/${jobId}`, form);
  return data; // { job_id }
}
