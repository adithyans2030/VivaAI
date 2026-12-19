import { Link } from "react-router";
import { useEffect, useState } from "react";
import { api, bloomLabel, School, SCHOOL_LABELS, Subject, type ProctoringMode } from "@/lib/api";
import Button from "@/components/ui/Button";
import { ErrorBanner, PageHeader, card, fieldClass } from "@/components/teacher/shared";
import { errorText } from "@/lib/teacher";
import SyllabusEditor from "@/components/teacher/SyllabusEditor";
import { FolderOpen, ListTree, Plus } from "lucide-react";

const PROCTORING_OPTIONS: { value: ProctoringMode; label: string; hint: string }[] = [
  {
    value: "advisory",
    label: "Proctoring: advisory",
    hint: "Camera and browser checks are recorded for you to review. The viva never waits for them.",
  },
  {
    value: "required",
    label: "Proctoring: required",
    hint: "Each new question waits until the student's camera and face check are working. Students on weak devices may be held up.",
  },
  { value: "off", label: "Proctoring: off", hint: "No camera, no checks. For practice vivas." },
];
const IDENTITY_HINT =
  "After each viva, its answers and a few random camera photos are compared with each other, to show whether the same person " +
  "took the whole viva. This uses biometric data: each student is asked to agree, and may refuse. Check your institution allows it.";
const proctoringHint = (mode: ProctoringMode) => PROCTORING_OPTIONS.find((o) => o.value === mode)?.hint ?? "";

const LEVELS = [1, 2, 3, 4, 5, 6];

/** Two selects for the lowest and highest Bloom's level. Each offers only levels that keep min <= max. */
function BloomRange({
  min,
  max,
  onChange,
  disabled,
  compact,
  subjectName,
}: {
  min: number;
  max: number;
  onChange: (min: number, max: number) => void;
  disabled?: boolean;
  compact?: boolean;
  subjectName?: string;
}) {
  const select = compact ? `${fieldClass} py-1 text-xs` : fieldClass;
  const suffix = subjectName ? ` for ${subjectName}` : "";
  return (
    <div className="flex items-center gap-2">
      <select
        aria-label={`Lowest Bloom's level${suffix}`}
        value={min}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value), max)}
        className={select}
      >
        {LEVELS.filter((l) => l <= max).map((l) => (
          <option key={l} value={l}>
            {bloomLabel(l)}
          </option>
        ))}
      </select>
      <span className="text-xs text-[var(--text-muted)] shrink-0">to</span>
      <select
        aria-label={`Highest Bloom's level${suffix}`}
        value={max}
        disabled={disabled}
        onChange={(e) => onChange(min, Number(e.target.value))}
        className={select}
      >
        {LEVELS.filter((l) => l >= min).map((l) => (
          <option key={l} value={l}>
            {bloomLabel(l)}
          </option>
        ))}
      </select>
    </div>
  );
}

