/**
 * On-device face detection (MediaPipe Face Landmarker). Video frames never leave the browser:
 * only the measurements below are used, and only events (plus a snapshot at flagged moments) are sent.
 *
 * The model and WebAssembly are served by this app (no third-party CDN at exam time).
 * Loaded lazily via dynamic import, so pages that don't proctor never download them.
 */
import { FaceLandmarker, type FaceLandmarkerResult } from "@mediapipe/tasks-vision";
import wasmLoaderPath from "@mediapipe/tasks-vision/vision_wasm_internal.js?url";
import wasmBinaryPath from "@mediapipe/tasks-vision/vision_wasm_internal.wasm?url";
import type { FaceFrame } from "./rules";

const MODEL_URL = `${import.meta.env.BASE_URL}models/face_landmarker.task`;

let loading: Promise<FaceLandmarker> | null = null;
// Generous: the first load downloads ~8 MB (gzipped) and compiles it, which is slow on a busy campus network.
const LOAD_TIMEOUT_MS = 60_000;

/**
 * One shared detector per page. CPU (XNNPACK) on purpose: at four frames a second it costs a few
 * milliseconds per frame, and the GPU delegate can stall during setup without ever failing.
 */
export function loadFaceLandmarker(): Promise<FaceLandmarker> {
  loading ??= Promise.race([
    FaceLandmarker.createFromOptions(
      { wasmLoaderPath, wasmBinaryPath },
      {
        baseOptions: { modelAssetPath: MODEL_URL, delegate: "CPU" },
        runningMode: "VIDEO",
        numFaces: 3,
        outputFaceBlendshapes: true,
        minFaceDetectionConfidence: 0.5,
        minFacePresenceConfidence: 0.5,
      },
    ),
    new Promise<never>((_, reject) => setTimeout(() => reject(new Error("Face model took too long to load")), LOAD_TIMEOUT_MS)),
  ]);
  loading.catch(() => {
    loading = null; // let a later attempt retry
  });
  return loading;
}

// Landmark indices in the 478-point face mesh
const NOSE_TIP = 1;
const CHEEK_A = 234;
const CHEEK_B = 454;
const EYE_A = 33;
const EYE_B = 263;
const UPPER_LIP = 13;

/** Reduce a detection result to what the proctoring rules need. */
export function toFaceFrame(result: FaceLandmarkerResult): FaceFrame {
  const faces = result.faceLandmarks.length;
  if (faces !== 1) return { faces };
  const lm = result.faceLandmarks[0];
  const nose = lm[NOSE_TIP];
  const left = Math.min(lm[CHEEK_A].x, lm[CHEEK_B].x);
  const width = Math.abs(lm[CHEEK_B].x - lm[CHEEK_A].x) || 1e-6;
  const eyeY = (lm[EYE_A].y + lm[EYE_B].y) / 2;
  const span = lm[UPPER_LIP].y - eyeY || 1e-6;
  const shapes = result.faceBlendshapes?.[0]?.categories ?? [];
  const score = (name: string) => shapes.find((c) => c.categoryName === name)?.score ?? 0;
  return {
    faces,
    yaw: (nose.x - left) / width,
    pitch: (nose.y - eyeY) / span,
    gazeDown: (score("eyeLookDownLeft") + score("eyeLookDownRight")) / 2,
  };
}

/** Detect on the current video frame. Timestamps must increase, which performance.now() guarantees. */
export function detectFrame(landmarker: FaceLandmarker, video: HTMLVideoElement): FaceFrame | null {
  if (video.readyState < 2 || !video.videoWidth) return null;
  return toFaceFrame(landmarker.detectForVideo(video, performance.now()));
}
