import { Link, useParams } from "react-router";
import { useEffect, useState } from "react";
import { api, Turn, VivaSession } from "@/lib/api";
import { card } from "@/components/teacher/shared";
import { errorText, formatDate, resultsPending, scoreTone } from "@/lib/teacher";
import { ArrowLeft, Clock } from "lucide-react";

const RUBRIC: { key: "correctness" | "completeness" | "clarity" | "depth"; label: string }[] = [
  { key: "correctness", label: "Correctness" },
  { key: "completeness", label: "Completeness" },
  { key: "clarity", label: "Clarity" },
  { key: "depth", label: "Depth" },
];

function RubricBar({ label, value }: { label: string; value: number }) {
  const pct = Math.max(0, Math.min(100, (value / 10) * 100));
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-[11px]">
        <span className="text-[var(--text-secondary)]">{label}</span>
        <span className="font-semibold text-[var(--text-primary)]">{value}/10</span>
      </div>
      <div className="h-1.5 rounded-full bg-[var(--bg-card-subtle)] overflow-hidden" aria-hidden="true">
        <div className="h-full rounded-full bg-[var(--accent-primary)]" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function QuestionCard({ turn, index, pending }: { turn: Turn; index: number; pending: boolean }) {
  const warmup = turn.question_type === "warmup";
  const rubric = turn.rubric_breakdown;
  return (
    <li className={`${card} p-5 sm:p-6 space-y-4`}>
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1 min-w-0">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
            {warmup ? "Warm-up" : `Question ${index}`}
            {turn.topic ? ` · ${turn.topic}` : ""}
          </div>
          <p className="text-[15px] text-[var(--text-primary)] leading-relaxed">{turn.question_text}</p>
        </div>
        <div className={`font-editorial text-xl shrink-0 ${warmup ? "text-[var(--text-muted)] text-sm" : scoreTone(turn.score_0_10)}`}>
          {warmup ? "Not scored" : pending ? "Pending" : turn.score_0_10 != null ? `${turn.score_0_10}/10` : "—"}
        </div>
      </div>

      {turn.transcript && (
        <div className="p-3 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)]">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1">Your answer</div>
          <p className="text-sm text-[var(--text-secondary)] italic">&ldquo;{turn.transcript}&rdquo;</p>
        </div>
      )}

      {turn.feedback && (
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1">Feedback</div>
          <p className="text-sm text-[var(--text-primary)] leading-relaxed">{turn.feedback}</p>
        </div>
      )}

      {!warmup && rubric && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {RUBRIC.map(({ key, label }) => (
            <RubricBar key={key} label={label} value={rubric[key] ?? 0} />
          ))}
        </div>
      )}

      {!warmup && rubric?.missing_points && rubric.missing_points.length > 0 && (
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1">
            Points to revise
          </div>
          <ul className="list-disc pl-5 space-y-0.5 text-sm text-[var(--text-secondary)]">
            {rubric.missing_points.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}

/** A student's own viva: overall score and feedback for each question, once the teacher has released them. */
export default function StudentResultPage() {
  const { id = "" } = useParams<{ id: string }>();
  const [session, setSession] = useState<VivaSession | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getSession(id)
      .then((s) => !cancelled && setSession(s))
      .catch((err) => !cancelled && setError(errorText(err, "Could not load this result.")));
    return () => {
      cancelled = true;
    };
  }, [id]);

  const turns = [...(session?.turns ?? [])].sort((a, b) => a.turn_number - b.turn_number);
  // Finished but not yet released by the teacher: answers only, no score or feedback.
  const pending = !!session && resultsPending(session);
  // Warm-up turns are not numbered, so "Question 1" is the first scored question.
  const questionNumbers = turns.map((_, i) => turns.slice(0, i + 1).filter((t) => t.question_type !== "warmup").length);

  return (
    <div className="max-w-3xl mx-auto px-4 py-8 space-y-6 text-[var(--text-primary)]">
      <Link
        to="/student"
        className="inline-flex items-center gap-1.5 text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      >
        <ArrowLeft className="w-4 h-4" />
        My dashboard
      </Link>

      {error ? (
        <div className={`${card} p-6 text-sm text-[var(--error-text)]`}>{error}</div>
      ) : !session ? (
        <div className={`${card} h-40 animate-pulse`} role="status" aria-label="Loading result" />
      ) : (
        <>
          <header className={`${card} p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4`}>
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--accent-primary)] font-mono">
                {session.subject_code}
              </div>
              <h1 className="font-editorial text-2xl sm:text-3xl">{session.subject_name || "Viva"}</h1>
              <p className="text-sm text-[var(--text-secondary)] mt-1">{formatDate(session.created_at)}</p>
            </div>
            <div className="sm:text-right">
              <div className="text-[11px] text-[var(--text-muted)]">Overall score</div>
              {pending ? (
                <div className="font-editorial text-xl text-[var(--text-muted)]">Awaiting review</div>
              ) : (
                <div className={`font-editorial text-4xl ${scoreTone(session.total_score)}`}>
                  {session.total_score != null ? `${session.total_score}/10` : "—"}
                </div>
              )}
            </div>
          </header>

          {pending && (
            <p className={`${card} p-4 text-sm text-[var(--text-secondary)] flex items-start gap-2`}>
              <Clock className="w-4 h-4 mt-0.5 shrink-0 text-[var(--accent-primary)]" />
              Your teacher is reviewing this viva. Your score and feedback will appear here once they approve them.
              Meanwhile you can read back your answers.
            </p>
          )}

          {session.status !== "completed" && (
            <p className={`${card} p-4 text-sm text-[var(--text-secondary)]`}>
              This viva wasn&rsquo;t finished, so it has no overall score.
            </p>
          )}

          {turns.length === 0 ? (
            <p className={`${card} p-6 text-sm text-[var(--text-muted)]`}>No answered questions in this viva.</p>
          ) : (
            <ol className="space-y-4">
              {turns.map((t, i) => (
                <QuestionCard key={t.id} turn={t} index={questionNumbers[i]} pending={pending} />
              ))}
            </ol>
          )}

          <p className="text-xs text-[var(--text-muted)] text-center">
            Your teacher reviews every viva and may adjust the score. Talk to them if something looks wrong.
          </p>
        </>
      )}
    </div>
  );
}
