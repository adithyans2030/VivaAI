import { Link } from "react-router";
import { useLocation, useNavigate } from "react-router";
import { useEffect, useState } from "react";
import { api, User } from "@/lib/api";
import BrandLogo from "@/components/BrandLogo";
import ThemeToggle from "@/components/ThemeToggle";
import { Mic, LayoutDashboard, LogOut, LogIn, BookOpen } from "lucide-react";

export default function Navbar() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [user, setUser] = useState<User | null>(null);
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // Show the cached profile immediately, then confirm against the API (the session itself is an
    // httpOnly cookie the page cannot see). Visitors who never signed in are left alone, so public
    // pages never bounce to /login on a 401.
    Promise.resolve()
      .then(() => {
        const cached = api.getCachedUser();
        if (!cancelled) setUser(cached);
        return cached ? api.getMe() : null;
      })
      .then((me) => {
        if (cancelled || !me) return;
        setUser(me);
        // A temporary password (class-list import or reset) must be replaced before anything else.
        if (me.must_change_password && pathname !== "/change-password") navigate("/change-password");
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [pathname, navigate]);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 10);
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const handleLogout = async () => {
    await api.logout();
    setUser(null);
    navigate("/login");
  };

  if (pathname === "/login") return null;

  // Each role only sees the workspace it can use; admins see both.
  const workspaceLinks = [
    { href: "/student", label: "Student Viva", icon: Mic, match: "/student", roles: ["student", "admin"] },
    { href: "/teacher", label: "Teacher Portal", icon: LayoutDashboard, match: "/teacher", roles: ["teacher", "admin"] },
  ].filter((link) => user && link.roles.includes(user.role));
  const navLinks = user
    ? workspaceLinks
    : [
        { href: "/#how-it-works", label: "How it works", icon: BookOpen, match: "/#how-it-works", roles: [] },
        { href: "/teacher", label: "For teachers", icon: LayoutDashboard, match: "/teacher", roles: [] },
      ];

  const nav = (className: string) =>
    navLinks.length > 0 && (
      <nav
        aria-label="Primary"
        className={`${className} items-center gap-1 bg-[var(--bg-card)]/70 border border-[var(--border-subtle)] backdrop-blur-md rounded-2xl p-1`}
      >
        {navLinks.map(({ href, label, icon: Icon, match }) => {
          const active = pathname.startsWith(match);
          return (
            <Link
              key={href}
              to={href}
              aria-current={active ? "page" : undefined}
              className={`flex flex-1 justify-center items-center gap-2 px-3 py-2 rounded-xl text-xs font-semibold transition-all duration-200 ${
                active
                  ? "bg-[var(--bg-card-hover)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-card-hover)]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </Link>
          );
        })}
      </nav>
    );

  return (
    <header
      className={`sticky top-0 z-50 transition-all duration-300 ${
        scrolled
          ? "bg-[var(--bg-base)]/90 backdrop-blur-xl border-b border-[var(--border-default)] shadow-[0_4px_24px_-4px_rgba(0,0,0,0.5)]"
          : "bg-transparent border-b border-transparent"
      }`}
    >
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-10 py-3 flex items-center justify-between gap-3">
        {/* Brand */}
        <BrandLogo href="/" />

        {/* Center nav */}
        {nav("hidden md:flex")}

        {/* Right side */}
        <div className="flex items-center gap-2">
          <ThemeToggle />

          {user ? (
            <div className="flex items-center gap-2">
              <Link
                to="/change-password"
                title="Change password"
                className="hidden sm:flex items-center gap-2 px-3 py-1.5 rounded-xl bg-[var(--bg-card)] border border-[var(--border-subtle)] hover:border-[var(--border-emphasis)] transition-colors"
              >
                <div className="w-5 h-5 rounded-full bg-gradient-to-br from-[var(--accent-1)] to-[var(--accent-2)] flex items-center justify-center text-[10px] font-bold text-[var(--bg-base)]">
                  {user.full_name?.[0]?.toUpperCase() ?? "U"}
                </div>
                <span className="text-xs font-medium text-[var(--text-secondary)] max-w-[160px] truncate">
                  {user.full_name}
                  {user.register_number && <span className="text-[var(--text-muted)]"> · {user.register_number}</span>}
                </span>
              </Link>
              <button
                onClick={handleLogout}
                aria-label="Log out"
                className="p-2 rounded-xl text-[var(--text-muted)] hover:text-[var(--error-text)] hover:bg-[var(--error-bg)] transition-all duration-200 cursor-pointer"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          ) : (
            <Link
              to="/login"
              className="flex items-center gap-1.5 text-xs font-semibold text-white px-3.5 py-2.5 rounded-xl transition-all duration-200"
              style={{
                background: "var(--logo-bg)",
                color: "var(--logo-fg)",
                boxShadow: "0 2px 12px var(--glow-blue)",
              }}
            >
              <LogIn className="w-3.5 h-3.5" />
              Sign In
            </Link>
          )}
        </div>
      </div>
      {nav("flex md:hidden mx-4 sm:mx-6 mb-3")}
    </header>
  );
}
