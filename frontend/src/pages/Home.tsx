import { useEffect } from "react";
import { Link, useLocation } from "react-router";
import BrandLogo from "@/components/BrandLogo";

const steps = [
  { title: "Prepare the course", copy: "Teachers add subjects, course materials and their class list." },
  { title: "Conduct the viva", copy: "Students hear questions and respond naturally through their microphone." },
  { title: "Review the result", copy: "Teachers review transcripts, rubric scores and advisory signals together." },
];

export default function HomePage() {
  const { hash } = useLocation();

  useEffect(() => {
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView({ behavior: "smooth" });
  }, [hash]);

  return (
    <div className="landing">
      <section className="landing-hero" aria-labelledby="hero-title">
        <img className="landing-hero-image" src="/academic-campus.jpg" alt="" />
        <div className="landing-hero-shade" />
        <div className="landing-hero-inner">
          <div className="landing-hero-panel">
            <p className="landing-kicker">VivaIQ Oral Assessment</p>
            <h1 id="hero-title">A considered approach to oral examinations.</h1>
            <p className="landing-hero-copy">
              Conduct voice based vivas, grounded in course material, with clear feedback for students and teachers.
            </p>
            <div className="landing-actions">
              <Link className="landing-primary" to="/login">Sign in to VivaIQ</Link>
              <Link className="landing-secondary" to="/#how-it-works">How it works</Link>
            </div>
          </div>
        </div>
      </section>

      <section id="how-it-works" className="landing-section landing-process">
        <div className="landing-container">
          <div className="landing-section-heading">
            <p className="landing-kicker">Getting started</p>
            <h2>From course material to reviewed results</h2>
            <p>A simple process for running and reviewing oral assessments.</p>
          </div>
          <div className="landing-steps">
            {steps.map((step, index) => (
              <article className="landing-step" key={step.title}>
                <span className="landing-step-number">0{index + 1}</span>
                <h3>{step.title}</h3>
                <p>{step.copy}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="landing-section landing-container landing-audiences">
        <div className="landing-section-heading">
          <p className="landing-kicker">The platform</p>
          <h2>Built for students and teachers</h2>
        </div>
        <div className="landing-audience-grid">
          <article id="students" className="landing-audience">
            <h3>For students</h3>
            <p>Choose a subject, complete your voice viva and revisit your feedback and results.</p>
            <Link to="/student">Open student viva <span aria-hidden="true">→</span></Link>
          </article>
          <article id="teachers" className="landing-audience">
            <h3>For teachers</h3>
            <p>Manage subjects and course materials, review sessions and explore class results.</p>
            <Link to="/teacher">Open teacher portal <span aria-hidden="true">→</span></Link>
          </article>
        </div>
      </section>

      <footer className="landing-footer">
        <div className="landing-container landing-footer-inner">
          <div>
            <BrandLogo href="/" />
            <p>Voice based oral assessment for academic communities.</p>
          </div>
          <div className="landing-footer-links">
            <Link to="/#how-it-works">How it works</Link>
            <Link to="/login">Sign in</Link>
          </div>
        </div>
        <div className="landing-container landing-footer-note">
          Authenticity signals are advisory. Teachers review every result.
        </div>
      </footer>
    </div>
  );
}
