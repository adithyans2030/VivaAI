import { useEffect, useRef, useState } from "react";
import { AlertCircle, Check, Loader2, Video } from "lucide-react";

export type CameraCheckResult = "pending" | "ready" | "blocked";

type Face = "loading" | "none" | "one" | "many" | "unavailable";

const FACE_TEXT: Record<Face, string> = {
  loading: "Loading face check…",
  none: "We can't see your face. Sit facing the camera, with light in front of you.",
  one: "Face detected. You're all set.",
  many: "More than one person is in view. Vivas must be taken alone.",
  unavailable: "Face check couldn't load on this device; tab and full-screen checks still apply.",
};

/**
 * Live camera preview plus an on-device face check, so the student fixes lighting and framing
 * before the viva rather than collecting warnings during it.
 */
export default function CameraCheck({ onResult }: { onResult: (result: CameraCheckResult) => void }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [camera, setCamera] = useState<"waiting" | "on" | "denied">("waiting");
  const [face, setFace] = useState<Face>("loading");
  const [confirmed, setConfirmed] = useState(false); // one face seen for a moment (sticky, so it doesn't flicker)

  useEffect(() => {
    let stream: MediaStream | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    let cancelled = false;
    let oneInARow = 0;

    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, facingMode: "user" }, audio: false });
      } catch {
        if (!cancelled) setCamera("denied");
        return;
      }
      if (cancelled) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const video = videoRef.current;
      if (video) {
        video.srcObject = stream;
        await video.play().catch(() => {});
      }
      setCamera("on");
      try {
        const { loadFaceLandmarker, detectFrame } = await import("@/lib/proctor/face");
        const landmarker = await loadFaceLandmarker();
        if (cancelled || !video) return;
        timer = setInterval(() => {
          let frame;
          try {
            frame = detectFrame(landmarker, video);
          } catch {
            return;
          }
          if (!frame) return;
          setFace(frame.faces === 0 ? "none" : frame.faces === 1 ? "one" : "many");
          oneInARow = frame.faces === 1 ? oneInARow + 1 : 0;
          if (oneInARow >= 3) setConfirmed(true);
        }, 400);
      } catch (err) {
        console.warn("Face check unavailable", err);
        if (!cancelled) setFace("unavailable");
      }
    })();

    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const result: CameraCheckResult =
    camera === "denied" ? "blocked" : camera === "on" && (confirmed || face === "unavailable") ? "ready" : "pending";
  useEffect(() => onResult(result), [result, onResult]);

  const ok = face === "one";
  return (
    <div className="bg-[var(--bg-card-subtle)] rounded-2xl p-4 border border-[var(--border-default)] space-y-3">
      <div className="flex items-center justify-between text-xs">
        <span className="text-[var(--text-primary)] font-medium flex items-center gap-1.5">
          <Video className="w-4 h-4 text-[var(--accent-primary)]" />
          Camera check
        </span>
        <span className={camera === "on" ? "text-emerald-500 font-semibold" : "text-amber-500 font-semibold"}>
          {camera === "on" ? "Camera on" : camera === "denied" ? "Camera blocked" : "Awaiting permission"}
        </span>
      </div>

      {camera === "denied" ? (
        <div className="flex items-start gap-2 text-xs text-[var(--error-text)] bg-[var(--error-bg)] p-2.5 rounded-xl border border-[var(--error-border)]">
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>
            This viva is proctored, so it needs your camera. Allow camera access in the browser&rsquo;s address bar, then close
            this window and start again.
          </span>
        </div>
      ) : (
        <div className="flex gap-3 items-center">
          <video
            ref={videoRef}
            muted
            playsInline
            aria-label="Your camera preview"
            className="w-28 sm:w-36 aspect-[4/3] rounded-xl object-cover bg-black -scale-x-100 shrink-0"
          />
          <p
            role="status"
            className={`text-xs leading-relaxed flex items-start gap-1.5 ${
              ok ? "text-emerald-600 dark:text-emerald-400" : face === "loading" ? "text-[var(--text-muted)]" : "text-amber-600 dark:text-amber-400"
            }`}
          >
            {face === "loading" && camera === "on" ? (
              <Loader2 className="w-3.5 h-3.5 mt-0.5 shrink-0 animate-spin" />
            ) : ok ? (
              <Check className="w-3.5 h-3.5 mt-0.5 shrink-0" />
            ) : null}
            <span>{camera === "on" ? FACE_TEXT[face] : "Allow camera access when your browser asks."}</span>
          </p>
        </div>
      )}
    </div>
  );
}
