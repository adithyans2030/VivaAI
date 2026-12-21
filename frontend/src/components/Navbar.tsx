import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { api, User } from "@/lib/api";
import BrandLogo from "@/components/BrandLogo";
import { useTheme } from "@/components/ThemeProvider";

export default function Navbar() {
  const { pathname, hash } = useLocation();
  const navigate = useNavigate();
  const { theme, toggleTheme } = useTheme();
  const [user, setUser] = useState<User | null>(() => api.getCachedUser());
  const [menuOpen, setMenuOpen] = useState(false);

  // Re-read the cached user on every page change (signing in or out navigates). Done while rendering,
  // not in the effect, so the page doesn't render once with the old user first.
  const [userPath, setUserPath] = useState(pathname);
  if (userPath !== pathname) {
    setUserPath(pathname);
    setUser(api.getCachedUser());
  }

  useEffect(() => {
    let cancelled = false;
    if (api.getCachedUser()) {
      api.getMe().then((me) => {
        if (cancelled) return;
        setUser(me);
        if (me.must_change_password && pathname !== "/change-password") navigate("/change-password");
      }).catch(() => {});
    }
    return () => { cancelled = true; };
  }, [pathname, navigate]);

  if (pathname === "/login") return null;

  const links = user
    ? [
        ...(user.role === "student" || user.role === "admin" ? [{ href: "/student", label: "Student viva" }] : []),
        ...(user.role === "teacher" || user.role === "admin" ? [{ href: "/teacher", label: "Teacher portal" }] : []),
      ]
    : [
        { href: "/#how-it-works", label: "How it works" },
        { href: "/#students", label: "For students" },
        { href: "/#teachers", label: "For teachers" },
      ];

  const logout = async () => {
    await api.logout();
    setUser(null);
    setMenuOpen(false);
    navigate("/login");
  };

  const navigation = (
    <>
      {links.map(({ href, label }) => (
        <Link
          key={href}
          to={href}
          onClick={() => setMenuOpen(false)}
          aria-current={user && pathname.startsWith(href) ? "page" : undefined}
          className={`site-nav-link ${user && pathname.startsWith(href) || !user && pathname === "/" && hash && href === `/${hash}` ? "site-nav-active" : ""}`}
        >
          {label}
        </Link>
      ))}
      {user ? (
        <>
          <Link className="site-nav-link" to="/change-password" onClick={() => setMenuOpen(false)}>Account</Link>
          <button className="site-nav-link" type="button" onClick={toggleTheme}>{theme === "light" ? "Dark mode" : "Light mode"}</button>
          <button className="site-sign-in" type="button" onClick={logout}>Sign out</button>
        </>
      ) : (
        <Link className="site-sign-in" to="/login" onClick={() => setMenuOpen(false)}>Sign in</Link>
      )}
    </>
  );

  return (
    <header className="site-header">
      <div className="site-header-inner">
        <BrandLogo href="/" />
        <nav className="site-nav-desktop" aria-label="Primary">{navigation}</nav>
        <button
          className="site-menu-toggle"
          type="button"
          aria-expanded={menuOpen}
          aria-controls="mobile-navigation"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          {menuOpen ? "Close" : "Menu"}
        </button>
      </div>
      <nav id="mobile-navigation" className="site-nav-mobile" aria-label="Mobile navigation" hidden={!menuOpen}>
        {navigation}
      </nav>
    </header>
  );
}
