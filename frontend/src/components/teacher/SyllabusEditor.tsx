import { useMemo, useState } from "react";
import { api, bloomLabel, type CourseOutcome, type Subject, type SyllabusUnit } from "@/lib/api";
import Button from "@/components/ui/Button";
import Badge from "@/components/ui/Badge";
import { ErrorBanner, card, fieldClass } from "@/components/teacher/shared";
import { errorText } from "@/lib/teacher";
import { Plus, Trash2, X } from "lucide-react";

// While editing, units point at outcomes by a local id, so renaming CO2 keeps the units that use it.
interface DraftOutcome {
  id: string;
  code: string;
  description: string;
  bloom_level: number | null;
}

interface DraftUnit {
  id: string;
  number: string;
  title: string;
  topics: string;
  outcomeIds: string[];
}

let nextId = 0;
const newId = () => `d${++nextId}`;

const normalizeCode = (code: string) => code.replace(/\s+/g, "").toUpperCase();

function toDraft(subject: Subject): { outcomes: DraftOutcome[]; units: DraftUnit[] } {
  const outcomes = (subject.course_outcomes ?? []).map((o) => ({
    id: newId(),
    code: o.code,
    description: o.description,
    bloom_level: o.bloom_level ?? null,
  }));
  const idByCode = new Map(outcomes.map((o) => [o.code, o.id]));
  const units = (subject.units ?? []).map((u) => ({
    id: newId(),
    number: String(u.number),
    title: u.title,
    topics: u.topics,
    outcomeIds: u.course_outcomes.map((c) => idByCode.get(c)).filter((id): id is string => !!id),
  }));
  return { outcomes, units };
}

/** First problem with the draft, in the order a teacher would fix them; null when it can be saved. */
function findProblem(outcomes: DraftOutcome[], units: DraftUnit[]): string | null {
  const seen = new Set<string>();
  for (const [i, o] of outcomes.entries()) {
    const code = normalizeCode(o.code);
    if (!code) return `Outcome ${i + 1} needs a code, such as CO${i + 1}.`;
    if (!/^[A-Z0-9]{1,10}$/.test(code)) return `${o.code}: a code may contain only letters and digits.`;
    if (seen.has(code)) return `The code ${code} is used twice.`;
    seen.add(code);
    if (!o.description.trim()) return `${code} needs a description.`;
  }
  const numbers = new Set<number>();
  for (const [i, u] of units.entries()) {
    const n = Number(u.number);
    if (!Number.isInteger(n) || n < 1 || n > 99) return `Unit ${i + 1} needs a number from 1 to 99.`;
    if (numbers.has(n)) return `Unit number ${n} is used twice.`;
    numbers.add(n);
    if (!u.title.trim()) return `Unit ${n} needs a title.`;
  }
  return null;
}

