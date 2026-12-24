import { decode } from "./cqr.js";
import { SAMPLE_RATE, splitLevels, toWav } from "./snac.js";

const ORT_URL = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.20.1/dist/";
const MODEL_DIR = "models/";
const MODEL_FILE = "snac_decoder.onnx";
const MODEL_DATA = ["snac_decoder.0.data", "snac_decoder.1.data"];
const SCAN_INTERVAL_MS = 80;
const PARAMS = new URLSearchParams(location.search);
const DEBUG = PARAMS.has("debug");
const FORCED_BACKEND = PARAMS.get("backend");
const FORCED_THREADS = Number(PARAMS.get("threads")) || 0;
const CRASHED_KEY = "music-app-2:crashed-backends";
const PENDING_KEY = "music-app-2:pending-backend";

const widget = document.getElementById("widget");
const video = document.getElementById("camera");
const snapshot = document.getElementById("snapshot");
const playButton = document.getElementById("play-button");
const controls = document.getElementById("controls");
const replayButton = document.getElementById("replay-button");
const scanButton = document.getElementById("scan-button");
const statusEl = document.getElementById("status");
const overlay = document.getElementById("overlay");
const saveFrameButton = document.getElementById("save-frame");
const startButton = document.getElementById("start-button");

const frame = document.createElement("canvas");
const frameCtx = frame.getContext("2d", { willReadFrequently: true });

let state = "scanning";
let stream = null;
let audio = null;
let audioUrl = null;
let modelFailed = false;
let backend = "";
let decodeSummary = "";
let pendingTier = null;
const session = loadModel().catch((e) => {
  modelFailed = true;
  console.error("[model]", e);
  setStatus("Could not load the decoder", true);
  return null;
});

function setStatus(msg, isError = false) {
  statusEl.textContent = msg;
  statusEl.classList.toggle("error", isError);
}

/**
 * Registers the service worker, except on development hosts (localhost or a bare
 * IP), whose self-signed certificates the worker's own fetches do not trust;
 * there any existing registration is removed and the page reloaded once.
 */
async function serviceWorkerReady() {
  if (!("serviceWorker" in navigator)) return;
  if (/^(localhost|[\d.]+|\[[\da-f:]+\])$/i.test(location.hostname)) {
    const registrations = await navigator.serviceWorker.getRegistrations();
    await Promise.all(registrations.map((r) => r.unregister()));
    if (navigator.serviceWorker.controller) location.reload();
    return;
  }
  try {
    await navigator.serviceWorker.register("./serviceworker.js");
  } catch (e) {
    console.warn("[sw] registration failed", e);
    return;
  }
  if (navigator.serviceWorker.controller) return;
  await new Promise((resolve) => {
    navigator.serviceWorker.addEventListener("controllerchange", resolve, { once: true });
    setTimeout(resolve, 3000);
  });
}

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.crossOrigin = "anonymous";
    script.src = src;
    script.onload = resolve;
    script.onerror = () => reject(new Error(`failed to load ${src}`));
    document.head.appendChild(script);
  });
}

async function fetchBytes(url, onProgress) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  const reader = res.body.getReader();
  const chunks = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    received += value.length;
    onProgress(value.length);
  }
  const out = new Uint8Array(received);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.length;
  }
  return out;
}

/**
 * Returns the backend configurations to try, fastest first, skipping any that
 * previously crashed the page.
 */
function backendTiers() {
  const threads = self.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1;
  if (FORCED_BACKEND || FORCED_THREADS) {
    return [{ provider: FORCED_BACKEND || "wasm", threads: FORCED_THREADS || threads }];
  }
  const tiers = [];
  if (navigator.gpu) tiers.push({ provider: "webgpu", threads });
  if (threads > 1) tiers.push({ provider: "wasm", threads });
  tiers.push({ provider: "wasm", threads: 1 });
  if (PARAMS.has("reset")) localStorage.removeItem(CRASHED_KEY);
  const crashed = JSON.parse(localStorage.getItem(CRASHED_KEY) || "[]");
  const usable = tiers.filter((t) => !crashed.includes(tierKey(t)));
  return usable.length ? usable : tiers.slice(-1);
}

