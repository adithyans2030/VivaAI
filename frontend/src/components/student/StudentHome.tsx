import { Link } from "react-router";
import { useEffect, useMemo, useState } from "react";
import { api, Subject, User, VivaSession } from "@/lib/api";
import Button from "@/components/ui/Button";
import { card } from "@/components/teacher/shared";
import { errorText, formatDate, isFinished, resultsPending, scoreTone } from "@/lib/teacher";
import { AlertCircle, ChevronRight, FileText, Mic, RefreshCw, ShieldCheck } from "lucide-react";

interface Props {
  /** null while loading */
  subjects: Subject[] | null;
  subjectsError: string | null;
  onRetry: () => void;
  onStart: (subject: Subject) => void;
  isStarting: boolean;
}

/** Student landing page: start a viva in one click, and look back at past results. */
export default function StudentHome({ subjects, subjectsError, onRetry, onStart, isStarting }: Props) {
  const [user, setUser] = useState<User | null>(() => api.getCachedUser());
  const [sessions, setSessions] = useState<VivaSession[] | null>(null);
  const [sessionsError, setSessionsError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.getMe().then((me) => !cancelled && setUser(me)).catch(() => {});
    api
      .listSessions()
      .then((list) => !cancelled && setSessions(list))
      .catch((err) => !cancelled && setSessionsError(errorText(err, "Could not load your results.")));
    return () => {
      cancelled = true;
    };
  }, []);

  const completed = useMemo(
    () => (sessions ?? []).filter(isFinished).sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [sessions]
  );
  const unfinished = (sessions?.length ?? 0) - completed.length;
  const scored = completed.filter((s) => s.total_score != null);
  const average = scored.length ? scored.reduce((sum, s) => sum + (s.total_score ?? 0), 0) / scored.length : null;

  const firstName = user?.full_name?.split(" ")[0] ?? "there";

  return (
    <div className="max-w-5xl mx-auto space-y-10 py-2">
      {/* Greeting */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div className="space-y-1.5">
          <h1 className="font-editorial text-3xl sm:text-4xl font-normal tracking-tight">Hello, {firstName}</h1>
          <p className="text-sm text-[var(--text-secondary)]">Pick a subject to start a viva, or look back at your results.</p>
        </div>
        {user?.register_number && (
          <div className="self-start sm:self-auto px-3 py-1.5 rounded-xl bg-[var(--bg-card)] border border-[var(--border-default)] text-xs text-[var(--text-secondary)]">
            Register no. <span className="font-semibold text-[var(--text-primary)] font-mono">{user.register_number}</span>
          </div>
        )}
      </header>

      {/* Quick stats */}
      <section aria-label="Your progress" className="grid grid-cols-3 gap-3">
        {[
          { label: "Vivas completed", value: sessions ? String(completed.length) : "…" },
          { label: "Average score", value: average != null ? `${average.toFixed(1)}/10` : "—" },
          { label: "Last viva", value: completed[0] ? formatDate(completed[0].created_at) : "—" },
        ].map((t) => (
          <div key={t.label} className={`${card} p-4`}>
            <div className="text-[11px] text-[var(--text-muted)]">{t.label}</div>
            <div className="font-editorial text-xl sm:text-2xl text-[var(--text-primary)] mt-1">{t.value}</div>
          </div>
        ))}
      </section>

      {/* Start a viva */}
      <section className="space-y-4" aria-labelledby="start-heading">
        <div>
          <h2 id="start-heading" className="text-lg font-semibold text-[var(--text-primary)]">
            Start a viva
          </h2>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Questions come from the course material your teacher uploaded. You&rsquo;ll check your microphone first.
          </p>
        </div>

        {subjectsError ? (
          <div className={`${card} p-6 text-center space-y-3`}>
            <div className="flex items-center justify-center gap-2 text-[var(--error-text)] font-semibold text-sm">
              <AlertCircle className="w-5 h-5" />
              Couldn&rsquo;t load your subjects
            </div>
            <p className="text-xs text-[var(--text-secondary)]">{subjectsError}</p>
            <Button size="sm" variant="outline" onClick={onRetry}>
              <RefreshCw className="w-3.5 h-3.5" />
              Try again
            </Button>
          </div>
        ) : subjects === null ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4" role="status" aria-label="Loading subjects">
            {[0, 1].map((i) => (
              <div key={i} className={`${card} h-40 animate-pulse`} />
            ))}
          </div>
        ) : subjects.length === 0 ? (
          <div className={`${card} p-8 text-center text-sm text-[var(--text-muted)]`}>
            No subjects are open for vivas yet. Your teacher will add them.
          </div>
        ) : (
          <ul className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {subjects.map((subj) => (
              <li key={subj.id} className={`${card} p-5 flex flex-col gap-3`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--accent-primary)] font-mono">
                    {subj.code}
                  </span>
                  {!subj.document_count && (
                    <span className="text-[10px] text-[var(--text-muted)]">No material uploaded yet</span>
                  )}
                </div>
                <h3 className="font-editorial text-xl font-normal leading-snug text-[var(--text-primary)]">{subj.name}</h3>
                {subj.description && (
                  <p className="text-xs text-[var(--text-secondary)] line-clamp-2 leading-relaxed">{subj.description}</p>
                )}
                <div className="mt-auto pt-2">
                  <Button size="sm" onClick={() => onStart(subj)} disabled={isStarting} className="w-full sm:w-auto">
                    <Mic className="w-3.5 h-3.5" />
                    Start viva
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Results */}
      <section className="space-y-4" aria-labelledby="results-heading">
        <div>
          <h2 id="results-heading" className="text-lg font-semibold text-[var(--text-primary)]">
            My results
          </h2>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">Open a viva to read the feedback for each question.</p>
        </div>

        {sessionsError ? (
          <div className={`${card} p-6 text-sm text-[var(--error-text)]`}>{sessionsError}</div>
        ) : sessions === null ? (
          <div className="space-y-2" role="status" aria-label="Loading results">
            {[0, 1].map((i) => (
              <div key={i} className={`${card} h-16 animate-pulse`} />
            ))}
          </div>
        ) : completed.length === 0 ? (
          <div className={`${card} p-8 text-center text-sm text-[var(--text-muted)]`}>
            No results yet. When you finish a viva and your teacher approves it, your score and feedback will appear here.
          </div>
        ) : (
          <ul className={`${card} divide-y divide-[var(--border-default)] overflow-hidden`}>
            {completed.map((s) => (
              <li key={s.id}>
                <Link
                  to={`/student/results/${s.id}`}
                  className="flex items-center gap-4 px-4 py-3.5 hover:bg-[var(--bg-card-subtle)] transition-colors focus-visible:outline-none focus-visible:bg-[var(--bg-card-subtle)]"
                >
                  <FileText className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-semibold text-[var(--text-primary)] truncate">
                      {s.subject_name || "Viva"}
                    </div>
                    <div className="text-xs text-[var(--text-muted)]">
                      {s.subject_code ? `${s.subject_code} · ` : ""}
                      {formatDate(s.created_at)}
                    </div>
                  </div>
                  {resultsPending(s) ? (
                    <span className="text-xs font-semibold text-[var(--text-muted)] whitespace-nowrap">Awaiting review</span>
                  ) : (
                    <div className={`font-editorial text-lg ${scoreTone(s.total_score)}`}>
                      {s.total_score != null ? `${s.total_score}/10` : "—"}
                    </div>
                  )}
                  <span className="hidden sm:inline text-xs font-semibold text-[var(--accent-primary)]">
                    {resultsPending(s) ? "View answers" : "View feedback"}
                  </span>
                  <ChevronRight className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
                </Link>
              </li>
            ))}
          </ul>
        )}
        {unfinished > 0 && (
          <p className="text-xs text-[var(--text-muted)]">
            {unfinished} unfinished attempt{unfinished === 1 ? "" : "s"} not shown (no score is given for a viva you didn&rsquo;t finish).
          </p>
        )}
      </section>

      <p className="flex items-center justify-center gap-2 text-xs text-[var(--text-secondary)] text-center">
        <ShieldCheck className="w-4 h-4 text-[var(--accent-primary)] shrink-0" />
        Your teacher reviews every viva. Scores support a conversation; they are never an automated final judgement.
      </p>
    </div>
  );
}
