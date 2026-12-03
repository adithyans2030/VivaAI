import { Link } from "react-router";
import { useEffect, useMemo, useState } from "react";
import { api, StudentRosterItem, Subject, User, VivaSession } from "@/lib/api";
import { ErrorBanner, FlagBadge, PageHeader, ProctorBadge, card } from "@/components/teacher/shared";
import {
  errorText,
  formatDateTime,
  formatScore,
  isFinished,
  needsReview,
  scoreTone,
  startOfWeek,
  studentLabel,
} from "@/lib/teacher";
import { ArrowRight, CheckCircle2, ChevronRight, Circle } from "lucide-react";

function SessionRow({ s }: { s: VivaSession }) {
  return (
    <li>
      <Link
        to={`/teacher/sessions/${s.id}`}
        className="flex items-center gap-3 px-4 py-3 hover:bg-[var(--bg-card-subtle)] transition-colors focus-visible:outline-none focus-visible:bg-[var(--bg-card-subtle)]"
      >
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold text-[var(--text-primary)] truncate">
            {studentLabel(s.student_name, s.student_register_number)}
          </div>
          <div className="text-xs text-[var(--text-muted)] truncate">
            {s.subject_code || s.subject_name} · {formatDateTime(s.created_at)}
          </div>
        </div>
        <div className="flex flex-col sm:flex-row items-end sm:items-center gap-1 sm:gap-2 shrink-0">
          <FlagBadge session={s} />
          <ProctorBadge session={s} />
        </div>
        <span className={`w-12 text-right font-editorial ${scoreTone(s.total_score)}`}>{formatScore(s.total_score)}</span>
        <ChevronRight className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
      </Link>
    </li>
  );
}

function Panel({ title, link, linkLabel, empty, sessions }: {
  title: string;
  link: string;
  linkLabel: string;
  empty: string;
  sessions: VivaSession[];
}) {
  return (
    <section className={`${card} overflow-hidden`}>
      <div className="flex items-center justify-between px-4 py-3 border-b border-[var(--border-default)]">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">{title}</h2>
        <Link to={link} className="text-xs font-semibold text-[var(--accent-primary)] hover:underline inline-flex items-center gap-1">
          {linkLabel}
          <ArrowRight className="w-3 h-3" />
        </Link>
      </div>
      {sessions.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-[var(--text-muted)]">{empty}</p>
      ) : (
        <ul className="divide-y divide-[var(--border-default)]">
          {sessions.map((s) => (
            <SessionRow key={s.id} s={s} />
          ))}
        </ul>
      )}
    </section>
  );
}

