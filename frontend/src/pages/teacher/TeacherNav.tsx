import { Link, useLocation } from "react-router";
import { BarChart3, BookOpen, GraduationCap, Home, Mic } from "lucide-react";

const items = [
  { href: "/teacher", label: "Overview", hint: "What needs attention", icon: Home },
  { href: "/teacher/sessions", label: "Vivas", hint: "Review answers & grades", icon: Mic },
  { href: "/teacher/students", label: "Students", hint: "Class lists & sign-in", icon: GraduationCap },
  { href: "/teacher/subjects", label: "Subjects", hint: "Courses & their material", icon: BookOpen },
  { href: "/teacher/analytics", label: "Analytics", hint: "Averages & flags", icon: BarChart3 },
];

/** Course material is managed per subject, so it belongs to "Subjects". */
const isActive = (pathname: string, href: string) => {
  if (href === "/teacher") return pathname === "/teacher";
  if (href === "/teacher/subjects") return pathname.startsWith(href) || pathname.startsWith("/teacher/materials");
  return pathname.startsWith(href);
};

export default function TeacherNav() {
  const { pathname } = useLocation();
  return (
    <nav aria-label="Teacher workspace">
      {/* Phones/tablets: every section visible at once (no sideways scrolling to find one) */}
      <ul className="grid grid-cols-5 lg:hidden gap-1.5">
        {items.map(({ href, label, icon: Icon }) => {
          const active = isActive(pathname, href);
          return (
            <li key={href} className="min-w-0">
              <Link
                to={href}
                aria-current={active ? "page" : undefined}
                className={`flex flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 px-1 sm:px-3 py-2 rounded-xl text-[11px] sm:text-xs font-semibold border transition-colors ${
                  active
                    ? "bg-[var(--accent-primary)] text-[var(--accent-contrast)] border-transparent"
                    : "bg-[var(--bg-card)] text-[var(--text-secondary)] border-[var(--border-default)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Icon className="w-4 h-4 sm:w-3.5 sm:h-3.5 shrink-0" />
                <span className="truncate max-w-full">{label}</span>
              </Link>
            </li>
          );
        })}
      </ul>

      {/* Desktop: sticky sidebar */}
      <div className="hidden lg:block sticky top-24">
        <div className="text-[10px] font-semibold uppercase tracking-[0.15em] text-[var(--text-muted)] px-3 mb-2">
          Teacher Workspace
        </div>
        <ul className="space-y-1">
          {items.map(({ href, label, hint, icon: Icon }) => {
            const active = isActive(pathname, href);
            return (
              <li key={href}>
                <Link
                  to={href}
                  aria-current={active ? "page" : undefined}
                  className={`flex items-start gap-3 px-3 py-2.5 rounded-xl transition-colors ${
                    active
                      ? "bg-[var(--bg-card)] border border-[var(--border-focus)] text-[var(--text-primary)]"
                      : "border border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-card)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <Icon className={`w-4 h-4 mt-0.5 shrink-0 ${active ? "text-[var(--accent-primary)]" : ""}`} />
                  <span>
                    <span className="block text-sm font-semibold">{label}</span>
                    <span className="block text-[11px] text-[var(--text-muted)]">{hint}</span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      </div>
    </nav>
  );
}
