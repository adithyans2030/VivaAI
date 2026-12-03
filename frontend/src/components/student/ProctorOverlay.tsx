import { useEffect, useRef } from "react";
import { AlertTriangle, Maximize, Video, VideoOff } from "lucide-react";
import Button from "@/components/ui/Button";
import { enterFullscreen, type ProctorStatus, type ProctorWarning } from "@/lib/proctor/session";

/** Small self-view so the student can see they are framed correctly (mirrored, like a video call). */
export function ProctorPreview({ stream, status }: { stream: MediaStream | null; status: ProctorStatus | null }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.srcObject = stream;
    if (stream) void video.play().catch(() => {});
  }, [stream]);

  const camera = status?.camera ?? "starting";
  const faces = status?.faces;
  const problem =
    camera === "off"
      ? "Camera off"
      : faces === 0
        ? "Face not visible"
        : faces != null && faces > 1
          ? "More than one person"
          : null;
  const label = problem ?? (camera === "starting" ? "Starting camera…" : "Proctoring on");

  return (
    <aside
      aria-label="Your camera"
      className={`fixed bottom-4 right-4 z-40 w-28 sm:w-40 rounded-2xl overflow-hidden border-2 shadow-xl bg-black ${
        problem ? "border-amber-500" : "border-[var(--border-default)]"
      }`}
    >
      {camera === "off" ? (
        <div className="aspect-[4/3] flex items-center justify-center text-white/70">
          <VideoOff className="w-6 h-6" />
        </div>
      ) : (
        <video ref={videoRef} muted playsInline className="block w-full aspect-[4/3] object-cover -scale-x-100" />
      )}
      <div
        role="status"
        className={`flex items-center gap-1.5 px-2 py-1 text-[10px] font-semibold ${
          problem ? "bg-amber-500 text-black" : "bg-black/80 text-white"
        }`}
      >
        {problem ? (
          <AlertTriangle className="w-3 h-3 shrink-0" />
        ) : (
          <Video className="w-3 h-3 shrink-0 text-emerald-400" />
        )}
        <span className="truncate">{label}</span>
      </div>
    </aside>
  );
}

/** A calm reminder that disappears on its own; it is never a verdict. */
export function ProctorToast({ warning, onDismiss }: { warning: ProctorWarning | null; onDismiss: () => void }) {
  useEffect(() => {
    if (!warning) return;
    const timer = setTimeout(onDismiss, 7000);
    return () => clearTimeout(timer);
  }, [warning, onDismiss]);

  if (!warning) return null;
  return (
    <div className="fixed top-20 inset-x-0 z-50 flex justify-center px-4 pointer-events-none">
      <div
        role="alert"
        className="pointer-events-auto max-w-md w-full flex items-start gap-3 p-3.5 rounded-2xl bg-amber-50 dark:bg-amber-950 border border-amber-400/60 text-amber-900 dark:text-amber-100 shadow-xl"
      >
        <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
        <p className="text-sm flex-1">{warning.message}</p>
        <button onClick={onDismiss} aria-label="Dismiss" className="text-xs font-bold opacity-70 hover:opacity-100 cursor-pointer">
          ✕
        </button>
      </div>
    </div>
  );
}

/** Shown while the viva runs outside full screen (only where the browser supports it). */
export function FullscreenBanner() {
  return (
    <div className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div className="flex items-start gap-2.5 text-sm text-amber-800 dark:text-amber-200">
        <Maximize className="w-4 h-4 mt-0.5 shrink-0" />
        <span>This viva runs in full screen. Leaving it is noted for your teacher.</span>
      </div>
      <Button size="sm" onClick={enterFullscreen} className="shrink-0">
        Return to full screen
      </Button>
    </div>
  );
}