export default function SubjectsPage() {
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [description, setDescription] = useState("");
  const [school, setSchool] = useState<School>("general");
  const [program, setProgram] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [savingSchoolFor, setSavingSchoolFor] = useState<string | null>(null);
  const [bloomMin, setBloomMin] = useState(1);
  const [bloomMax, setBloomMax] = useState(6);
  const [savingRangeFor, setSavingRangeFor] = useState<string | null>(null);
  const [editingSyllabus, setEditingSyllabus] = useState<Subject | null>(null);
  const [proctoringMode, setProctoringMode] = useState<ProctoringMode>("advisory");
  const [savingModeFor, setSavingModeFor] = useState<string | null>(null);
  const [identityChecks, setIdentityChecks] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .listSubjects()
      .then((list) => {
        if (cancelled) return;
        setSubjects(list);
        if (list.length === 0) setShowForm(true);
      })
      .catch((err) => !cancelled && setError(errorText(err, "Could not load subjects.")))
      .finally(() => !cancelled && setIsLoading(false));
    return () => {
      cancelled = true;
    };
  }, []);

  const canSave = name.trim().length >= 2 && code.trim().length >= 2;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setIsSaving(true);
    setError(null);
    try {
      const created = await api.createSubject({
        name: name.trim(),
        code: code.trim().toUpperCase(),
        description: description.trim(),
        school,
        program: program.trim(),
        bloom_min: bloomMin,
        bloom_max: bloomMax,
        proctoring_mode: proctoringMode,
        identity_checks: identityChecks && proctoringMode !== "off",
      });
      setSubjects((prev) => [...prev, created]);
      setName("");
      setCode("");
      setDescription("");
      setSchool("general");
      setProgram("");
      setBloomMin(1);
      setBloomMax(6);
      setProctoringMode("advisory");
      setIdentityChecks(false);
      setShowForm(false);
    } catch (err) {
      setError(`Could not create subject: ${errorText(err)}`);
    } finally {
      setIsSaving(false);
    }
  };

  const handleSchoolChange = async (subjectId: string, next: School) => {
    setSavingSchoolFor(subjectId);
    setError(null);
    try {
      const updated = await api.updateSubject(subjectId, { school: next });
      setSubjects((prev) => prev.map((s) => (s.id === subjectId ? { ...s, ...updated } : s)));
    } catch (err) {
      setError(`Could not change the school: ${errorText(err)}`);
    } finally {
      setSavingSchoolFor(null);
    }
  };

  const handleRangeChange = async (subjectId: string, min: number, max: number) => {
    setSavingRangeFor(subjectId);
    setError(null);
    try {
      const updated = await api.updateSubject(subjectId, { bloom_min: min, bloom_max: max });
      setSubjects((prev) => prev.map((s) => (s.id === subjectId ? { ...s, ...updated } : s)));
    } catch (err) {
      setError(`Could not change the Bloom's levels: ${errorText(err)}`);
    } finally {
      setSavingRangeFor(null);
    }
  };

  const handleProctoringChange = async (
    subjectId: string,
    change: Partial<Pick<Subject, "proctoring_mode" | "identity_checks">>,
  ) => {
    setSavingModeFor(subjectId);
    setError(null);
    try {
      const updated = await api.updateSubject(subjectId, change);
      setSubjects((prev) => prev.map((s) => (s.id === subjectId ? { ...s, ...updated } : s)));
    } catch (err) {
      setError(`Could not change proctoring: ${errorText(err)}`);
    } finally {
      setSavingModeFor(null);
    }
  };

  return (
    <>
      <PageHeader
        title="Subjects"
        description="Each subject has its own course material and its own vivas. Students choose a subject before they start."
        actions={
          !showForm && (
            <Button className="gap-1.5" size="sm" onClick={() => setShowForm(true)}>
              <Plus className="w-3.5 h-3.5" />
              New subject
            </Button>
          )
        }
      />

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {showForm && (
        <form onSubmit={handleCreate} className={`${card} p-5 sm:p-6 space-y-4`}>
          <h2 className="font-editorial text-lg text-[var(--text-primary)]">New subject</h2>
          <div className="grid grid-cols-1 sm:grid-cols-[1fr_180px] gap-3">
            <label className="space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Name</span>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Operating Systems" className={fieldClass} />
            </label>
            <label className="space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Code</span>
              <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="CS301" className={`${fieldClass} uppercase`} />
            </label>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">School</span>
              <select value={school} onChange={(e) => setSchool(e.target.value as School)} className={fieldClass}>
                {(Object.keys(SCHOOL_LABELS) as School[]).map((key) => (
                  <option key={key} value={key}>
                    {SCHOOL_LABELS[key]}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Programme (optional)</span>
              <input value={program} onChange={(e) => setProgram(e.target.value)} placeholder="BSc Computer Science" className={fieldClass} />
            </label>
          </div>
          <p className="text-[11px] text-[var(--text-muted)] -mt-1">
            The school sets how questions are asked: case facts for Law, vignettes for Psychology, worked figures for Commerce.
          </p>
          <div className="space-y-1.5">
            <span className="block text-xs font-medium text-[var(--text-secondary)]">Bloom&rsquo;s levels to ask at</span>
            <BloomRange
              min={bloomMin}
              max={bloomMax}
              onChange={(min, max) => {
                setBloomMin(min);
                setBloomMax(max);
              }}
            />
            <span className="block text-[11px] text-[var(--text-muted)]">
              Questions start at L2, or your lowest level if that is higher, and move up or down only within this range. For
              example, L1 to L4 for a first-year course.
            </span>
          </div>
          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-[var(--text-secondary)]">Description (shown to students)</span>
            <textarea
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Processes, scheduling, memory management and concurrency."
              className={fieldClass}
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-[var(--text-secondary)]">Proctoring</span>
            <select
              value={proctoringMode}
              onChange={(e) => setProctoringMode(e.target.value as ProctoringMode)}
              className={fieldClass}
            >
              {PROCTORING_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <span className="block text-[11px] text-[var(--text-muted)]">{proctoringHint(proctoringMode)}</span>
          </label>
          {proctoringMode !== "off" && (
            <label className="flex items-start gap-2.5 cursor-pointer">
              <input
                type="checkbox"
                checked={identityChecks}
                onChange={(e) => setIdentityChecks(e.target.checked)}
                className="mt-0.5 w-4 h-4 cursor-pointer accent-[var(--accent-primary)]"
              />
              <span>
                <span className="block text-xs font-medium text-[var(--text-secondary)]">Voice and photo checks</span>
                <span className="block text-[11px] text-[var(--text-muted)]">{IDENTITY_HINT}</span>
              </span>
            </label>
          )}
          <div className="flex justify-end gap-2">
            {subjects.length > 0 && (
              <Button className="gap-1.5" type="button" variant="ghost" size="sm" onClick={() => setShowForm(false)}>
                Cancel
              </Button>
            )}
            <Button className="gap-1.5" type="submit" size="sm" isLoading={isSaving} disabled={!canSave}>
              Create subject
            </Button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className={`${card} h-24 animate-pulse`} role="status" aria-label="Loading subjects" />
      ) : (
        subjects.length > 0 && (
          <ul className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {subjects.map((s) => (
              <li key={s.id} className={`${card} p-5 space-y-3`}>
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--accent-primary)] font-mono">{s.code}</div>
                <h3 className="font-editorial text-xl text-[var(--text-primary)]">{s.name}</h3>
                {s.description && <p className="text-xs text-[var(--text-secondary)] line-clamp-2">{s.description}</p>}
                <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                  <span className="shrink-0">School</span>
                  <select
                    aria-label={`School for ${s.name}`}
                    value={s.school ?? "general"}
                    disabled={savingSchoolFor === s.id}
                    onChange={(e) => void handleSchoolChange(s.id, e.target.value as School)}
                    className={`${fieldClass} py-1 text-xs`}
                  >
                    {(Object.keys(SCHOOL_LABELS) as School[]).map((key) => (
                      <option key={key} value={key}>
                        {SCHOOL_LABELS[key]}
                      </option>
                    ))}
                  </select>
                  {s.program && <span className="shrink-0 text-[var(--text-muted)]">{s.program}</span>}
                </label>
                <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                  <span className="shrink-0">Levels</span>
                  <BloomRange
                    compact
                    subjectName={s.name}
                    min={s.bloom_min ?? 1}
                    max={s.bloom_max ?? 6}
                    disabled={savingRangeFor === s.id}
                    onChange={(min, max) => void handleRangeChange(s.id, min, max)}
                  />
                </div>
                <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)]" title={proctoringHint(s.proctoring_mode ?? "advisory")}>
                  <select
                    aria-label={`Proctoring for ${s.name}`}
                    value={s.proctoring_mode ?? "advisory"}
                    disabled={savingModeFor === s.id}
                    onChange={(e) => void handleProctoringChange(s.id, { proctoring_mode: e.target.value as ProctoringMode })}
                    className={`${fieldClass} py-1 text-xs`}
                  >
                    {PROCTORING_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </label>
                {s.proctoring_mode !== "off" && (
                  <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer" title={IDENTITY_HINT}>
                    <input
                      type="checkbox"
                      checked={s.identity_checks}
                      disabled={savingModeFor === s.id}
                      onChange={(e) => void handleProctoringChange(s.id, { identity_checks: e.target.checked })}
                      className="w-4 h-4 cursor-pointer accent-[var(--accent-primary)]"
                    />
                    Voice and photo checks
                  </label>
                )}
                <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                  <span>
                    {(s.units?.length ?? 0) + (s.course_outcomes?.length ?? 0) === 0
                      ? "No syllabus units or outcomes"
                      : `${s.units?.length ?? 0} unit${s.units?.length === 1 ? "" : "s"}, ${s.course_outcomes?.length ?? 0} outcome${
                          s.course_outcomes?.length === 1 ? "" : "s"
                        }`}
                  </span>
                  <button
                    type="button"
                    onClick={() => setEditingSyllabus(s)}
                    className="inline-flex items-center gap-1.5 font-semibold text-[var(--accent-primary)] hover:underline cursor-pointer"
                  >
                    <ListTree className="w-3.5 h-3.5" />
                    Units &amp; outcomes
                  </button>
                </div>
                <div className="pt-3 border-t border-[var(--border-default)] flex items-center justify-between text-xs">
                  <span className="text-[var(--text-muted)]">
                    {s.document_count ?? 0} document{s.document_count === 1 ? "" : "s"}
                  </span>
                  <Link
                    to={`/teacher/materials?subject=${s.id}`}
                    className="inline-flex items-center gap-1.5 font-semibold text-[var(--accent-primary)] hover:underline"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    Manage material
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        )
      )}

      {editingSyllabus && (
        <SyllabusEditor
          subject={editingSyllabus}
          onClose={() => setEditingSyllabus(null)}
          onSaved={(updated) => {
            setSubjects((prev) => prev.map((s) => (s.id === updated.id ? { ...s, ...updated } : s)));
            setEditingSyllabus(null);
          }}
        />
      )}
    </>
  );
}
