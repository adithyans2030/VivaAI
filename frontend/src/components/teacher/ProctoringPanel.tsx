import { useEffect, useState } from "react";
import { Camera, Info, Loader2, ScanFace } from "lucide-react";
import { api, type IdentityChecks, type ProctorEvent, type ProctoringReport, type VivaSession } from "@/lib/api";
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
  voice_change: "Answer sounded like a different person",
  second_voice: "Another voice during the answer",
};

/** A photo_check event's detail.problem, or its status when the photo never came. */
const PHOTO_PROBLEMS: Record<string, string> = {
  different_face: "Random photo: a different face",
  repeated: "Random photo: the same still picture as before",
  multiple_faces: "Random photo: more than one person",
  no_face: "Random photo: no face",
  unreadable: "Random photo: could not be read",
  unanswered: "Random photo: not sent",
};
const photoProblem = (e: ProctorEvent) => PHOTO_PROBLEMS[String(e.detail?.problem ?? e.detail?.status)];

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
  if (e.kind === "second_voice" && typeof e.detail?.from_s === "number" && typeof e.detail?.to_s === "number") {
    parts.push(`listen from ${clock(e.detail.from_s * 1000)} to ${clock(e.detail.to_s * 1000)} in the recording`);
    return parts.join(", ");
  }
  if (e.duration_ms) parts.push(`for ${seconds(e.duration_ms)}`);
  return parts.join(", ");
}

function Snapshot({ sessionId, eventId, label = "View photo" }: { sessionId: string; eventId: string; label?: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");

  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);

  if (url) {
    return <img src={url} alt="Camera photo from this viva" className="mt-2 w-60 max-w-full rounded-lg border border-[var(--border-default)]" />;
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
      {state === "error" ? "Photo unavailable (it may have been deleted under the retention policy)" : label}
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

const questions = (numbers: number[]) => numbers.map((n) => `Q${n}`).join(", ");

const IDENTITY_STATUS: Partial<Record<IdentityChecks["status"], string>> = {
  declined: "The student did not agree to these checks, which is their choice. Nothing was compared.",
  unavailable: "The student agreed, but this server is not set up to run the checks. Nothing was compared.",
  on: "These run when the viva ends.",
  pending: "Comparing the recordings and photos now. Reload in a minute or two.",
  failed: "The comparison could not be completed. The recordings are not affected.",
};

/** What the voice and photo checks compared and found. The findings themselves are also on the timeline. */
function IdentitySection({ checks, sessionId, events }: { checks: IdentityChecks; sessionId: string; events: ProctorEvent[] }) {
  const { voice, photos } = checks;
  const reference = events.find((e) => e.id === photos?.reference_event_id && e.has_snapshot);
  return (
    <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-card-subtle)] px-3.5 py-3 space-y-1.5 text-sm text-[var(--text-secondary)]">
      <h3 className="text-xs font-semibold text-[var(--text-primary)]">Voice and photo checks</h3>
      {checks.status !== "done" || !voice || !photos ? (
        <p>{IDENTITY_STATUS[checks.status] ?? "No result."}</p>
      ) : (
        <>
          <p>
            <span className="font-medium text-[var(--text-primary)]">Voice: </span>
            {voice.compared.length < 2
              ? "not enough speech to compare answers."
              : voice.different.length || voice.second_voice.length
                ? [
                    voice.different.length && `${questions(voice.different)} sounded different from the other answers`,
                    voice.second_voice.length && `another voice was heard in ${questions(voice.second_voice)}`,
                  ]
                    .filter(Boolean)
                    .join("; ") + ". Please listen before deciding."
                : `${voice.compared.length} answers compared, no change of speaker found.`}
            {voice.compared.length >= 2 && voice.too_short.length > 0 && ` Too short to compare: ${questions(voice.too_short)}.`}
          </p>
          <p>
            <span className="font-medium text-[var(--text-primary)]">Photos: </span>
            {photos.requested === 0
              ? "none were requested (the viva was short, or the camera was not working)."
              : `${photos.received} of ${photos.requested} requested photos arrived; ${
                  photos.problems ? `${photos.problems} need a look.` : photos.received ? "no problem found." : "nothing to compare."
                }`}
          </p>
          {reference && <Snapshot sessionId={sessionId} eventId={reference.id} label="View a photo of the person who took this viva" />}
          <p className="text-[11px] text-[var(--text-muted)]">
            This shows whether the person changed during the viva, not who they are. Compare the photo with the student yourself.
            A cold, a new microphone, noise or poor light can look like a change.
          </p>
        </>
      )}
    </div>
  );
}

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
  const events = report?.events.filter((e) => e.kind !== "started" && (e.kind !== "photo_check" || photoProblem(e))) ?? [];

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
            identity_checks: report?.identity_checks ?? session.identity_checks,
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

          {report.identity_checks && (
            <IdentitySection checks={report.identity_checks} sessionId={session.id} events={report.events} />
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
                      {(e.kind === "photo_check" ? photoProblem(e) : LABELS[e.kind]) ?? e.kind}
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
