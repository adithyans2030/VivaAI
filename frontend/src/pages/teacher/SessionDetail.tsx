import { Link, useParams } from "react-router";
import { useCallback, useEffect, useState } from "react";
import { api, bloomLabel, Subject, Turn, VivaSession } from "@/lib/api";
import type { AuthenticityLevel } from "@/lib/ws";
import Button from "@/components/ui/Button";
import Badge from "@/components/ui/Badge";
import TurnAudio from "@/components/TurnAudio";
import ProctoringPanel from "@/components/teacher/ProctoringPanel";
import { ErrorBanner, FlagBadge, ResultsBadge, StatusBadge, card, fieldClass } from "@/components/teacher/shared";
import { errorText, formatDateTime, formatScore, isFinished } from "@/lib/teacher";
import { ArrowLeft, CheckCircle2, Download, Edit3, GraduationCap, Info, Save, ShieldAlert, X } from "lucide-react";

export default function SessionDetail() {
  const { id = "" } = useParams<{ id: string }>();
  const [session, setSession] = useState<VivaSession | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // For the outcome descriptions and unit titles; the page works without it.
  const [subject, setSubject] = useState<Subject | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const [notes, setNotes] = useState("");
  const [isSavingNotes, setIsSavingNotes] = useState(false);
  const [notesSaved, setNotesSaved] = useState(false);

  const [isOverrideOpen, setIsOverrideOpen] = useState(false);
  const [overrideScore, setOverrideScore] = useState("");
  const [overrideFlag, setOverrideFlag] = useState<AuthenticityLevel>("low");
  const [overrideReason, setOverrideReason] = useState("");
  const [isSendingGrade, setIsSendingGrade] = useState(false);
  const [isReleasing, setIsReleasing] = useState(false);
  const [isWithdrawOpen, setIsWithdrawOpen] = useState(false);
  const [withdrawReason, setWithdrawReason] = useState("");
  const [isWithdrawing, setIsWithdrawing] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const detail = await api.getSession(id);
      setSession(detail);
      setNotes(detail.teacher_notes || "");
      api
        .getSubject(detail.subject_id)
        .then(setSubject)
        .catch(() => setSubject(null));
    } catch (err) {
      setLoadError(errorText(err, "Could not load this session."));
    }
  }, [id]);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  const handleSaveNotes = async () => {
    setIsSavingNotes(true);
    setActionError(null);
    try {
      await api.updateTeacherNotes(id, notes);
      setNotesSaved(true);
      setTimeout(() => setNotesSaved(false), 2500);
    } catch (err) {
      setActionError(`Failed to save notes: ${errorText(err)}`);
    } finally {
      setIsSavingNotes(false);
    }
  };

  const openOverride = () => {
    if (!session) return;
    setOverrideScore(session.total_score != null ? String(session.total_score) : "");
    setOverrideFlag(session.overall_authenticity_likelihood === "unknown" ? "low" : session.overall_authenticity_likelihood);
    setOverrideReason("");
    setIsOverrideOpen(true);
  };

  const parsedScore = Number(overrideScore);
  const scoreValid = overrideScore !== "" && Number.isFinite(parsedScore) && parsedScore >= 0 && parsedScore <= 10;

  const handleApplyOverride = async () => {
    if (!session || !scoreValid || !overrideReason.trim()) return;
    setActionError(null);
    try {
      await api.overrideScore(id, { new_score: parsedScore, new_authenticity: overrideFlag, reason: overrideReason.trim() });
      setSession({ ...session, total_score: parsedScore, overall_authenticity_likelihood: overrideFlag });
      setIsOverrideOpen(false);
      // The new score is sent to Moodle in the background; show the outcome once it has had time to land.
      if (session.lti_resource_link_id) setTimeout(() => void load(), 3000);
    } catch (err) {
      setActionError(`Failed to apply override: ${errorText(err)}`);
    }
  };

  // A completed viva with no answered questions has nothing to assess; don't show "0% confidence" reasons.
  const assessed =
    !!session && isFinished(session) && !!session.overall_authenticity_likelihood && session.overall_authenticity_likelihood !== "unknown";

  const sendGrade = async () => {
    if (!session) return;
    setIsSendingGrade(true);
    setActionError(null);
    try {
      const result = await api.sendGradeToMoodle(session.id);
      setSession({ ...session, lti_grade_synced_at: result.synced_at, lti_grade_error: result.error });
    } catch (err) {
      setActionError(`Could not send the grade to Moodle: ${errorText(err)}`);
    } finally {
      setIsSendingGrade(false);
    }
  };

  const releaseResults = async () => {
    if (!session) return;
    setIsReleasing(true);
    setActionError(null);
    try {
      const result = await api.releaseResults(session.id);
      setSession({ ...session, results_status: result.results_status, grades_released_at: result.grades_released_at });
      // A viva from Moodle has its score sent in the background; show the outcome once it has had time to land.
      if (session.lti_resource_link_id) setTimeout(() => void load(), 3000);
    } catch (err) {
      setActionError(`Could not release the results: ${errorText(err)}`);
    } finally {
      setIsReleasing(false);
    }
  };

  const withdrawResults = async () => {
    if (!session || withdrawReason.trim().length < 5) return;
    setIsWithdrawing(true);
    setActionError(null);
    try {
      const result = await api.withdrawResults(session.id, withdrawReason.trim());
      setSession({ ...session, results_status: result.results_status, grades_released_at: result.grades_released_at });
      setIsWithdrawOpen(false);
      setWithdrawReason("");
    } catch (err) {
      setActionError(`Could not withdraw the results: ${errorText(err)}`);
    } finally {
      setIsWithdrawing(false);
    }
  };

  // Results taken back after Moodle got the score: Moodle still shows it until the teacher removes it there.
  const moodleStillHasScore =
    !!session?.lti_resource_link_id && !!session.lti_grade_synced_at && session.results_status === "awaiting_approval";

  const exportAs = (format: "csv" | "pdf") =>
    void api.downloadSessionExport(id, format).catch((err) => setActionError(`Export ${format.toUpperCase()} failed: ${errorText(err)}`));

  return (
    <>
      <Link
        to="/teacher/sessions"
        className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      >
        <ArrowLeft className="w-3.5 h-3.5" />
        All vivas
      </Link>

      {loadError && <ErrorBanner message={loadError} />}
      {actionError && <ErrorBanner message={actionError} onDismiss={() => setActionError(null)} />}

      {!session ? (
        !loadError && <div className={`${card} h-40 animate-pulse`} role="status" aria-label="Loading session" />
      ) : (
        <>
          {/* Overview */}
          <section className={`${card} p-5 sm:p-6 space-y-5`}>
            <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
              <div>
                <h1 className="font-editorial text-2xl sm:text-3xl font-normal text-[var(--text-primary)]">
                  {session.student_name || "Student"}
                </h1>
                {session.student_register_number && (
                  <p className="text-xs font-mono text-[var(--text-muted)] mt-0.5">Register no. {session.student_register_number}</p>
                )}
                <p className="text-sm text-[var(--text-secondary)] mt-1">
                  {session.subject_name || "Course viva"} · {formatDateTime(session.created_at)}
                </p>
                <div className="flex flex-wrap gap-2 mt-3">
                  <StatusBadge status={session.status} />
                  <ResultsBadge session={session} />
                  <FlagBadge session={session} />
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button className="gap-1.5" variant="outline" size="sm" onClick={openOverride}>
                  <Edit3 className="w-3.5 h-3.5" />
                  Override grade
                </Button>
                <Button className="gap-1.5" variant="outline" size="sm" onClick={() => exportAs("csv")}>
                  <Download className="w-3.5 h-3.5" />
                  CSV
                </Button>
                <Button className="gap-1.5" variant="outline" size="sm" onClick={() => exportAs("pdf")}>
                  <Download className="w-3.5 h-3.5" />
                  PDF
                </Button>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)]">
                <div className="text-[11px] text-[var(--text-secondary)] uppercase font-semibold tracking-wider">Score</div>
                <div className="font-editorial text-3xl text-[var(--text-primary)] mt-1">
                  {isFinished(session) || session.total_score != null ? formatScore(session.total_score) : "Not finished"}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-1">
                  Correctness, completeness, clarity and depth; the warm-up is not scored.
                </div>
              </div>
              <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)]">
                <div className="text-[11px] text-[var(--text-secondary)] uppercase font-semibold tracking-wider">
                  Advisory authenticity
                </div>
                <div className="font-editorial text-2xl capitalize text-[var(--text-primary)] mt-1">
                  {assessed ? `${session.overall_authenticity_likelihood} likelihood` : "Not assessed"}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-1">
                  {assessed && session.overall_authenticity_confidence != null
                    ? `Confidence ${Math.round(session.overall_authenticity_confidence * 100)}%`
                    : isFinished(session)
                      ? "No answered questions to assess"
                      : "Assessed when the viva is completed"}
                </div>
              </div>
            </div>

            {assessed && session.overall_authenticity_reasons && session.overall_authenticity_reasons.length > 0 && (
              <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                  <ShieldAlert className="w-4 h-4 text-[var(--accent-primary)]" />
                  Why this flag
                </div>
                <ul className="text-xs text-[var(--text-secondary)] space-y-1.5 list-disc list-inside">
                  {session.overall_authenticity_reasons.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
                <div className="pt-2 border-t border-[var(--border-default)] flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                  <Info className="w-3.5 h-3.5 shrink-0" />
                  Advisory only: a prompt for a conversation, never a cheating verdict.
                </div>
              </div>
            )}
          </section>

          {isFinished(session) && session.results_status && session.results_status !== "not_finished" && (
            <section className={`${card} p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3`}>
              <div className="flex items-start gap-3">
                <CheckCircle2
                  className={`w-5 h-5 mt-0.5 shrink-0 ${
                    session.results_status === "released" ? "text-emerald-500" : "text-[var(--accent-primary)]"
                  }`}
                />
                <div className="space-y-0.5">
                  <div className="text-sm font-semibold text-[var(--text-primary)]">Results for the student</div>
                  <div className="text-xs text-[var(--text-secondary)]">
                    {session.results_status === "grading"
                      ? "Still being graded. The student sees nothing yet; you can release the results once grading finishes."
                      : session.results_status === "awaiting_approval"
                        ? "Graded and waiting for you. The student sees their score and feedback only after you release them."
                        : `Released${session.grades_released_at ? ` ${formatDateTime(session.grades_released_at)}` : ""}. The student can see their score and feedback; any override you make is shown to them straight away.`}
                  </div>
                </div>
              </div>
              {session.results_status === "grading" ? (
                <Button size="sm" variant="outline" onClick={() => void load()}>
                  Refresh
                </Button>
              ) : session.results_status === "awaiting_approval" ? (
                <Button size="sm" onClick={releaseResults} isLoading={isReleasing}>
                  Release results
                </Button>
              ) : !isWithdrawOpen ? (
                <Button size="sm" variant="outline" onClick={() => setIsWithdrawOpen(true)}>
                  Withdraw
                </Button>
              ) : null}
            </section>
          )}

          {isWithdrawOpen && session.results_status === "released" && (
            <section className={`${card} p-5 space-y-3`} aria-labelledby="withdraw-title">
              <div>
                <h2 id="withdraw-title" className="text-sm font-semibold text-[var(--text-primary)]">
                  Withdraw these results?
                </h2>
                <p className="text-xs text-[var(--text-secondary)] mt-0.5">
                  The student will see &ldquo;Awaiting review&rdquo; again until you release the results again. They may
                  already have seen the score.
                  {session.lti_grade_synced_at &&
                    " The score already sent to Moodle stays in its gradebook; remove it there if the student shouldn't see it."}
                </p>
              </div>
              <label className="block space-y-1">
                <span className="text-xs font-semibold text-[var(--text-secondary)]">Reason (kept in the audit log)</span>
                <textarea
                  value={withdrawReason}
                  onChange={(e) => setWithdrawReason(e.target.value)}
                  rows={2}
                  maxLength={1000}
                  placeholder="e.g. Re-marking after the student's appeal"
                  className={fieldClass}
                />
              </label>
              <div className="flex justify-end gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setIsWithdrawOpen(false);
                    setWithdrawReason("");
                  }}
                  disabled={isWithdrawing}
                >
                  Cancel
                </Button>
                <Button
                  size="sm"
                  onClick={withdrawResults}
                  isLoading={isWithdrawing}
                  disabled={withdrawReason.trim().length < 5}
                >
                  Withdraw results
                </Button>
              </div>
            </section>
          )}

          {session.lti_resource_link_id && (
            <section className={`${card} p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3`}>
              <div className="flex items-start gap-3">
                <GraduationCap className="w-5 h-5 mt-0.5 text-[var(--accent-primary)] shrink-0" />
                <div className="space-y-0.5">
                  <div className="text-sm font-semibold text-[var(--text-primary)]">Moodle gradebook</div>
                  <div className="text-xs text-[var(--text-secondary)]">
                    {moodleStillHasScore ? (
                      <span className="text-amber-600 dark:text-amber-400">
                        Results withdrawn, but Moodle still shows the score sent{" "}
                        {formatDateTime(session.lti_grade_synced_at as string)}. Remove it in Moodle&rsquo;s gradebook if the
                        student shouldn&rsquo;t see it; releasing again sends the current score.
                      </span>
                    ) : session.lti_grade_error ? (
                      <span className="text-[var(--error-text)]">Not sent: {session.lti_grade_error}</span>
                    ) : session.lti_grade_synced_at ? (
                      `Score sent ${formatDateTime(session.lti_grade_synced_at)}. Overrides are sent automatically.`
                    ) : session.results_status === "released" ? (
                      "Not sent yet."
                    ) : (
                      "The score is sent when you release the results."
                    )}
                  </div>
                </div>
              </div>
              <Button
                size="sm"
                variant="outline"
                onClick={sendGrade}
                isLoading={isSendingGrade}
                disabled={session.results_status !== "released" || session.total_score == null}
              >
                {session.lti_grade_synced_at ? "Send again" : "Send to Moodle"}
              </Button>
            </section>
          )}

          <ProctoringPanel session={session} />

          {/* Turns */}
          <section className={`${card} p-5 sm:p-6 space-y-4`}>
            <div className="flex items-center justify-between">
              <h2 className="font-editorial text-lg text-[var(--text-primary)]">Questions & answers</h2>
              <span className="text-xs text-[var(--text-muted)]">{session.turns?.length || 0} questions</span>
            </div>
            <BloomSummary turns={session.turns ?? []} />
            <OutcomeSummary turns={session.turns ?? []} subject={subject} />
            {!session.turns?.length ? (
              <p className="text-sm text-[var(--text-muted)]">No questions were asked in this session.</p>
            ) : (
              <ol className="space-y-4">
                {session.turns.map((turn) => (
                  <li key={turn.id} className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-3">
                    <div className="flex items-start justify-between gap-3">
                      <span className="text-xs font-semibold text-[var(--text-secondary)]">
                        Q{turn.turn_number} · {turn.topic}
                        <span className="font-normal text-[var(--text-muted)]"> ({turn.question_type})</span>
                        {bloomLabel(turn.bloom_level) && (
                          <span className="ml-2 font-semibold text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-[var(--bg-card)] border border-[var(--border-default)] text-[var(--accent-primary)]">
                            {bloomLabel(turn.bloom_level)}
                          </span>
                        )}
                        {(turn.unit_number != null || turn.course_outcome) && (
                          <span
                            className="ml-1.5 font-semibold text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-[var(--bg-card)] border border-[var(--border-default)] text-[var(--text-secondary)]"
                            title={syllabusTitle(turn, subject)}
                          >
                            {[turn.unit_number != null ? `Unit ${turn.unit_number}` : "", turn.course_outcome ?? ""]
                              .filter(Boolean)
                              .join(" · ")}
                          </span>
                        )}
                      </span>
                      <span className="text-xs font-semibold px-2 py-0.5 rounded-md bg-[var(--bg-card)] border border-[var(--border-default)] text-[var(--text-primary)] shrink-0">
                        {turn.question_type === "warmup"
                          ? "Warm-up · not scored"
                          : turn.score_0_10 != null
                            ? `${turn.score_0_10}/10`
                            : "Not graded"}
                      </span>
                    </div>
                    <p className="text-sm font-medium text-[var(--text-primary)]">&ldquo;{turn.question_text}&rdquo;</p>
                    <div className="p-3 rounded-lg bg-[var(--bg-card)] border border-[var(--border-default)] text-sm text-[var(--text-secondary)]">
                      <span className="text-[10px] text-[var(--text-muted)] uppercase font-semibold tracking-wider block mb-1">
                        Student&rsquo;s answer
                      </span>
                      {turn.transcript ? <span className="italic">&ldquo;{turn.transcript}&rdquo;</span> : "Not answered"}
                    </div>
                    {turn.transcript && <TurnAudio sessionId={session.id} turnId={turn.id} />}
                    {turn.feedback && <p className="text-xs text-[var(--text-secondary)]">Feedback: {turn.feedback}</p>}
                  </li>
                ))}
              </ol>
            )}
          </section>

          {/* Notes */}
          <section className={`${card} p-5 sm:p-6 space-y-3`}>
            <div className="flex items-center justify-between">
              <h2 className="font-editorial text-base text-[var(--text-primary)]">Teacher notes</h2>
              {notesSaved && <span className="text-xs text-emerald-600 dark:text-emerald-400">✓ Saved</span>}
            </div>
            <textarea
              rows={3}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Private observations, praise, or follow-up for this student…"
              className={fieldClass}
            />
            <div className="flex justify-end">
              <Button className="gap-1.5" size="sm" onClick={handleSaveNotes} isLoading={isSavingNotes}>
                <Save className="w-3.5 h-3.5" />
                Save notes
              </Button>
            </div>
          </section>
        </>
      )}

      {isOverrideOpen && session && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="override-title"
        >
          <div className={`${card} w-full max-w-md p-6 space-y-5 shadow-2xl`}>
            <div className="flex items-center justify-between">
              <div>
                <Badge variant="eyebrow" className="mb-1">
                  Logged in the audit trail
                </Badge>
                <h3 id="override-title" className="font-editorial text-xl text-[var(--text-primary)]">
                  Override grade
                </h3>
              </div>
              <button
                onClick={() => setIsOverrideOpen(false)}
                aria-label="Close"
                className="p-1 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">New score (0–10)</span>
              <input
                type="number"
                step="0.1"
                min="0"
                max="10"
                value={overrideScore}
                onChange={(e) => setOverrideScore(e.target.value)}
                className={fieldClass}
              />
            </label>
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Advisory authenticity flag</span>
              <select
                value={overrideFlag}
                onChange={(e) => setOverrideFlag(e.target.value as AuthenticityLevel)}
                className={fieldClass}
              >
                <option value="low">Low (spontaneous answer)</option>
                <option value="medium">Medium (possibly reading)</option>
                <option value="high">High (likely reading a script)</option>
              </select>
            </label>
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Reason (required)</span>
              <textarea
                rows={2}
                value={overrideReason}
                onChange={(e) => setOverrideReason(e.target.value)}
                placeholder="e.g. Discussed with student in person; answer was their own."
                className={fieldClass}
              />
            </label>
            <div className="flex justify-end gap-2">
              <Button className="gap-1.5" variant="ghost" size="sm" onClick={() => setIsOverrideOpen(false)}>
                Cancel
              </Button>
              <Button className="gap-1.5" size="sm" onClick={handleApplyOverride} disabled={!scoreValid || !overrideReason.trim()}>
                Save override
              </Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

/** Average score at each Bloom's level the viva reached, lowest level first. */
function BloomSummary({ turns }: { turns: Turn[] }) {
  const byLevel = new Map<number, number[]>();
  for (const t of turns) {
    if (t.question_type === "warmup" || t.bloom_level == null || t.score_0_10 == null) continue;
    byLevel.set(t.bloom_level, [...(byLevel.get(t.bloom_level) ?? []), t.score_0_10]);
  }
  const rows = [...byLevel.entries()].sort(([a], [b]) => a - b);
  if (rows.length === 0) return null;
  return (
    <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-2">
      <div className="text-[11px] text-[var(--text-secondary)] uppercase font-semibold tracking-wider">
        By Bloom&rsquo;s level
      </div>
      <ul className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        {rows.map(([level, scores]) => {
          const avg = scores.reduce((sum, s) => sum + s, 0) / scores.length;
          return (
            <li key={level} className="p-2.5 rounded-lg bg-[var(--bg-card)] border border-[var(--border-default)]">
              <div className="text-xs font-semibold text-[var(--text-primary)]">{bloomLabel(level)}</div>
              <div className="text-[11px] text-[var(--text-muted)]">
                {avg.toFixed(1)}/10 · {scores.length} question{scores.length === 1 ? "" : "s"}
              </div>
            </li>
          );
        })}
      </ul>
      <p className="text-[11px] text-[var(--text-muted)]">
        Questions move up a level after a strong answer and down after a weak one, so the highest level reached is a guide to depth.
      </p>
    </div>
  );
}

/** Tooltip for a question's unit and outcome tag: their titles from the subject's current syllabus. */
function syllabusTitle(turn: Turn, subject: Subject | null): string {
  const unit = subject?.units?.find((u) => u.number === turn.unit_number);
  const outcome = subject?.course_outcomes?.find((o) => o.code === turn.course_outcome);
  return [
    turn.unit_number != null ? `Unit ${turn.unit_number}${unit ? `: ${unit.title}` : ""}` : "",
    turn.course_outcome ? `${turn.course_outcome}${outcome ? `: ${outcome.description}` : ""}` : "",
  ]
    .filter(Boolean)
    .join("\n");
}

/** Average score per course outcome; outcomes no question reached are shown too, so gaps stand out. */
function OutcomeSummary({ turns, subject }: { turns: Turn[]; subject: Subject | null }) {
  const scores = new Map<string, number[]>();
  for (const t of turns) {
    if (t.question_type === "warmup" || !t.course_outcome || t.score_0_10 == null) continue;
    scores.set(t.course_outcome, [...(scores.get(t.course_outcome) ?? []), t.score_0_10]);
  }
  const listed = subject?.course_outcomes ?? [];
  const codes = [...listed.map((o) => o.code), ...[...scores.keys()].filter((c) => !listed.some((o) => o.code === c)).sort()];
  if (codes.length === 0) return null;
  return (
    <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-2">
      <div className="text-[11px] text-[var(--text-secondary)] uppercase font-semibold tracking-wider">By course outcome</div>
      <ul className="space-y-1.5">
        {codes.map((code) => {
          const got = scores.get(code) ?? [];
          const description = listed.find((o) => o.code === code)?.description;
          return (
            <li key={code} className="flex items-baseline justify-between gap-3 text-xs">
              <span className="text-[var(--text-primary)]">
                <span className="font-semibold font-mono">{code}</span>
                {description && <span className="text-[var(--text-secondary)]"> · {description}</span>}
              </span>
              <span className="shrink-0 text-[var(--text-muted)]">
                {got.length
                  ? `${(got.reduce((sum, x) => sum + x, 0) / got.length).toFixed(1)}/10 · ${got.length} question${got.length === 1 ? "" : "s"}`
                  : "Not assessed"}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