function tierKey(tier) {
  return `${tier.provider}-${tier.threads}`;
}

/**
 * Marks the backend left pending by the previous load as crashed. A browser that
 * kills the page for memory runs no handlers, so the marker survives only then.
 */
function recordCrash() {
  const pending = localStorage.getItem(PENDING_KEY);
  if (!pending) return;
  const crashed = JSON.parse(localStorage.getItem(CRASHED_KEY) || "[]");
  localStorage.setItem(CRASHED_KEY, JSON.stringify([...new Set([...crashed, pending])]));
  localStorage.removeItem(PENDING_KEY);
}

const releaseTier = () => localStorage.removeItem(PENDING_KEY);
addEventListener("pagehide", releaseTier);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") releaseTier();
  else if (pendingTier) localStorage.setItem(PENDING_KEY, pendingTier);
});

/**
 * Loads the decoder on the fastest backend that has not crashed this page
 * before: WebGPU, then multithreaded WebAssembly, then single-threaded.
 */
async function loadModel() {
  await serviceWorkerReady();
  recordCrash();
  const tiers = backendTiers();
  const gpu = tiers[0].provider === "webgpu";
  const step = (msg) => {
    console.info(`[model] ${msg}`);
    if (DEBUG && state === "scanning") setStatus(msg);
  };
  step(`loading onnxruntime (${gpu ? "webgpu" : "wasm"} build)`);
  await loadScript(`${ORT_URL}${gpu ? "ort.webgpu.min.js" : "ort.min.js"}`);
  const ort = window.ort;
  ort.env.wasm.wasmPaths = ORT_URL;
  ort.env.wasm.numThreads = tiers[0].threads;

  let loaded = 0;
  const progress = (n) => {
    loaded += n;
    if (state === "scanning") setStatus(`Loading decoder… ${(loaded / 1e6).toFixed(0)} MB`);
  };
  const [model, ...data] = await Promise.all(
    [MODEL_FILE, ...MODEL_DATA].map((f) => fetchBytes(MODEL_DIR + f, progress)),
  );
  const externalData = MODEL_DATA.map((path, i) => ({ path, data: data[i] }));
  // The thread count cannot change after the runtime starts, so the fallback keeps it.
  const attempts = [tiers[0]];
  if (gpu) attempts.push({ provider: "wasm", threads: tiers[0].threads });
  for (const tier of attempts) {
    const { provider } = tier;
    step(`creating ${provider} session (${tier.threads} thread(s), isolated: ${self.crossOriginIsolated})`);
    pendingTier = tierKey(tier);
    localStorage.setItem(PENDING_KEY, pendingTier);
    try {
      const created = await ort.InferenceSession.create(model, { executionProviders: [provider], externalData });
      backend = provider === "wasm" ? `wasm, ${tier.threads} thread(s)` : provider;
      if (state === "scanning") setStatus(DEBUG ? `Decoder ready (${backend}, skipped ${localStorage.getItem(CRASHED_KEY) || "none"})` : "Point your camera at a card");
      return created;
    } catch (e) {
      console.warn(`[model] ${provider} failed`, e);
    }
  }
  releaseTier();
  throw new Error("no backend could load the decoder");
}

async function startScanner() {
  state = "scanning";
  stopAudio();
  widget.classList.remove("loaded");
  controls.classList.remove("active");
  playButton.dataset.playing = "false";
  if (!modelFailed) setStatus("Point your camera at a card");
  if (!stream) {
    if (!navigator.mediaDevices) {
      setStatus("Camera needs HTTPS", true);
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: "environment",
          width: { ideal: 1920 },
          height: { ideal: 1080 },
          advanced: [{ focusMode: "continuous" }],
        },
        audio: false,
      });
    } catch (e) {
      console.error("[camera]", e);
      setStatus(`Camera unavailable: ${e.name}`, true);
      startButton.hidden = false;
      return;
    }
    video.muted = true;
    video.srcObject = stream;
  }
  try {
    await video.play();
  } catch (e) {
    console.error("[camera]", e);
    setStatus("Tap to start the camera", true);
    startButton.hidden = false;
    return;
  }
  startButton.hidden = true;
  scan();
}

