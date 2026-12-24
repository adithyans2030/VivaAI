/** Pure helpers shared by the teacher pages. */
import type { VivaSession } from "@/lib/api";

export const errorText = (err: unknown, fallback = "Server error") => (err instanceof Error && err.message) || fallback;

export const isFinished = (s: Pick<VivaSession, "status">) => s.status === "completed";

/** A finished viva whose results the student can't see yet: still being graded, or waiting for the teacher. */
export const resultsPending = (s: Pick<VivaSession, "status" | "results_status">) =>
  isFinished(s) && !!s.results_status && s.results_status !== "released";

/** Graded and waiting for the teacher to release the results to the student. */
export const awaitingApproval = (s: Pick<VivaSession, "results_status">) => s.results_status === "awaiting_approval";

/** Proctoring noticed something worth checking (several minor events, or one serious one). */
export const proctoringFlagged = (s: Pick<VivaSession, "proctoring_concern">) =>
  s.proctoring_concern === "medium" || s.proctoring_concern === "high";

/**
 * Proctoring was on for this viva but didn't run for most of it (never started, stopped, camera off).
 * Missing proctoring is not evidence of anything, but a teacher should know rather than read it as clean.
 * The server applies the thresholds; older vivas (no mode) are never listed for this.
 */
export const proctoringIncomplete = (s: Pick<VivaSession, "proctoring_coverage_level">) =>
  s.proctoring_coverage_level === "partial" || s.proctoring_coverage_level === "none";

/** Completed sessions with a medium/high advisory flag, or incomplete proctoring, are the ones worth a teacher's look. */
export const needsReview = (s: VivaSession) =>
  isFinished(s) &&
  (s.overall_authenticity_likelihood === "medium" ||
    s.overall_authenticity_likelihood === "high" ||
    proctoringFlagged(s) ||
    proctoringIncomplete(s));

export const formatDateTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export const formatScore = (score: number | null | undefined) => (score != null ? `${score}/10` : "—");

export const formatDate = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

/** "Name · 2347123" for lists; the register number is how faculty identify students. */
export const studentLabel = (name?: string | null, registerNumber?: string | null) =>
  [name || "Student", registerNumber].filter(Boolean).join(" · ");

/** Start of the current week (Monday 00:00, local time). */
export const startOfWeek = (now = new Date()) => {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d;
};

/** Where a signed-in user belongs. */
export const homeFor = (role?: string) => (role === "teacher" || role === "admin" ? "/teacher" : "/student");

/** Text colour for a 0-10 score: green from 7, amber from 4, red below. */
export const scoreTone = (score: number | null | undefined) => {
  if (score == null) return "text-[var(--text-muted)]";
  if (score >= 7) return "text-emerald-600 dark:text-emerald-400";
  if (score >= 4) return "text-amber-600 dark:text-amber-400";
  return "text-[var(--error-text)]";
};
