import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, LtiLaunchInfo, Subject, User } from "@/lib/api";
import Button from "@/components/ui/Button";
import { ErrorBanner, card, fieldClass } from "@/components/teacher/shared";
import { errorText } from "@/lib/teacher";
import { CheckCircle2, GraduationCap, Plus } from "lucide-react";

/** Send Moodle the signed "Select content" reply (a normal form post, as LTI Deep Linking requires). */
function postToMoodle(returnUrl: string, jwt: string) {
  const form = document.createElement("form");
  form.method = "POST";
  form.action = returnUrl;
  const field = document.createElement("input");
  field.type = "hidden";
  field.name = "JWT";
  field.value = jwt;
  form.appendChild(field);
  document.body.appendChild(form);
  form.submit();
}

/**
 * Landing page for teachers coming from Moodle:
 * - "resource": a VivaIQ activity whose subject is not chosen yet (or is being changed);
 * - "deep_link": Moodle's "Select content" while adding the activity.
 */
export default function LtiSetup() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const launchId = params.get("launch") ?? "";

  const [launch, setLaunch] = useState<LtiLaunchInfo | null>(null);
  const [me, setMe] = useState<User | null>(null);
  const [subjects, setSubjects] = useState<Subject[] | null>(null);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [newCode, setNewCode] = useState("");

  useEffect(() => {
    if (!launchId) return;
    let cancelled = false;
    Promise.all([api.getLtiLaunch(launchId), api.getMe(), api.listSubjects()])
      .then(([info, user, list]) => {
        if (cancelled) return;
        setLaunch(info);
        setMe(user);
        setSubjects(list);
        setSelected(info.subject?.id ?? "");
      })
      .catch((err) => !cancelled && setError(errorText(err, "Could not load this Moodle activity.")));
    return () => {
      cancelled = true;
    };
  }, [launchId]);

  // Only the teacher's own subjects can be attached (admins may pick any).
  const mine = useMemo(
    () => (subjects ?? []).filter((s) => me?.role === "admin" || s.teacher_id === me?.id),
    [subjects, me]
  );
  // A teacher without subjects goes straight to creating one.
  const creating = showCreate || (subjects !== null && mine.length === 0);

  const isDeepLink = launch?.kind === "deep_link";

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newName.trim().length < 2 || newCode.trim().length < 2) return;
    setError(null);
    setIsSaving(true);
    try {
      const created = await api.createSubject({ name: newName.trim(), code: newCode.trim(), description: "" });
      setSubjects((list) => [...(list ?? []), created]);
      setSelected(created.id);
      setShowCreate(false);
      setNewName("");
      setNewCode("");
    } catch (err) {
      setError(errorText(err, "Could not create the subject."));
    } finally {
      setIsSaving(false);
    }
  };

  const handleConfirm = async () => {
    if (!launch || !selected) return;
    setError(null);
    setIsSaving(true);
    try {
      if (isDeepLink) {
        const reply = await api.createLtiDeepLink(launch.id, selected);
        postToMoodle(reply.return_url, reply.jwt);
        return; // the browser is leaving for Moodle
      }
      const updated = await api.setLtiActivitySubject(launch.id, selected);
      navigate(`/teacher/sessions?subject=${updated.subject?.id ?? selected}`);
    } catch (err) {
      setError(errorText(err, "Could not save this activity."));
      setIsSaving(false);
    }
  };

  return (
    <div className="max-w-2xl mx-auto px-4 py-10 space-y-6 text-[var(--text-primary)]">
      <header className="space-y-2">
        <div className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--accent-primary)]">
          <GraduationCap className="w-4 h-4" />
          Moodle activity
        </div>
        <h1 className="font-editorial text-3xl font-normal">
          {isDeepLink ? "Add a VivaIQ viva to your course" : "Set up this viva"}
        </h1>
        {launch && (
          <p className="text-sm text-[var(--text-secondary)]">
            {[launch.context_title, launch.activity_title].filter(Boolean).join(" · ") || "Moodle course"}
          </p>
        )}
      </header>

      {!launchId && <ErrorBanner message="This page must be opened from a Moodle activity." />}
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {launch && !launch.can_manage && (
        <ErrorBanner message="Only the course's teachers can set up this activity. Open it from Moodle with your teacher account." />
      )}

      {launch?.can_manage && subjects && (
        <section className={`${card} p-5 sm:p-6 space-y-5`}>
          <div className="space-y-1">
            <h2 className="text-base font-semibold">Which subject should students be examined on?</h2>
            <p className="text-sm text-[var(--text-secondary)]">
              Questions come from the course material uploaded to that subject.
              {isDeepLink
                ? " Moodle will create the activity and a gradebook column out of 10."
                : " Each completed viva's score is sent to this activity's Moodle gradebook column."}
            </p>
          </div>

          {mine.length > 0 && (
            <fieldset className="space-y-2">
              <legend className="sr-only">Subject</legend>
              {mine.map((s) => (
                <label
                  key={s.id}
                  className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-colors ${
                    selected === s.id
                      ? "border-[var(--accent-primary)] bg-[var(--bg-card-subtle)]"
                      : "border-[var(--border-default)] hover:bg-[var(--bg-card-subtle)]"
                  }`}
                >
                  <input
                    type="radio"
                    name="subject"
                    value={s.id}
                    checked={selected === s.id}
                    onChange={() => setSelected(s.id)}
                    className="accent-[var(--accent-primary)]"
                  />
                  <span className="flex-1 min-w-0">
                    <span className="block text-sm font-medium truncate">{s.name}</span>
                    <span className="block text-xs text-[var(--text-muted)]">
                      {s.code} · {s.document_count ?? 0} document{s.document_count === 1 ? "" : "s"}
                    </span>
                  </span>
                  {launch.subject?.id === s.id && (
                    <span className="inline-flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Current
                    </span>
                  )}
                </label>
              ))}
            </fieldset>
          )}

          {creating ? (
            <form onSubmit={handleCreate} className="space-y-3 p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)]">
              <div className="text-sm font-medium">New subject</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <label className="sm:col-span-2">
                  <span className="sr-only">Subject name</span>
                  <input
                    className={fieldClass}
                    placeholder="Subject name, e.g. Computer Networks"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                  />
                </label>
                <label>
                  <span className="sr-only">Subject code</span>
                  <input className={fieldClass} placeholder="Code, e.g. CS302" value={newCode} onChange={(e) => setNewCode(e.target.value)} />
                </label>
              </div>
              <div className="flex gap-2">
                <Button size="sm" type="submit" isLoading={isSaving} disabled={newName.trim().length < 2 || newCode.trim().length < 2}>
                  Create subject
                </Button>
                {mine.length > 0 && (
                  <Button size="sm" variant="ghost" type="button" onClick={() => setShowCreate(false)}>
                    Cancel
                  </Button>
                )}
              </div>
              <p className="text-xs text-[var(--text-muted)]">
                Upload the course material afterwards under{" "}
                <Link to="/teacher/materials" className="underline">
                  Materials
                </Link>
                ; vivas need it to ask grounded questions.
              </p>
            </form>
          ) : (
            <Button size="sm" variant="ghost" className="gap-1.5" onClick={() => setShowCreate(true)}>
              <Plus className="w-3.5 h-3.5" />
              New subject
            </Button>
          )}

          <div className="flex justify-end pt-2 border-t border-[var(--border-default)]">
            <Button onClick={handleConfirm} isLoading={isSaving} disabled={!selected}>
              {isDeepLink ? "Add to Moodle" : launch.subject ? "Save" : "Use this subject"}
            </Button>
          </div>
        </section>
      )}

      {launchId && !launch && !error && <div className={`${card} h-48 animate-pulse`} role="status" aria-label="Loading" />}
    </div>
  );
}
