/**
 * Proctors one viva in the student's browser: camera (on-device face detection), tab and window
 * focus, full screen, copy/paste and a second screen. Events go to the server in small batches;
 * a snapshot is attached only to camera events, so teachers can check a flag isn't a false alarm.
 *
 * Every 15 s a heartbeat goes over the viva's WebSocket saying whether proctoring is actually working
 * (camera, face detector, tab visible, frames analysed). The server measures coverage from these, so
 * proctoring that stops or is blocked shows up for the teacher instead of looking like a clean viva.
 *
 * Where the subject uses voice and photo checks and the student agreed to them, the server also asks for
 * a photo at random moments (answerPhotoRequest) and compares the photos after the viva.
 *
 * Nothing here ends the viva. The student gets a calm warning; the teacher gets the events. In a subject
 * set to required proctoring the server holds back the next question until heartbeats show it working.
 */
import { api, ApiError, type ProctorEventIn, type ProctorKind } from "@/lib/api";
import type { ProctorHeartbeat } from "@/lib/ws";
import { FaceRules, WARNING_TEXT, type ConditionEnd, type ConditionStart } from "./rules";

export interface ProctorWarning {
  id: number;
  kind: ProctorKind;
  message: string;
}

export interface ProctorStatus {
  camera: "starting" | "on" | "off";
  /** False when the face model could not load; browser checks still run. */
  detector: boolean;
  faces: number | null;
  fullscreen: boolean;
}

interface Options {
  sessionId: string;
  onWarning?: (warning: ProctorWarning) => void;
  onStatus?: (status: ProctorStatus) => void;
  /** Delivers heartbeats to the server (over the viva WebSocket). */
  sendHeartbeat?: (heartbeat: ProctorHeartbeat) => void;
}

/** Must be called from a click handler (browsers refuse full screen otherwise). */
export function enterFullscreen() {
  if (document.fullscreenEnabled && !document.fullscreenElement) {
    void document.documentElement.requestFullscreen().catch(() => {});
  }
}

const DETECT_EVERY_MS = 250;
const FLUSH_EVERY_MS = 4000;
const BATCH_SIZE = 20; // server accepts up to 25
const MAX_QUEUE = 200;
const MAX_SNAPSHOTS = 30; // server keeps at most 40
const SNAPSHOT_GAP_MS = 20_000; // per kind
const BLUR_MIN_MS = 2000;
const COPY_GAP_MS = 5000;
const KEEPALIVE_BYTES = 60_000; // browsers cap keepalive bodies at 64 KB
const HEARTBEAT_EVERY_MS = 15_000; // the server expects one at least every 40 s

const PHOTO_WIDTH = 640;
const PHOTO_MAX_B64 = 260_000; // the server accepts JPEGs up to 200 KB
const PHOTO_RETRY_MS = 2000;

const newRunId = () =>
  globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

export class ProctorSession {
  readonly stream: Promise<MediaStream | null>;
  private resolveStream!: (s: MediaStream | null) => void;
  private readonly startedAt = performance.now();
  private readonly rules = new FaceRules();
  private readonly video = document.createElement("video");
  private readonly queue: ProctorEventIn[] = [];
  private readonly pendingSnapshots = new Map<string, string>(); // condition kind -> snapshot at start
  private readonly lastSnapshotAt = new Map<string, number>();
  private snapshots = 0;
  private warningId = 0;
  private status: ProctorStatus = { camera: "starting", detector: false, faces: null, fullscreen: false };
  private cameraStream: MediaStream | null = null;
  private detectTimer: ReturnType<typeof setInterval> | null = null;
  private flushTimer: ReturnType<typeof setInterval> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private readonly runId = newRunId();
  // Frames analysed since the last heartbeat, and those showing exactly one face
  private frames = 0;
  private faceFrames = 0;
  private flushing: Promise<void> | null = null;
  private hiddenAt: number | null = null;
  private blurAt: number | null = null;
  private hiddenDuringBlur = false;
  private lastCopyAt = -Infinity;
  private stopped = false;
  private rejected = false; // server refused (viva over / not ours): stop sending
  private readonly cleanups: (() => void)[] = [];

