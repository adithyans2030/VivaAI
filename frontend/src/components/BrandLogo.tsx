import { Link } from "react-router";

interface BrandLogoProps {
  className?: string;
  size?: "sm" | "md" | "lg";
  href?: string;
}

export default function BrandLogo({ className = "", size = "md", href = "/" }: BrandLogoProps) {
  const content = (
    <span className={`brand-wordmark brand-wordmark-${size} ${className}`}>
      <img className="christ-logo" src="/christ-online-logo.png" alt="CHRIST (Deemed to be University) Online" />
      <span className="brand-description">VivaIQ</span>
    </span>
  );

  return href ? <Link to={href} aria-label="CHRIST Online VivaIQ home" className="brand-link">{content}</Link> : content;
}
