import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, User } from "@/lib/api";
import Button from "@/components/ui/Button";
import Input from "@/components/ui/Input";
import { card } from "@/components/teacher/shared";
import { errorText, homeFor } from "@/lib/teacher";
import { KeyRound, Lock } from "lucide-react";

/** Required after signing in with a temporary password; also reachable any time to change it. */
export default function ChangePasswordPage() {
  const navigate = useNavigate();
  const [user, setUser] = useState<User | null>(() => api.getCachedUser());
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api.getMe().then(setUser).catch(() => {});
  }, []);

  const tooShort = next.length > 0 && next.length < 8;
  const mismatch = confirm.length > 0 && confirm !== next;
  const canSave = current.length > 0 && next.length >= 8 && confirm === next;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setError(null);
    try {
      const updated = await api.changePassword(current, next);
      navigate(homeFor(updated.role), { replace: true });
    } catch (err) {
      setError(errorText(err, "Could not change your password."));
    } finally {
      setSaving(false);
    }
  };

  const firstLogin = user?.must_change_password;

  return (
    <div className="max-w-md mx-auto px-4 py-10 sm:py-16">
      <form onSubmit={handleSubmit} className={`${card} p-6 sm:p-8 space-y-5`}>
        <div className="space-y-2">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] flex items-center justify-center text-[var(--accent-primary)]">
            <KeyRound className="w-5 h-5" />
          </div>
          <h1 className="font-editorial text-2xl text-[var(--text-primary)]">
            {firstLogin ? "Choose your own password" : "Change password"}
          </h1>
          <p className="text-sm text-[var(--text-secondary)]">
            {firstLogin
              ? "You signed in with a temporary password from your teacher. Pick a new one to continue."
              : "Enter your current password, then the new one twice."}
            {user?.register_number && (
              <span className="block mt-1 text-[var(--text-muted)]">Register number: {user.register_number}</span>
            )}
          </p>
        </div>

        <Input
          label={firstLogin ? "Temporary password" : "Current password"}
          type="password"
          autoComplete="current-password"
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
          icon={<Lock className="w-4 h-4" />}
          required
        />
        <Input
          label="New password"
          type="password"
          autoComplete="new-password"
          value={next}
          onChange={(e) => setNext(e.target.value)}
          helperText="At least 8 characters."
          error={tooShort ? "Use at least 8 characters." : undefined}
          icon={<Lock className="w-4 h-4" />}
          required
        />
        <Input
          label="Confirm new password"
          type="password"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          error={mismatch ? "The passwords don't match." : undefined}
          icon={<Lock className="w-4 h-4" />}
          required
        />

        {error && (
          <div role="alert" className="p-3 rounded-xl text-sm bg-[var(--error-bg)] border border-[var(--error-border)] text-[var(--error-text)]">
            {error}
          </div>
        )}

        <Button type="submit" className="w-full" isLoading={saving} disabled={!canSave}>
          Save password
        </Button>
      </form>
    </div>
  );
}