/** Teacher landing page: what needs attention now, and how to get set up. */
export default function TeacherOverview() {
  const [user] = useState<User | null>(() => api.getCachedUser());
  const [sessions, setSessions] = useState<VivaSession[]>([]);
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [students, setStudents] = useState<StudentRosterItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.listSessions(), api.listSubjects(), api.listStudents()])
      .then(([sess, subj, stud]) => {
        if (cancelled) return;
        setSessions(sess);
        setSubjects(subj);
        setStudents(stud);
      })
      .catch((err) => !cancelled && setError(errorText(err, "Could not load your overview.")))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, []);

  const data = useMemo(() => {
    const completed = sessions.filter(isFinished).sort((a, b) => b.created_at.localeCompare(a.created_at));
    const weekStart = startOfWeek().toISOString();
    const scored = completed.filter((s) => s.total_score != null);
    return {
      review: completed.filter(needsReview),
      recent: completed.slice(0, 5),
      thisWeek: completed.filter((s) => s.created_at >= weekStart).length,
      average: scored.length ? scored.reduce((sum, s) => sum + (s.total_score ?? 0), 0) / scored.length : null,
    };
  }, [sessions]);

  const steps = [
    { done: subjects.length > 0, label: "Create a subject", hint: "Students pick it before their viva.", href: "/teacher/subjects" },
    {
      done: subjects.some((s) => (s.document_count ?? 0) > 0),
      label: "Upload course material",
      hint: "Notes or textbook chapters the questions are based on.",
      href: subjects[0] ? `/teacher/materials?subject=${subjects[0].id}` : "/teacher/subjects",
    },
    { done: students.length > 0, label: "Import your class list", hint: "Register numbers, names and emails from a CSV.", href: "/teacher/students" },
  ];
  const setupDone = steps.every((s) => s.done);

  const tiles = [
    { label: "Need review", value: data.review.length, href: "/teacher/sessions?filter=review", hint: "Flagged by the voice check or proctoring" },
    { label: "Completed this week", value: data.thisWeek, href: "/teacher/sessions", hint: "Since Monday" },
    { label: "Students", value: students.length, href: "/teacher/students", hint: "On your class lists" },
    {
      label: "Average score",
      value: data.average != null ? `${data.average.toFixed(1)}/10` : "—",
      href: "/teacher/analytics",
      hint: "Across completed vivas",
    },
  ];

  const firstName = user?.full_name?.replace(/^(Prof\.|Dr\.|Mr\.|Ms\.|Mrs\.)\s*/i, "").split(" ")[0];

  return (
    <>
      <PageHeader
        title={firstName ? `Welcome, ${firstName}` : "Overview"}
        description="What needs your attention, at a glance."
      />

      {error && <ErrorBanner message={error} />}

      {!loading && !setupDone && (
        <section className={`${card} p-5 space-y-3`} aria-labelledby="setup-heading">
          <h2 id="setup-heading" className="text-sm font-semibold text-[var(--text-primary)]">
            Get your class ready ({steps.filter((s) => s.done).length} of {steps.length} done)
          </h2>
          <ol className="space-y-2">
            {steps.map((step) => (
              <li key={step.label}>
                <Link
                  to={step.href}
                  className="flex items-center gap-3 p-3 rounded-xl hover:bg-[var(--bg-card-subtle)] transition-colors"
                >
                  {step.done ? (
                    <CheckCircle2 className="w-5 h-5 text-emerald-500 shrink-0" />
                  ) : (
                    <Circle className="w-5 h-5 text-[var(--text-muted)] shrink-0" />
                  )}
                  <span className="flex-1 min-w-0">
                    <span className={`block text-sm font-semibold ${step.done ? "text-[var(--text-muted)] line-through" : "text-[var(--text-primary)]"}`}>
                      {step.label}
                    </span>
                    <span className="block text-xs text-[var(--text-muted)]">{step.hint}</span>
                  </span>
                  {!step.done && <ChevronRight className="w-4 h-4 text-[var(--text-muted)]" />}
                </Link>
              </li>
            ))}
          </ol>
        </section>
      )}

      <section aria-label="Summary" className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {tiles.map((t) => (
          <Link
            key={t.label}
            to={t.href}
            className={`${card} p-4 hover:border-[var(--border-focus)] transition-colors focus-visible:outline-none focus-visible:border-[var(--border-focus)]`}
          >
            <div className="text-xs text-[var(--text-secondary)]">{t.label}</div>
            <div className="font-editorial text-3xl text-[var(--text-primary)] mt-1">{loading ? "…" : t.value}</div>
            <div className="text-[11px] text-[var(--text-muted)] mt-1">{t.hint}</div>
          </Link>
        ))}
      </section>

      {loading ? (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          {[0, 1].map((i) => (
            <div key={i} className={`${card} h-56 animate-pulse`} />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          <Panel
            title="Needs your review"
            link="/teacher/sessions?filter=review"
            linkLabel="See all"
            empty="Nothing flagged. You're all caught up."
            sessions={data.review.slice(0, 5)}
          />
          <Panel
            title="Recently completed"
            link="/teacher/sessions"
            linkLabel="All vivas"
            empty="No completed vivas yet."
            sessions={data.recent}
          />
        </div>
      )}
    </>
  );
}
