import { useEffect, useState } from "react";
import { Camera, Info, Loader2, ScanFace } from "lucide-react";
import { api, type ProctorEvent, type ProctoringReport, type VivaSession } from "@/lib/api";
import { ProctorBadge, card } from "@/components/teacher/shared";
import { errorText } from "@/lib/teacher";

const LABELS: Record<string, string> = {
  no_face: "Not visible on camera",
  multiple_faces: "Another person in view",
  looking_away: "Looking away from the screen",
  tab_hidden: "Left the viva tab",
  window_blur: "Switched to another window",
  fullscreen_exit: "Left full screen",
  copy_paste: "Copy or paste",
  extended_display: "Second screen connected",
  camera_unavailable: "Camera stopped",
  unmonitored: "Proctoring not running",
};

/** Why the server saw no working proctoring for a stretch (detail.reason of an `unmonitored` event). */
const UNMONITORED_REASONS: Record<string, string> = {
  no_signal: "no signal from the student's browser",
  camera_off: "camera off",
  detector_off: "face check not running",
  tab_hidden: "viva tab in the background",
  no_frames: "no camera frames",
  reloaded: "page reloaded",
};

const SEVERITY_TONE: Record<string, string> = {
  high: "bg-[var(--error-bg)] text-[var(--error-text)] border-[var(--error-border)]",
  medium: "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20",
  low: "bg-[var(--bg-card)] text-[var(--text-muted)] border-[var(--border-default)]",
};

const clock = (ms: number) => {
  const total = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};

const seconds = (ms: number) => (ms < 60_000 ? `${Math.round(ms / 1000)} s` : `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`);

function describe(e: ProctorEvent): string {
  const parts: string[] = [];
  if (e.kind === "looking_away" && e.detail?.direction === "down") parts.push("looking down");
  if (e.kind === "looking_away" && e.detail?.direction === "sideways") parts.push("head turned");
  if (e.kind === "multiple_faces" && typeof e.detail?.faces === "number") parts.push(`${e.detail.faces} faces`);
  if (e.kind === "copy_paste" && typeof e.detail?.action === "string") parts.push(e.detail.action);
  if (e.kind === "unmonitored" && typeof e.detail?.reason === "string") {
    parts.push(UNMONITORED_REASONS[e.detail.reason] ?? e.detail.reason);
  }
  if (e.duration_ms) parts.push(`for ${seconds(e.duration_ms)}`);
  return parts.join(", ");
}

function Snapshot({ sessionId, eventId }: { sessionId: string; eventId: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");

  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);

  if (url) {
    return <img src={url} alt="Camera snapshot taken when this was flagged" className="mt-2 w-60 max-w-full rounded-lg border border-[var(--border-default)]" />;
  }
  return (
    <button
      type="button"
      disabled={state === "loading"}
      onClick={async () => {
        setState("loading");
        try {
          setUrl(URL.createObjectURL(await api.getProctorSnapshot(sessionId, eventId)));
        } catch {
          setState("error");
        }
      }}
      className="mt-1.5 inline-flex items-center gap-1.5 text-[11px] font-semibold text-[var(--accent-primary)] hover:underline disabled:opacity-60 cursor-pointer"
    >
      {state === "loading" ? <Loader2 className="w-3 h-3 animate-spin" /> : <Camera className="w-3 h-3" />}
      {state === "error" ? "Photo unavailable (it may have been deleted under the retention policy)" : "View photo"}
    </button>
  );
}

/** Time since the first question (server clock) when known; older events fall back to the browser's clock. */
function eventTime(e: ProctorEvent, windowStart: string | null): string {
  if (e.occurred_at && windowStart) {
    const ms = new Date(e.occurred_at).getTime() - new Date(windowStart).getTime();
    return ms < 0 ? "–" : clock(ms);
  }
  return clock(e.offset_ms);
}

const percent = (x: number) => `${Math.round(x * 100)}%`;

