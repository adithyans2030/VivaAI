import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "@/lib/api";
import { homeFor } from "@/lib/teacher";
import BrandLogo from "@/components/BrandLogo";
import Input from "@/components/ui/Input";
import Button from "@/components/ui/Button";

const isDemoMode = import.meta.env.VITE_DEMO_MODE === "true";
const demoAccounts = [
  { label: "Teacher demo", email: "teacher@vivaiq.edu", password: "TeacherPass123!" },
  { label: "Student demo", email: "alex@student.edu", password: "StudentPass123!" },
];

export default function LoginPage() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleLogin = async (event?: FormEvent, override?: { email: string; password: string }) => {
    event?.preventDefault();
    const credentials = override ?? { email, password };
    if (!credentials.email.trim() || !credentials.password) {
      setError("Enter your register number or email and password.");
      return;
    }
    try {
      setLoading(true);
      setError(null);
      await api.login(credentials.email, credentials.password);
      const user = await api.getMe();
      navigate(user.must_change_password ? "/change-password" : homeFor(user.role));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Sign in failed. Check your details.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <header className="login-header">
        <div className="landing-container login-header-inner">
          <BrandLogo href="/" />
          <Link className="login-back" to="/">Back to home</Link>
        </div>
      </header>
      <div className="login-content">
        <section className="login-card" aria-labelledby="login-title">
          <p className="landing-kicker">VivaIQ workspace</p>
          <h1 id="login-title">Sign in to VivaIQ</h1>
          <p className="login-intro">Students can use their register number. Teachers can use their university email.</p>
          <form onSubmit={handleLogin} className="space-y-5">
            <Input
              label="Register number or email"
              type="text"
              name="username"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="Enter your register number or email"
              required
            />
            <Input
              label="Password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="Enter your password"
              required
            />
            {error && <p className="login-error" role="alert">{error}</p>}
            <Button type="submit" isLoading={loading} className="w-full">Continue</Button>
          </form>
          {isDemoMode && (
            <div className="login-demo">
              <p>Demo accounts</p>
              <div>
                {demoAccounts.map((account) => (
                  <button
                    key={account.label}
                    type="button"
                    disabled={loading}
                    onClick={() => {
                      setEmail(account.email);
                      setPassword(account.password);
                      handleLogin(undefined, account);
                    }}
                  >
                    {account.label}
                  </button>
                ))}
              </div>
            </div>
          )}
          <p className="login-help">First time signing in? Use the temporary password provided by your teacher.</p>
        </section>
      </div>
    </div>
  );
}
