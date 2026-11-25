import { Link } from "react-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, StudentImportResult, StudentRosterItem } from "@/lib/api";
import Button from "@/components/ui/Button";
import { ErrorBanner, PageHeader, card, fieldClass } from "@/components/teacher/shared";
import { errorText, formatDate, scoreTone } from "@/lib/teacher";
import { Download, FileDown, KeyRound, Search, Upload, X } from "lucide-react";

const TEMPLATE = "register_number,full_name,email\n2347123,Meera Nair,meera.nair@example.edu\n";

function downloadCsv(filename: string, rows: string[][]) {
  const escape = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);
  const blob = new Blob([rows.map((r) => r.map(escape).join(",")).join("\n") + "\n"], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function ImportPanel({ onClose, onImported }: { onClose: () => void; onImported: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<StudentImportResult | null>(null);

  const handleImport = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.importStudents(file);
      setResult(res);
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
      if (res.created.length) onImported();
    } catch (err) {
      setError(errorText(err, "Import failed."));
    } finally {
      setBusy(false);
    }
  };

  const downloadPasswords = () =>
    result &&
    downloadCsv("new-student-passwords.csv", [
      ["register_number", "full_name", "email", "temporary_password"],
      ...result.created.map((c) => [c.register_number, c.full_name, c.email, c.temporary_password]),
    ]);

  return (
    <section className={`${card} p-5 sm:p-6 space-y-4`} aria-labelledby="import-heading">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 id="import-heading" className="font-editorial text-lg text-[var(--text-primary)]">
            Import a class list
          </h2>
          <p className="text-xs text-[var(--text-secondary)] mt-1 max-w-xl">
            Upload a CSV with three columns: <strong>register number</strong>, <strong>name</strong> and{" "}
            <strong>email</strong>. Each new student gets a temporary password and chooses their own the first time
            they sign in. Students who already have an account are skipped.
          </p>
        </div>
        <button onClick={onClose} aria-label="Close import" className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer">
          <X className="w-4 h-4" />
        </button>
      </div>

      {!result && (
        <div className="flex flex-col sm:flex-row sm:items-center gap-3">
          <input
            ref={fileRef}
            type="file"
            accept=".csv,text/csv"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="text-sm text-[var(--text-secondary)] file:mr-3 file:px-3 file:py-1.5 file:rounded-lg file:border file:border-[var(--border-default)] file:bg-[var(--bg-card-subtle)] file:text-[var(--text-primary)] file:text-xs file:font-semibold file:cursor-pointer"
          />
          <div className="flex gap-2 sm:ml-auto">
            <Button size="sm" variant="ghost" onClick={() => downloadCsv("class-list-template.csv", TEMPLATE.trim().split("\n").map((l) => l.split(",")))}>
              <FileDown className="w-3.5 h-3.5" />
              Template
            </Button>
            <Button size="sm" onClick={handleImport} disabled={!file} isLoading={busy}>
              <Upload className="w-3.5 h-3.5" />
              Import
            </Button>
          </div>
        </div>
      )}

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {result && (
        <div className="space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <p className="text-sm text-[var(--text-primary)]">
              <strong>{result.created.length}</strong> account{result.created.length === 1 ? "" : "s"} created
              {result.skipped.length > 0 && <>, <strong>{result.skipped.length}</strong> row{result.skipped.length === 1 ? "" : "s"} skipped</>}.
            </p>
            <div className="flex gap-2">
              {result.created.length > 0 && (
                <Button size="sm" onClick={downloadPasswords}>
                  <Download className="w-3.5 h-3.5" />
                  Download passwords
                </Button>
              )}
              <Button size="sm" variant="outline" onClick={() => setResult(null)}>
                Import another file
              </Button>
            </div>
          </div>

          {result.created.length > 0 && (
            <>
              <p className="text-xs text-amber-700 dark:text-amber-400">
                Temporary passwords are shown only now. Download them before closing this panel, and hand each
                student their own.
              </p>
              <div className="overflow-x-auto rounded-xl border border-[var(--border-default)]">
                <table className="w-full text-sm">
                  <thead className="bg-[var(--bg-card-subtle)] text-xs text-[var(--text-muted)] text-left">
                    <tr>
                      <th className="px-3 py-2 font-medium">Register no.</th>
                      <th className="px-3 py-2 font-medium">Name</th>
                      <th className="px-3 py-2 font-medium">Temporary password</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-default)]">
                    {result.created.map((c) => (
                      <tr key={c.register_number}>
                        <td className="px-3 py-2 font-mono text-xs">{c.register_number}</td>
                        <td className="px-3 py-2">{c.full_name}</td>
                        <td className="px-3 py-2 font-mono text-xs">{c.temporary_password}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {result.skipped.length > 0 && (
            <div>
              <h3 className="text-xs font-semibold text-[var(--text-secondary)] mb-1">Skipped rows</h3>
              <ul className="text-xs text-[var(--text-muted)] space-y-0.5">
                {result.skipped.map((s) => (
                  <li key={s.row}>
                    Row {s.row}
                    {s.register_number ? ` (${s.register_number})` : ""}: {s.reason}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

/** Class roster: register numbers, sign-in status, viva activity, imports and password resets. */
export default function StudentsPage() {
  const [students, setStudents] = useState<StudentRosterItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [showImport, setShowImport] = useState(false);
  const [reset, setReset] = useState<{ name: string; registerNumber: string | null; password: string } | null>(null);
  const [resettingId, setResettingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const list = await api.listStudents();
      setStudents(list);
      if (list.length === 0) setShowImport(true);
    } catch (err) {
      setError(errorText(err, "Could not load students."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return students;
    return students.filter((s) =>
      [s.register_number ?? "", s.full_name, s.email].some((v) => v.toLowerCase().includes(q))
    );
  }, [students, query]);

  const handleReset = async (s: StudentRosterItem) => {
    if (!window.confirm(`Give ${s.full_name} a new temporary password? Their current password will stop working.`)) return;
    setResettingId(s.id);
    setError(null);
    try {
      const res = await api.resetStudentPassword(s.id);
      setReset({ name: s.full_name, registerNumber: res.register_number, password: res.temporary_password });
      setStudents((prev) => prev.map((x) => (x.id === s.id ? { ...x, awaiting_first_login: true } : x)));
    } catch (err) {
      setError(errorText(err, "Could not reset the password."));
    } finally {
      setResettingId(null);
    }
  };

  const awaiting = students.filter((s) => s.awaiting_first_login).length;

  return (
    <>
      <PageHeader
        title="Students"
        description="Your class list. Students sign in with their register number."
        actions={
          !showImport && (
            <Button size="sm" onClick={() => setShowImport(true)}>
              <Upload className="w-3.5 h-3.5" />
              Import class list
            </Button>
          )
        }
      />

      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {showImport && <ImportPanel onClose={() => setShowImport(false)} onImported={load} />}

      {reset && (
        <div role="status" className={`${card} p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-[var(--border-focus)]`}>
          <p className="text-sm text-[var(--text-primary)]">
            New temporary password for <strong>{reset.name}</strong>
            {reset.registerNumber ? ` (${reset.registerNumber})` : ""}:{" "}
            <span className="font-mono px-2 py-0.5 rounded bg-[var(--bg-card-subtle)]">{reset.password}</span>
            <span className="block text-xs text-[var(--text-muted)] mt-1">Shown only now. They&rsquo;ll choose their own password when they sign in.</span>
          </p>
          <Button size="sm" variant="outline" onClick={() => setReset(null)}>
            Done
          </Button>
        </div>
      )}

      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        <label className="relative flex-1">
          <span className="sr-only">Search students</span>
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            type="search"
            placeholder="Search by register number, name or email…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className={`${fieldClass} pl-9`}
          />
        </label>
        {students.length > 0 && (
          <p className="text-xs text-[var(--text-muted)] shrink-0">
            {students.length} student{students.length === 1 ? "" : "s"}
            {awaiting > 0 && ` · ${awaiting} yet to sign in`}
          </p>
        )}
      </div>

      {loading ? (
        <div className={`${card} h-40 animate-pulse`} role="status" aria-label="Loading students" />
      ) : visible.length === 0 ? (
        <div className={`${card} p-10 text-center text-sm text-[var(--text-muted)]`}>
          {students.length === 0 ? "No students yet. Import your class list to get started." : "No students match your search."}
        </div>
      ) : (
        <div className={`${card} overflow-hidden`}>
          <table className="w-full text-sm">
            <thead className="hidden md:table-header-group bg-[var(--bg-card-subtle)] text-xs text-[var(--text-muted)] text-left">
              <tr>
                <th className="px-4 py-2.5 font-medium">Register no.</th>
                <th className="px-4 py-2.5 font-medium">Student</th>
                <th className="px-4 py-2.5 font-medium">Vivas</th>
                <th className="px-4 py-2.5 font-medium">Average</th>
                <th className="px-4 py-2.5 font-medium">Status</th>
                <th className="px-4 py-2.5 font-medium sr-only">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-default)]">
              {visible.map((s) => (
                <tr key={s.id} className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 p-4 md:table-row md:p-0">
                  <td className="md:px-4 md:py-3 font-mono text-xs text-[var(--text-secondary)] order-1">
                    {s.register_number ?? "—"}
                  </td>
                  <td className="md:px-4 md:py-3 col-span-2 md:col-span-1 order-3 md:order-none">
                    <div className="font-semibold text-[var(--text-primary)]">{s.full_name}</div>
                    <div className="text-xs text-[var(--text-muted)] truncate max-w-[260px]">{s.email}</div>
                  </td>
                  <td className="md:px-4 md:py-3 text-xs text-[var(--text-secondary)] order-4 md:order-none">
                    {s.completed_count} completed
                    {s.last_viva_at && <span className="block text-[var(--text-muted)]">Last: {formatDate(s.last_viva_at)}</span>}
                  </td>
                  <td className={`md:px-4 md:py-3 font-editorial order-5 md:order-none ${scoreTone(s.average_score)}`}>
                    {s.average_score != null ? `${s.average_score}/10` : "—"}
                  </td>
                  <td className="md:px-4 md:py-3 order-2 md:order-none text-right md:text-left">
                    {s.awaiting_first_login ? (
                      <span className="inline-flex px-2 py-0.5 rounded-md text-[10px] font-semibold uppercase tracking-wider border bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20">
                        Not signed in yet
                      </span>
                    ) : (
                      <span className="inline-flex px-2 py-0.5 rounded-md text-[10px] font-semibold uppercase tracking-wider border bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20">
                        Active
                      </span>
                    )}
                  </td>
                  <td className="md:px-4 md:py-3 col-span-2 md:col-span-1 order-6 md:order-none">
                    <div className="flex gap-3 md:justify-end text-xs font-semibold">
                      {s.viva_count > 0 && (
                        <Link to={`/teacher/sessions?student=${s.id}`} className="text-[var(--accent-primary)] hover:underline">
                          View vivas
                        </Link>
                      )}
                      <button
                        onClick={() => void handleReset(s)}
                        disabled={resettingId === s.id}
                        className="inline-flex items-center gap-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50 cursor-pointer"
                      >
                        <KeyRound className="w-3.5 h-3.5" />
                        Reset password
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
