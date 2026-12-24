import { readBarcodes } from "https://cdn.jsdelivr.net/npm/zxing-wasm@3.1.9/dist/es/reader/index.js";

const MANIFEST = "snippets.json";
const CODE_PREFIX = "MC";
const SCAN_INTERVAL_MS = 80;
const READER_OPTIONS = { formats: ["Aztec"], tryHarder: true, maxNumberOfSymbols: 1 };

const widget = document.getElementById("widget");
const video = document.getElementById("camera");
const snapshot = document.getElementById("snapshot");
const playButton = document.getElementById("play-button");
const controls = document.getElementById("controls");
const replayButton = document.getElementById("replay-button");
const scanButton = document.getElementById("scan-button");
const statusEl = document.getElementById("status");
const startButton = document.getElementById("start-button");

const frame = document.createElement("canvas");
const frameCtx = frame.getContext("2d", { willReadFrequently: true });

let state = "scanning";
let stream = null;
let audio = null;
let audioUrl = null;
let bundleFailed = false;
const bundle = loadBundle().catch((e) => {
  bundleFailed = true;
  console.error("[bundle]", e);
  setStatus("Could not download the songs", true);
  return null;
});

function setStatus(msg, isError = false) {
  statusEl.textContent = msg;
  statusEl.classList.toggle("error", isError);
}

/** Registers the service worker and waits briefly for it to take control, so the bundle download is cached. */
async function serviceWorkerReady() {
  if (!("serviceWorker" in navigator)) return;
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

/**
 * Downloads the snippet bundle, returning the clips keyed by card id as
 * [offset, length] pairs and the bundle as a Blob.
 */
async function loadBundle() {
  await serviceWorkerReady();
  const manifest = await (await fetch(MANIFEST, { cache: "no-cache" })).json();
  const res = await fetch(manifest.bin);
  if (!res.ok) throw new Error(`${manifest.bin}: HTTP ${res.status}`);
  const total = Number(res.headers.get("content-length")) || 0;
  const reader = res.body.getReader();
  const chunks = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    received += value.length;
    if (state === "scanning") {
      const of = total ? ` of ${(total / 1e6).toFixed(0)}` : "";
      setStatus(`Downloading songs… ${(received / 1e6).toFixed(0)}${of} MB`);
    }
  }
  if (state === "scanning") setStatus("Point your camera at a card");
  return { clips: manifest.clips, blob: new Blob(chunks) };
}

async function startScanner() {
  state = "scanning";
  stopAudio();
  widget.classList.remove("loaded");
  controls.classList.remove("active");
  playButton.dataset.playing = "false";
  if (!bundleFailed) setStatus("Point your camera at a card");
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

/** Parses a card code, returning its id or null if it is not a card. */
function cardId(text) {
  if (!text.startsWith(CODE_PREFIX)) return null;
  const id = text.slice(CODE_PREFIX.length);
  return /^\d+$/.test(id) ? String(Number(id)) : null;
}

async function scan() {
  if (state !== "scanning") return;
  if (video.readyState >= 2) {
    const { x, y, w, h } = visibleRect();
    frame.width = w;
    frame.height = h;
    frameCtx.drawImage(video, x, y, w, h, 0, 0, w, h);
    try {
      const [hit] = await readBarcodes(frameCtx.getImageData(0, 0, w, h), READER_OPTIONS);
      const id = hit && cardId(hit.text);
      if (id !== null && state === "scanning") {
        onCard(id);
        return;
      }
    } catch (e) {
      console.error("[scan]", e);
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

async function onCard(id) {
  state = "loading";
  snapshot.width = frame.width;
  snapshot.height = frame.height;
  snapshot.getContext("2d").drawImage(frame, 0, 0);
  widget.classList.add("loaded");
  playButton.style.visibility = "hidden";
  if (!bundleFailed) setStatus("Downloading songs…");

  const songs = await bundle;
  const clip = songs && songs.clips[id];
  if (!clip) {
    setStatus(songs ? "This card isn't in the song list" : "Could not download the songs", true);
    controls.classList.add("active");
    replayButton.disabled = true;
    return;
  }
  const [offset, length] = clip;
  audioUrl = URL.createObjectURL(songs.blob.slice(offset, offset + length, "audio/mp4"));
  audio = new Audio(audioUrl);
  audio.addEventListener("play", () => { playButton.dataset.playing = "true"; });
  audio.addEventListener("pause", () => { playButton.dataset.playing = "false"; });
  audio.addEventListener("ended", () => { playButton.dataset.playing = "false"; });
  state = "ready";
  playButton.style.visibility = "visible";
  replayButton.disabled = false;
  controls.classList.add("active");
  setStatus("Tap play to listen");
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