  constructor(private readonly opts: Options) {
    this.stream = new Promise((resolve) => (this.resolveStream = resolve));
    this.video.muted = true;
    this.video.playsInline = true;
  }

  private now() {
    return Math.round(performance.now() - this.startedAt);
  }

  private setStatus(patch: Partial<ProctorStatus>) {
    this.status = { ...this.status, ...patch };
    this.opts.onStatus?.(this.status);
  }

  private warn(kind: ProctorKind) {
    const message = WARNING_TEXT[kind];
    if (message) this.opts.onWarning?.({ id: ++this.warningId, kind, message });
  }

  private record(event: ProctorEventIn, urgent = false) {
    if (this.rejected) return;
    if (this.queue.length >= MAX_QUEUE) this.queue.shift();
    this.queue.push(event);
    if (urgent) void this.flush();
  }

  private snapshot(kind: string): string | undefined {
    const last = this.lastSnapshotAt.get(kind) ?? -Infinity;
    if (this.snapshots >= MAX_SNAPSHOTS || performance.now() - last < SNAPSHOT_GAP_MS) return undefined;
    const data = this.capture(320, 0.7);
    if (!data) return undefined;
    this.snapshots++;
    this.lastSnapshotAt.set(kind, performance.now());
    return data;
  }

  /** The camera picture as JPEG base64, or undefined when there is none. */
  private capture(width: number, quality: number): string | undefined {
    if (!this.video.videoWidth) return undefined;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = Math.round((width * this.video.videoHeight) / this.video.videoWidth);
    canvas.getContext("2d")?.drawImage(this.video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", quality).split(",")[1] || undefined;
  }

  /** The server asked for a photo. One retry for a network hiccup; after that it counts as not answered. */
  async answerPhotoRequest(requestId: string): Promise<void> {
    if (this.stopped || this.status.camera !== "on") return;
    const width = Math.min(PHOTO_WIDTH, this.video.videoWidth);
    let image = this.capture(width, 0.8);
    if (image && image.length > PHOTO_MAX_B64) image = this.capture(width, 0.5);
    if (!image) return;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        await api.sendProctorPhoto(this.opts.sessionId, requestId, image);
        return;
      } catch (err) {
        // Refused (too late, or the viva has ended): sending it again won't help.
        if (err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 429) return;
        await new Promise((resolve) => setTimeout(resolve, PHOTO_RETRY_MS));
      }
    }
  }

  /** Camera on, face detector running and the viva tab in front: what required mode waits for. */
  get healthy(): boolean {
    return this.status.camera === "on" && this.status.detector && document.visibilityState === "visible" && !this.stopped;
  }

  private sendHeartbeat() {
    if (this.stopped || !this.opts.sendHeartbeat) return;
    this.opts.sendHeartbeat({
      run: this.runId,
      offset_ms: this.now(),
      camera: this.status.camera === "on",
      detector: this.status.detector,
      visible: document.visibilityState === "visible",
      fullscreen: !!document.fullscreenElement,
      frames: this.frames,
      face_frames: this.faceFrames,
    });
    this.frames = 0;
    this.faceFrames = 0;
  }

  /** Send a heartbeat now (e.g. the camera just came back while a question is held) and restart the cadence. */
  heartbeatNow() {
    if (this.stopped) return;
    if (this.heartbeatTimer) clearInterval(this.heartbeatTimer);
    this.sendHeartbeat();
    this.heartbeatTimer = setInterval(() => this.sendHeartbeat(), HEARTBEAT_EVERY_MS);
  }

  /** Start the camera, the detector and the browser listeners. Resolves once running (camera or not). */
  async start(): Promise<void> {
    this.listenToBrowser();
    this.flushTimer = setInterval(() => void this.flush(), FLUSH_EVERY_MS);
    this.heartbeatTimer = setInterval(() => this.sendHeartbeat(), HEARTBEAT_EVERY_MS);
    this.setStatus({ fullscreen: !!document.fullscreenElement });

    let camera = false;
    try {
      this.cameraStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
        audio: false,
      });
      if (this.stopped) return this.releaseCamera();
      camera = true;
      this.video.srcObject = this.cameraStream;
      await this.video.play().catch(() => {});
      for (const track of this.cameraStream.getVideoTracks()) {
        track.addEventListener("ended", () => this.cameraLost("track_ended"));
      }
      this.resolveStream(this.cameraStream);
      this.setStatus({ camera: "on" });
    } catch (err) {
      this.resolveStream(null);
      this.setStatus({ camera: "off" });
      this.record({ kind: "camera_unavailable", offset_ms: this.now(), detail: { reason: (err as Error)?.name || "error" } }, true);
      this.warn("camera_unavailable");
    }

    let detector = false;
    if (camera) {
      try {
        const { loadFaceLandmarker, detectFrame } = await import("./face");
        const landmarker = await loadFaceLandmarker();
        if (!this.stopped) {
          detector = true;
          this.setStatus({ detector: true });
          this.detectTimer = setInterval(() => {
            let frame;
            try {
              frame = detectFrame(landmarker, this.video);
            } catch {
              return;
            }
            if (!frame) return;
            this.frames++;
            if (frame.faces === 1) this.faceFrames++;
            if (frame.faces !== this.status.faces) this.setStatus({ faces: frame.faces });
            const { started, ended } = this.rules.observe(frame, this.now());
            started.forEach((s) => this.conditionStarted(s));
            ended.forEach((e) => this.conditionEnded(e));
          }, DETECT_EVERY_MS);
        }
      } catch (err) {
        console.warn("Face detection unavailable; browser checks still run", err);
      }
    }

    const screenInfo = window.screen as Screen & { isExtended?: boolean };
    this.record(
      {
        kind: "started",
        offset_ms: 0,
        detail: { camera, detector, fullscreen: !!document.fullscreenElement },
      },
      true,
    );
    if (screenInfo.isExtended) this.record({ kind: "extended_display", offset_ms: this.now() });
  }

  private conditionStarted(c: ConditionStart) {
    const image = this.snapshot(c.kind);
    if (image) this.pendingSnapshots.set(c.kind, image);
    this.warn(c.kind);
  }

  private conditionEnded(c: ConditionEnd) {
    const image = this.pendingSnapshots.get(c.kind);
    this.pendingSnapshots.delete(c.kind);
    this.record(
      { kind: c.kind, offset_ms: c.at, duration_ms: c.durationMs, detail: c.detail, snapshot_b64: image },
      c.kind === "multiple_faces",
    );
  }

  private cameraLost(reason: string) {
    if (this.stopped || this.status.camera === "off") return;
    this.setStatus({ camera: "off", faces: null });
    this.rules.closeAll().forEach((e) => this.conditionEnded(e));
    this.record({ kind: "camera_unavailable", offset_ms: this.now(), detail: { reason } }, true);
    this.warn("camera_unavailable");
  }

  private listenToBrowser() {
    const on = <K extends keyof DocumentEventMap>(target: Document, type: K, fn: (e: DocumentEventMap[K]) => void) => {
      target.addEventListener(type, fn);
      this.cleanups.push(() => target.removeEventListener(type, fn));
    };
    const onWindow = <K extends keyof WindowEventMap>(type: K, fn: (e: WindowEventMap[K]) => void) => {
      window.addEventListener(type, fn);
      this.cleanups.push(() => window.removeEventListener(type, fn));
    };

    on(document, "visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        this.hiddenAt = this.now();
        this.hiddenDuringBlur = true;
        // Frames stop while hidden; close camera conditions now rather than stretching them.
        this.rules.closeAll().forEach((e) => this.conditionEnded(e));
      } else if (this.hiddenAt !== null) {
        this.record({ kind: "tab_hidden", offset_ms: this.hiddenAt, duration_ms: this.now() - this.hiddenAt }, true);
        this.hiddenAt = null;
        this.warn("tab_hidden");
      }
    });
    onWindow("blur", () => {
      this.blurAt = this.now();
      this.hiddenDuringBlur = document.visibilityState === "hidden";
    });
    onWindow("focus", () => {
      if (this.blurAt === null) return;
      const duration = this.now() - this.blurAt;
      // Leaving the tab is already reported as tab_hidden.
      if (!this.hiddenDuringBlur && duration >= BLUR_MIN_MS) {
        this.record({ kind: "window_blur", offset_ms: this.blurAt, duration_ms: duration });
        this.warn("window_blur");
      }
      this.blurAt = null;
    });
    on(document, "fullscreenchange", () => {
      const full = !!document.fullscreenElement;
      if (!full && this.status.fullscreen) {
        this.record({ kind: "fullscreen_exit", offset_ms: this.now() });
        this.warn("fullscreen_exit");
      }
      this.setStatus({ fullscreen: full });
    });
    // Closing or reloading the tab mid-viva: report what is still open (e.g. a second person still in view).
    onWindow("pagehide", () => this.sendOnExit());
    for (const action of ["copy", "paste", "cut"] as const) {
      on(document, action, () => {
        if (this.now() - this.lastCopyAt < COPY_GAP_MS) return;
        this.lastCopyAt = this.now();
        this.record({ kind: "copy_paste", offset_ms: this.now(), detail: { action } });
        this.warn("copy_paste");
      });
    }
  }

  /** Send queued events. Failed sends stay queued and are retried on the next tick. */
  flush(): Promise<void> {
    if (this.flushing) return this.flushing;
    // Nothing to send: return before creating the promise. (An async body with no await finishes
    // synchronously, so its `finally` would run before `this.flushing` is assigned and leave it stuck.)
    if (!this.queue.length || this.rejected) return Promise.resolve();
    this.flushing = (async () => {
      await Promise.resolve(); // `finally` must run after the assignment below
      try {
        while (this.queue.length && !this.rejected) {
          const batch = this.queue.slice(0, BATCH_SIZE);
          try {
            await api.reportProctorEvents(this.opts.sessionId, batch);
          } catch (err) {
            const code = err instanceof ApiError ? err.status : 0;
            if (code === 403 || code === 404 || code === 409) {
              // Not this student's viva, or it has ended: nothing more will be accepted.
              this.rejected = true;
              this.queue.length = 0;
            } else if (code >= 400 && code < 500 && code !== 429) {
              this.queue.splice(0, batch.length); // this batch will never be accepted; keep the rest
              continue;
            }
            return; // network or server error: retry on the next tick
          }
          this.queue.splice(0, batch.length);
        }
      } finally {
        this.flushing = null;
      }
    })();
    return this.flushing;
  }

  /** Last-chance send while the page unloads; drops snapshots if needed to fit the keepalive limit. */
  private sendOnExit() {
    if (this.stopped || this.rejected) return;
    this.rules.closeAll().forEach((e) => this.conditionEnded(e));
    if (this.hiddenAt !== null) {
      this.record({ kind: "tab_hidden", offset_ms: this.hiddenAt, duration_ms: this.now() - this.hiddenAt });
      this.hiddenAt = null;
    }
    let events = this.queue.slice(-BATCH_SIZE);
    if (JSON.stringify({ events }).length > KEEPALIVE_BYTES) events = events.map((e) => ({ ...e, snapshot_b64: undefined }));
    if (events.length) void api.reportProctorEvents(this.opts.sessionId, events, true).catch(() => {});
    this.queue.length = 0;
  }

  private releaseCamera() {
    this.cameraStream?.getTracks().forEach((t) => t.stop());
    this.cameraStream = null;
    this.video.srcObject = null;
  }

  /** Stop everything and send what is left. Safe to call more than once. */
  async stop(): Promise<void> {
    if (this.stopped) return;
    this.stopped = true;
    if (this.detectTimer) clearInterval(this.detectTimer);
    if (this.flushTimer) clearInterval(this.flushTimer);
    if (this.heartbeatTimer) clearInterval(this.heartbeatTimer);
    this.rules.closeAll().forEach((e) => this.conditionEnded(e));
    if (this.hiddenAt !== null) {
      this.record({ kind: "tab_hidden", offset_ms: this.hiddenAt, duration_ms: this.now() - this.hiddenAt });
      this.hiddenAt = null;
    }
    this.cleanups.splice(0).forEach((fn) => fn());
    this.releaseCamera();
    this.resolveStream(null);
    await this.flush();
    if (this.queue.length) await this.flush(); // a send already in flight may not have included the last events
  }
}
