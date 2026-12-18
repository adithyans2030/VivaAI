import { Link } from "react-router";

interface BrandLogoProps {
  className?: string;
  size?: "sm" | "md" | "lg";
  href?: string;
}

export default function BrandLogo({ className = "", size = "md", href = "/" }: BrandLogoProps) {
  const content = (
    <span className={`brand-wordmark brand-wordmark-${size} ${className}`}>
      <span className="brand-name">VivaIQ</span>
      <span className="brand-description">Oral Assessment</span>
    </span>
  );

  return href ? <Link to={href} aria-label="VivaIQ home" className="brand-link">{content}</Link> : content;
}
