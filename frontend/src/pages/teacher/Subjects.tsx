import { Link } from "react-router";
import { useEffect, useState } from "react";
import { api, School, SCHOOL_LABELS, Subject, type ProctoringMode } from "@/lib/api";
import Button from "@/components/ui/Button";
import { ErrorBanner, PageHeader, card, fieldClass } from "@/components/teacher/shared";
import { errorText } from "@/lib/teacher";
import { FolderOpen, Plus } from "lucide-react";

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
const proctoringHint = (mode: ProctoringMode) => PROCTORING_OPTIONS.find((o) => o.value === mode)?.hint ?? "";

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
  const [proctoringMode, setProctoringMode] = useState<ProctoringMode>("advisory");
  const [savingModeFor, setSavingModeFor] = useState<string | null>(null);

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
        proctoring_mode: proctoringMode,
      });
      setSubjects((prev) => [...prev, created]);
      setName("");
      setCode("");
      setDescription("");
      setSchool("general");
      setProgram("");
      setProctoringMode("advisory");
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

  const handleModeChange = async (subjectId: string, next: ProctoringMode) => {
    setSavingModeFor(subjectId);
    setError(null);
    try {
      const updated = await api.updateSubject(subjectId, { proctoring_mode: next });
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
                <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)]" title={proctoringHint(s.proctoring_mode ?? "advisory")}>
                  <select
                    aria-label={`Proctoring for ${s.name}`}
                    value={s.proctoring_mode ?? "advisory"}
                    disabled={savingModeFor === s.id}
                    onChange={(e) => void handleModeChange(s.id, e.target.value as ProctoringMode)}
                    className={`${fieldClass} py-1 text-xs`}
                  >
                    {PROCTORING_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </label>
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
    </>
  );
}