export default function SyllabusEditor({
  subject,
  onClose,
  onSaved,
}: {
  subject: Subject;
  onClose: () => void;
  onSaved: (updated: Subject) => void;
}) {
  const initial = useMemo(() => toDraft(subject), [subject]);
  const [outcomes, setOutcomes] = useState<DraftOutcome[]>(initial.outcomes);
  const [units, setUnits] = useState<DraftUnit[]>(initial.units);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const problem = findProblem(outcomes, units);

  const addOutcome = () => {
    const used = new Set(outcomes.map((o) => normalizeCode(o.code)));
    let n = outcomes.length + 1;
    while (used.has(`CO${n}`)) n += 1;
    setOutcomes((prev) => [...prev, { id: newId(), code: `CO${n}`, description: "", bloom_level: null }]);
  };
  const updateOutcome = (id: string, patch: Partial<DraftOutcome>) =>
    setOutcomes((prev) => prev.map((o) => (o.id === id ? { ...o, ...patch } : o)));
  const removeOutcome = (id: string) => {
    setOutcomes((prev) => prev.filter((o) => o.id !== id));
    setUnits((prev) => prev.map((u) => ({ ...u, outcomeIds: u.outcomeIds.filter((x) => x !== id) })));
  };

  const addUnit = () => {
    const highest = Math.max(0, ...units.map((u) => Number(u.number) || 0));
    setUnits((prev) => [...prev, { id: newId(), number: String(highest + 1), title: "", topics: "", outcomeIds: [] }]);
  };
  const updateUnit = (id: string, patch: Partial<DraftUnit>) =>
    setUnits((prev) => prev.map((u) => (u.id === id ? { ...u, ...patch } : u)));
  const toggleUnitOutcome = (unitId: string, outcomeId: string) =>
    setUnits((prev) =>
      prev.map((u) =>
        u.id !== unitId
          ? u
          : {
              ...u,
              outcomeIds: u.outcomeIds.includes(outcomeId)
                ? u.outcomeIds.filter((x) => x !== outcomeId)
                : [...u.outcomeIds, outcomeId],
            },
      ),
    );

  const handleSave = async () => {
    if (problem) return;
    setIsSaving(true);
    setError(null);
    const codeById = new Map(outcomes.map((o) => [o.id, normalizeCode(o.code)]));
    const payloadOutcomes: CourseOutcome[] = outcomes.map((o) => ({
      code: normalizeCode(o.code),
      description: o.description.trim(),
      bloom_level: o.bloom_level,
    }));
    const payloadUnits: SyllabusUnit[] = units.map((u) => ({
      number: Number(u.number),
      title: u.title.trim(),
      topics: u.topics.trim(),
      course_outcomes: u.outcomeIds.map((id) => codeById.get(id)).filter((c): c is string => !!c),
    }));
    try {
      const updated = await api.updateSubject(subject.id, { course_outcomes: payloadOutcomes, units: payloadUnits });
      onSaved(updated);
    } catch (err) {
      setError(`Could not save the syllabus: ${errorText(err)}`);
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="syllabus-title"
    >
      <div className={`${card} w-full max-w-3xl max-h-[90vh] flex flex-col shadow-2xl`}>
        <div className="flex items-start justify-between gap-4 p-6 pb-4 border-b border-[var(--border-default)]">
          <div>
            <Badge variant="eyebrow" className="mb-1">
              {subject.code}
            </Badge>
            <h3 id="syllabus-title" className="font-editorial text-xl text-[var(--text-primary)]">
              Units &amp; course outcomes
            </h3>
            <p className="text-xs text-[var(--text-secondary)] mt-1 max-w-xl">
              Each viva question is drawn from the unit asked about least so far, and tagged with one of that unit&rsquo;s
              outcomes, so reports can show a score per outcome. Leave both empty to examine from anywhere in the material.
            </p>
          </div>
          <button
            onClick={onClose}
            aria-label="Close"
            className="p-1 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="overflow-y-auto p-6 space-y-6">
          {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

          {/* Outcomes */}
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-sm font-semibold text-[var(--text-primary)]">Course outcomes</h4>
              <Button type="button" size="sm" variant="ghost" className="gap-1.5" onClick={addOutcome}>
                <Plus className="w-3.5 h-3.5" />
                Add outcome
              </Button>
            </div>
            {outcomes.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No outcomes yet.</p>
            ) : (
              <ul className="space-y-2">
                {outcomes.map((o) => (
                  <li key={o.id} className="grid grid-cols-[88px_1fr_150px_auto] gap-2 items-start">
                    <input
                      aria-label="Outcome code"
                      value={o.code}
                      onChange={(e) => updateOutcome(o.id, { code: e.target.value })}
                      className={`${fieldClass} uppercase font-mono text-xs`}
                    />
                    <input
                      aria-label={`Description of ${o.code || "outcome"}`}
                      value={o.description}
                      onChange={(e) => updateOutcome(o.id, { description: e.target.value })}
                      placeholder="Apply Article 19 restrictions to a set of facts"
                      className={fieldClass}
                    />
                    <select
                      aria-label={`Bloom's level of ${o.code || "outcome"}`}
                      value={o.bloom_level ?? ""}
                      onChange={(e) => updateOutcome(o.id, { bloom_level: e.target.value ? Number(e.target.value) : null })}
                      className={fieldClass}
                    >
                      <option value="">Level: not set</option>
                      {[1, 2, 3, 4, 5, 6].map((l) => (
                        <option key={l} value={l}>
                          {bloomLabel(l)}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() => removeOutcome(o.id)}
                      aria-label={`Remove ${o.code || "outcome"}`}
                      className="p-2 rounded-lg text-[var(--text-muted)] hover:text-[var(--error-text)] cursor-pointer"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Units */}
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-sm font-semibold text-[var(--text-primary)]">Units</h4>
              <Button type="button" size="sm" variant="ghost" className="gap-1.5" onClick={addUnit}>
                <Plus className="w-3.5 h-3.5" />
                Add unit
              </Button>
            </div>
            {units.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No units yet.</p>
            ) : (
              <ul className="space-y-3">
                {units.map((u) => (
                  <li key={u.id} className="p-3 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-2">
                    <div className="grid grid-cols-[72px_1fr_auto] gap-2 items-start">
                      <input
                        aria-label="Unit number"
                        type="number"
                        min={1}
                        max={99}
                        value={u.number}
                        onChange={(e) => updateUnit(u.id, { number: e.target.value })}
                        className={fieldClass}
                      />
                      <input
                        aria-label={`Title of unit ${u.number}`}
                        value={u.title}
                        onChange={(e) => updateUnit(u.id, { title: e.target.value })}
                        placeholder="Fundamental Rights"
                        className={fieldClass}
                      />
                      <button
                        type="button"
                        onClick={() => setUnits((prev) => prev.filter((x) => x.id !== u.id))}
                        aria-label={`Remove unit ${u.number}`}
                        className="p-2 rounded-lg text-[var(--text-muted)] hover:text-[var(--error-text)] cursor-pointer"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                    <textarea
                      aria-label={`Topics of unit ${u.number}`}
                      rows={2}
                      value={u.topics}
                      onChange={(e) => updateUnit(u.id, { topics: e.target.value })}
                      placeholder="Topics, as in the syllabus: Article 19(1)(a), reasonable restrictions, sedition"
                      className={fieldClass}
                    />
                    {outcomes.length > 0 && (
                      <fieldset className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                        <legend className="sr-only">Outcomes served by unit {u.number}</legend>
                        <span className="text-[11px] text-[var(--text-muted)]">Serves:</span>
                        {outcomes.map((o) => (
                          <label key={o.id} className="inline-flex items-center gap-1 text-xs text-[var(--text-secondary)]">
                            <input
                              type="checkbox"
                              checked={u.outcomeIds.includes(o.id)}
                              onChange={() => toggleUnitOutcome(u.id, o.id)}
                            />
                            {normalizeCode(o.code) || "?"}
                          </label>
                        ))}
                        {u.outcomeIds.length === 0 && (
                          <span className="text-[11px] text-[var(--text-muted)]">none ticked: any outcome</span>
                        )}
                      </fieldset>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        <div className="flex items-center justify-between gap-3 p-4 px-6 border-t border-[var(--border-default)]">
          <span className="text-xs text-[var(--error-text)]">{problem}</span>
          <div className="flex gap-2 shrink-0">
            <Button type="button" variant="ghost" size="sm" onClick={onClose}>
              Cancel
            </Button>
            <Button type="button" size="sm" onClick={handleSave} isLoading={isSaving} disabled={!!problem}>
              Save syllabus
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