/** Advisory proctoring summary and timeline for one viva (teacher view). */
export default function ProctoringPanel({ session }: { session: VivaSession }) {
  const [report, setReport] = useState<ProctoringReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getProctoring(session.id)
      .then((r) => !cancelled && setReport(r))
      .catch((err) => !cancelled && setError(errorText(err, "Could not load proctoring.")));
    return () => {
      cancelled = true;
    };
  }, [session.id]);

  const started = report?.events.find((e) => e.kind === "started");
  const events = report?.events.filter((e) => e.kind !== "started") ?? [];

  return (
    <section className={`${card} p-5 sm:p-6 space-y-4`} aria-labelledby="proctoring-heading">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="proctoring-heading" className="font-editorial text-lg text-[var(--text-primary)] flex items-center gap-2">
          <ScanFace className="w-4 h-4 text-[var(--accent-primary)]" />
          Proctoring
        </h2>
        <ProctorBadge
          session={{
            ...session,
            proctoring_started_at: report?.started_at ?? session.proctoring_started_at,
            proctoring_concern: report?.concern ?? session.proctoring_concern,
            proctoring_coverage: report?.coverage ?? session.proctoring_coverage,
            proctoring_coverage_level: report?.coverage_level ?? session.proctoring_coverage_level,
          }}
        />
      </div>

      {error ? (
        <p className="text-sm text-[var(--error-text)]">{error}</p>
      ) : !report ? (
        <div className="h-16 rounded-xl bg-[var(--bg-card-subtle)] animate-pulse" role="status" aria-label="Loading proctoring" />
      ) : report.mode === "off" ? (
        <p className="text-sm text-[var(--text-secondary)]">Proctoring was switched off for this subject when the viva was taken.</p>
      ) : !report.started_at ? (
        <p className="text-sm text-[var(--text-secondary)]">
          {report.mode
            ? "Proctoring was expected but never ran: the student's browser sent no proctoring signal. That can be a blocked camera, an unsupported browser or a deliberate block. Ask the student before drawing conclusions."
            : "Proctoring did not run for this viva. It was either taken before proctoring was introduced, or the student's browser never started it."}
        </p>
      ) : (
        <>
          {started?.detail && (
            <p className="text-xs text-[var(--text-muted)]">
              {started.detail.camera ? "Camera on" : "Camera unavailable"} · {started.detail.detector ? "face check on" : "face check unavailable"} ·{" "}
              {started.detail.fullscreen ? "started in full screen" : "not in full screen at the start"}
            </p>
          )}

          {report.coverage != null && (
            <p className="text-xs text-[var(--text-muted)]">
              Proctoring confirmed running for{" "}
              <span className={report.coverage_level === "full" ? "font-semibold text-emerald-600 dark:text-emerald-400" : "font-semibold text-amber-600 dark:text-amber-400"}>
                {percent(report.coverage)}
              </span>{" "}
              of the viva{report.mode === "required" ? " (required for this subject)" : ""}
              {report.face_visible != null && <> · one face visible in {percent(report.face_visible)} of frames checked</>}
            </p>
          )}

          {report.reasons.length > 0 ? (
            <ul className="text-sm text-[var(--text-secondary)] space-y-1 list-disc list-inside">
              {report.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-emerald-600 dark:text-emerald-400">Nothing was flagged during this viva.</p>
          )}

          {events.length > 0 && (
            <ol className="divide-y divide-[var(--border-default)] rounded-xl border border-[var(--border-default)] bg-[var(--bg-card-subtle)]">
              {events.map((e) => (
                <li key={e.id} className="flex items-start gap-3 px-3.5 py-2.5">
                  <span className="font-mono text-xs text-[var(--text-muted)] w-12 shrink-0 pt-0.5">
                    {eventTime(e, report.window_started_at)}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="text-sm text-[var(--text-primary)]">
                      {e.occurred_at && (
                        <span className="mr-1.5 font-mono text-[10px] text-[var(--text-muted)]">
                          {e.turn_number ? `Q${e.turn_number}` : "Before Q1"}
                        </span>
                      )}
                      {LABELS[e.kind] ?? e.kind}
                      {describe(e) && <span className="text-[var(--text-muted)]"> ({describe(e)})</span>}
                    </div>
                    {e.has_snapshot && <Snapshot sessionId={session.id} eventId={e.id} />}
                  </div>
                  <span
                    className={`shrink-0 px-1.5 py-0.5 rounded-md border text-[10px] font-semibold uppercase tracking-wider ${SEVERITY_TONE[e.severity] ?? SEVERITY_TONE.low}`}
                  >
                    {e.severity}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </>
      )}

      <div className="pt-2 border-t border-[var(--border-default)] flex items-start gap-1.5 text-[11px] text-[var(--text-muted)]">
        <Info className="w-3.5 h-3.5 shrink-0 mt-px" />
        <span>
          Advisory only. Times count from the first question; Q-numbers show the question that was open. Lighting, camera angle,
          weak devices and nerves cause false alarms, and missing proctoring is not proof of anything, so check the photo and
          talk to the student before drawing conclusions.
        </span>
      </div>
    </section>
  );
}
