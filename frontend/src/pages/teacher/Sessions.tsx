import { Link, useSearchParams } from "react-router";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, Subject, VivaSession } from "@/lib/api";
import Button from "@/components/ui/Button";
import { ErrorBanner, FlagBadge, PageHeader, ProctorBadge, StatusBadge, card, fieldClass } from "@/components/teacher/shared";
import { errorText, formatDateTime, formatScore, isFinished, needsReview, studentLabel } from "@/lib/teacher";
import { ChevronRight, RefreshCw, Search, X } from "lucide-react";

type StatusFilter = "all" | "completed" | "unfinished" | "review";

const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: "completed", label: "Completed" },
  { value: "review", label: "Needs review" },
  { value: "unfinished", label: "Unfinished" },
  { value: "all", label: "All" },
];

const isStatusFilter = (v: string | null): v is StatusFilter => STATUS_FILTERS.some((f) => f.value === v);

export default function TeacherSessionsPage() {
  const [sessions, setSessions] = useState<VivaSession[]>([]);
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [searchParams, setSearchParams] = useSearchParams();
  const [query, setQuery] = useState("");
  // Moodle launches open the page on their activity's subject.
  const [subjectId, setSubjectId] = useState(() => searchParams.get("subject") ?? "all");
  const ltiLaunchId = searchParams.get("lti_launch");
  // Completed vivas are what teachers review; unfinished attempts are one click away.
  const urlFilter = searchParams.get("filter");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(isStatusFilter(urlFilter) ? urlFilter : "completed");
  const studentId = searchParams.get("student");

  const clearStudent = () => {
    const next = new URLSearchParams(searchParams);
    next.delete("student");
    setSearchParams(next);
  };

  const loadData = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const [sessList, subjList] = await Promise.all([api.listSessions(), api.listSubjects()]);
      setSessions(sessList);
      setSubjects(subjList);
    } catch (err) {
      setLoadError(
        errorText(err, "Unable to reach the VivaIQ server. Check that the backend is running and you are signed in as a teacher.")
      );
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => void loadData(), 0);
    return () => clearTimeout(timer);
  }, [loadData]);

  const scoped = useMemo(() => (studentId ? sessions.filter((s) => s.student_id === studentId) : sessions), [sessions, studentId]);
  const scopedStudent = studentId ? scoped[0] : undefined;

  const counts = useMemo(
    () => ({
      all: scoped.length,
      completed: scoped.filter(isFinished).length,
      unfinished: scoped.filter((s) => !isFinished(s)).length,
      review: scoped.filter(needsReview).length,
    }),
    [scoped]
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return scoped
      .filter((s) => subjectId === "all" || s.subject_id === subjectId)
      .filter((s) => {
        if (statusFilter === "completed") return isFinished(s);
        if (statusFilter === "unfinished") return !isFinished(s);
        if (statusFilter === "review") return needsReview(s);
        return true;
      })
      .filter(
        (s) =>
          !q ||
          (s.student_name || "").toLowerCase().includes(q) ||
          (s.student_register_number || "").toLowerCase().includes(q) ||
          (s.subject_name || "").toLowerCase().includes(q) ||
          (s.subject_code || "").toLowerCase().includes(q)
      )
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
  }, [scoped, query, subjectId, statusFilter]);

  return (
    <>
      <PageHeader
        title="Vivas"
        description="Open a viva to hear the answers, read transcripts, add notes or adjust the grade."
        actions={
          <Button className="gap-1.5" size="sm" variant="outline" onClick={loadData} isLoading={isLoading}>
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </Button>
        }
      />

      {loadError && <ErrorBanner message={loadError} />}

      {ltiLaunchId && (
        <div className={`${card} p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-sm`}>
          <span className="text-[var(--text-secondary)]">
            Opened from Moodle. Showing vivas for this activity&rsquo;s subject; scores are sent to its Moodle gradebook.
          </span>
          <Link
            to={`/lti/setup?launch=${encodeURIComponent(ltiLaunchId)}`}
            className="text-xs font-semibold text-[var(--accent-primary)] hover:underline whitespace-nowrap"
          >
            Change subject
          </Link>
        </div>
      )}

      {/* Filters */}
      <div className={`${card} p-4 space-y-3`}>
        <div className="flex flex-col sm:flex-row gap-3">
          <label className="relative flex-1">
            <span className="sr-only">Search sessions</span>
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="search"
              placeholder="Search register number, student or subject…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className={`${fieldClass} pl-9`}
            />
          </label>
          <label className="sm:w-64">
            <span className="sr-only">Subject</span>
            <select value={subjectId} onChange={(e) => setSubjectId(e.target.value)} className={fieldClass}>
              <option value="all">All subjects</option>
              {subjects.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.code} · {s.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        {studentId && (
          <div className="flex items-center gap-2 text-xs">
            <span className="text-[var(--text-secondary)]">
              Showing vivas for{" "}
              <strong className="text-[var(--text-primary)]">
                {scopedStudent ? studentLabel(scopedStudent.student_name, scopedStudent.student_register_number) : "one student"}
              </strong>
            </span>
            <button
              onClick={clearStudent}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[var(--bg-card-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-3 h-3" />
              Show everyone
            </button>
          </div>
        )}
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by status">
          {STATUS_FILTERS.map(({ value, label }) => (
            <button
              key={value}
              onClick={() => setStatusFilter(value)}
              aria-pressed={statusFilter === value}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                statusFilter === value
                  ? "bg-[var(--accent-primary)] text-[var(--accent-contrast)]"
                  : "bg-[var(--bg-card-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              {label} <span className="opacity-70">({counts[value]})</span>
            </button>
          ))}
        </div>
      </div>

      {/* List */}
      {isLoading && sessions.length === 0 ? (
        <div className="space-y-2" role="status" aria-label="Loading sessions">
          {[0, 1, 2].map((i) => (
            <div key={i} className={`${card} h-[68px] animate-pulse`} />
          ))}
        </div>
      ) : visible.length === 0 ? (
        <div className={`${card} p-10 text-center text-sm text-[var(--text-muted)]`}>
          {sessions.length === 0
            ? "No viva sessions yet. When students take a viva it will appear here."
            : "No sessions match these filters."}
        </div>
      ) : (
        <ul className={`${card} divide-y divide-[var(--border-default)] overflow-hidden`}>
          {visible.map((s) => (
            <li key={s.id}>
              <Link
                to={`/teacher/sessions/${s.id}`}
                className="flex items-center gap-4 px-4 py-3.5 hover:bg-[var(--bg-card-subtle)] transition-colors focus-visible:outline-none focus-visible:bg-[var(--bg-card-subtle)]"
              >
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-semibold text-[var(--text-primary)] truncate">
                    {s.student_name || "Student"}
                    {s.student_register_number && (
                      <span className="ml-2 font-mono text-xs font-normal text-[var(--text-muted)]">{s.student_register_number}</span>
                    )}
                  </div>
                  {/* Subject and date stack on phones so the date is never truncated away. */}
                  <div className="text-xs text-[var(--text-secondary)] sm:truncate">
                    <span className="block sm:inline truncate">{s.subject_name || "Course viva"}</span>
                    <span className="hidden sm:inline"> · </span>
                    <span className="block sm:inline text-[var(--text-muted)] sm:text-[var(--text-secondary)]">
                      {formatDateTime(s.created_at)}
                    </span>
                  </div>
                  <div className="flex flex-wrap sm:hidden gap-1.5 mt-1.5">
                    <StatusBadge status={s.status} />
                    <FlagBadge session={s} />
                    <ProctorBadge session={s} />
                  </div>
                </div>
                <div className="hidden sm:flex flex-wrap justify-end items-center gap-2">
                  <StatusBadge status={s.status} />
                  <FlagBadge session={s} />
                  <ProctorBadge session={s} />
                </div>
                <div className="w-14 text-right font-editorial text-lg text-[var(--text-primary)]">
                  {isFinished(s) ? formatScore(s.total_score) : "—"}
                </div>
                <ChevronRight className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