/** Returns the centred region of the video frame that the widget shows. */
function visibleRect() {
  const { videoWidth: vw, videoHeight: vh } = video;
  const aspect = widget.clientWidth / widget.clientHeight;
  const w = Math.round(Math.min(vw, vh * aspect));
  const h = Math.round(Math.min(vh, vw / aspect));
  return { x: (vw - w) / 2, y: (vh - h) / 2, w, h };
}

function scan() {
  if (state !== "scanning") return;
  if (video.readyState >= 2) {
    const { x, y, w, h } = visibleRect();
    frame.width = w;
    frame.height = h;
    frameCtx.drawImage(video, x, y, w, h, 0, 0, w, h);
    const info = {};
    let result = null;
    try {
      result = decode(frameCtx.getImageData(0, 0, w, h), info);
      if (DEBUG) showDiagnostics(info);
    } catch (e) {
      console.error("[scan]", e);
      if (DEBUG) setStatus(`Scan error: ${e.message}`, true);
    }
    if (result) {
      onCard(result.payload);
      return;
    }
  }
  setTimeout(scan, SCAN_INTERVAL_MS);
}

/** Focuses the camera on the tapped point where the device exposes focus control. */
async function focusAt(event) {
  if (state !== "scanning" || !stream) return;
  const rect = widget.getBoundingClientRect();
  const u = (event.clientX - rect.left) / rect.width;
  const v = (event.clientY - rect.top) / rect.height;

  const ring = document.createElement("div");
  ring.className = "focus-ring";
  ring.style.left = `${u * 100}%`;
  ring.style.top = `${v * 100}%`;
  widget.appendChild(ring);
  ring.addEventListener("animationend", () => ring.remove());

  const track = stream.getVideoTracks()[0];
  const caps = track.getCapabilities ? track.getCapabilities() : {};
  const modes = caps.focusMode || [];
  if (!modes.includes("single-shot") && !modes.includes("continuous")) {
    setStatus("This camera doesn't support tap to focus");
    return;
  }
  const { x, y, w, h } = visibleRect();
  const point = { x: (x + u * w) / video.videoWidth, y: (y + v * h) / video.videoHeight };
  try {
    await track.applyConstraints({
      advanced: [{ pointsOfInterest: [point], focusMode: modes.includes("single-shot") ? "single-shot" : "continuous" }],
    });
  } catch (e) {
    console.warn("[focus]", e);
  }
}

widget.addEventListener("click", focusAt);

function showDiagnostics(info) {
  overlay.width = frame.width;
  overlay.height = frame.height;
  const ctx = overlay.getContext("2d");
  ctx.lineWidth = Math.max(2, frame.width / 300);
  for (const f of info.finders) {
    ctx.strokeStyle = info.triple && info.triple.includes(f) ? "#3f3" : "#fa3";
    ctx.beginPath();
    ctx.arc(f.x, f.y, 3.5 * f.size, 0, 2 * Math.PI);
    ctx.stroke();
  }
  const parts = [`${video.videoWidth}x${video.videoHeight}`, `finders ${info.finders.length}`];
  if (info.triple) {
    parts.push(`${info.unit.toFixed(1)} px/module`, `~${info.estimate.cols.toFixed(0)}x${info.estimate.rows.toFixed(0)}`);
    const best = info.candidates.reduce((a, b) => (b.calibration > a.calibration ? b : a), info.candidates[0]);
    if (best) parts.push(`${best.cols}x${best.rows} align ${best.aligned ? "yes" : "no"} cal ${best.calibration.toFixed(2)}`);
    if (info.blocks) parts.push(`RS ${info.blocks.failed}/${info.blocks.total} failed`);
  } else {
    parts.push("no triple");
  }
  setStatus(parts.join(" · "));
}

