import { Link, useLocation } from "react-router";

const items = [
  { href: "/teacher", label: "Overview" },
  { href: "/teacher/sessions", label: "Vivas" },
  { href: "/teacher/students", label: "Students" },
  { href: "/teacher/subjects", label: "Subjects" },
  { href: "/teacher/analytics", label: "Analytics" },
];

function isActive(pathname: string, href: string) {
  if (href === "/teacher") return pathname === href;
  if (href === "/teacher/subjects") return pathname.startsWith(href) || pathname.startsWith("/teacher/materials");
  return pathname.startsWith(href);
}

export default function TeacherNav() {
  const { pathname } = useLocation();
  return (
    <nav className="teacher-navigation" aria-label="Teacher workspace">
      <p>Teacher workspace</p>
      <ul>
        {items.map(({ href, label }) => {
          const active = isActive(pathname, href);
          return (
            <li key={href}>
              <Link to={href} aria-current={active ? "page" : undefined} className={active ? "active" : ""}>
                {label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