saveFrameButton.hidden = !DEBUG;
saveFrameButton.addEventListener("click", () => {
  const { x, y, w, h } = visibleRect();
  const shot = document.createElement("canvas");
  shot.width = w;
  shot.height = h;
  const ctx = shot.getContext("2d");
  ctx.drawImage(video, x, y, w, h, 0, 0, w, h);
  ctx.strokeStyle = "#f0f";
  ctx.lineWidth = 2;
  ctx.strokeRect(0.12 * w, 0.12 * h, 0.76 * w, 0.76 * h);
  ctx.fillStyle = "#f0f";
  ctx.font = `${Math.round(w / 30)}px sans-serif`;
  ctx.fillText(`video ${video.videoWidth}x${video.videoHeight} widget ${widget.clientWidth}x${widget.clientHeight}`, 10, h - 10);
  shot.toBlob((blob) => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `frame-${Date.now()}.png`;
    link.click();
  });
});

async function onCard(payload) {
  const levels = splitLevels(payload);
  if (!levels) {
    setStatus("Not a music card", true);
    setTimeout(scan, 1500);
    return;
  }
  state = "decoding";
  snapshot.width = frame.width;
  snapshot.height = frame.height;
  snapshot.getContext("2d").drawImage(frame, 0, 0);
  video.pause();
  widget.classList.add("loaded");
  playButton.style.visibility = "hidden";
  setStatus(modelFailed ? "Could not load the decoder" : "Decoding…", modelFailed);

  try {
    const decoder = await session;
    if (!decoder) throw new Error("decoder unavailable");
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const feeds = {};
    levels.forEach((codes, i) => {
      feeds[`codes_${i}`] = new window.ort.Tensor("int64", BigInt64Array.from(codes, BigInt), [1, codes.length]);
    });
    const started = performance.now();
    const { pcm } = await decoder.run(feeds);
    decodeSummary = `${(pcm.data.length / SAMPLE_RATE).toFixed(1)} s decoded in ${((performance.now() - started) / 1000).toFixed(1)} s (${backend})`;
    console.info(`[decode] ${decodeSummary}`);
    audioUrl = URL.createObjectURL(toWav(pcm.data, SAMPLE_RATE));
    pendingTier = null;
    releaseTier();
  } catch (e) {
    console.error("[decode]", e);
    releaseTier();
    setStatus("Could not decode this card", true);
    controls.classList.add("active");
    replayButton.disabled = true;
    return;
  }

  audio = new Audio(audioUrl);
  audio.addEventListener("play", () => { playButton.dataset.playing = "true"; });
  audio.addEventListener("pause", () => { playButton.dataset.playing = "false"; });
  audio.addEventListener("ended", () => { playButton.dataset.playing = "false"; });
  state = "ready";
  playButton.style.visibility = "visible";
  replayButton.disabled = false;
  controls.classList.add("active");
  setStatus(DEBUG ? decodeSummary : "Tap play to listen");
}

function stopAudio() {
  if (audio) {
    audio.pause();
    audio = null;
  }
  if (audioUrl) {
    URL.revokeObjectURL(audioUrl);
    audioUrl = null;
  }
}

async function play() {
  try {
    await audio.play();
    setStatus("");
  } catch (e) {
    setStatus("Playback blocked", true);
  }
}

playButton.addEventListener("click", () => {
  if (!audio) return;
  if (audio.paused) play();
  else audio.pause();
});

replayButton.addEventListener("click", () => {
  if (!audio) return;
  audio.currentTime = 0;
  play();
});

scanButton.addEventListener("click", startScanner);

startButton.addEventListener("click", (event) => {
  event.stopPropagation();
  startScanner();
});
