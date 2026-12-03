import { Link } from "react-router";
import AudioOrb from "@/components/AudioOrb";
import Button from "@/components/ui/Button";
import {
  ArrowRight,
  BookOpen,
  Check,
  FileText,
  Mic,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react";

const steps = [
  { number: "01", icon: BookOpen, title: "Prepare your course", description: "Teachers add course notes and a class list. VivaIQ uses those materials to prepare relevant questions." },
  { number: "02", icon: Mic, title: "Answer out loud", description: "Students join a guided voice examination, hear each question, and answer naturally by microphone." },
  { number: "03", icon: FileText, title: "Review clear feedback", description: "Teachers review a rubric based score, transcript, and the reasoning behind any advisory signals." },
];

const principles = [
  { icon: BookOpen, title: "Grounded in your material", copy: "Questions are based on the course content your teacher provides." },
  { icon: ShieldCheck, title: "Teacher judgment comes first", copy: "Authenticity signals offer context. They never decide a grade or accuse a student." },
  { icon: Users, title: "Useful for both sides", copy: "Students get focused feedback. Teachers get a clear record of every answer." },
];

export default function HomePage() {
  return (
    <div className="relative overflow-hidden">
      <section className="relative mx-auto grid max-w-7xl grid-cols-1 items-center gap-10 px-5 pb-16 pt-12 sm:px-8 sm:pb-20 sm:pt-16 lg:grid-cols-2 lg:gap-16 lg:px-10 lg:pb-24 lg:pt-20">
        <div className="relative z-10">
          <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)]">
            <Sparkles className="h-3.5 w-3.5 text-[var(--accent-1)]" />
            Oral assessments, made more thoughtful
          </div>
          <h1 className="max-w-xl text-[2.7rem] font-semibold leading-[1.08] tracking-[-0.045em] text-[var(--text-primary)] sm:text-6xl lg:text-[4.25rem]">
            A better way to hear what students <span className="font-editorial font-normal italic text-[var(--accent-1)]">understand.</span>
          </h1>
          <p className="mt-5 max-w-lg text-base leading-7 text-[var(--text-secondary)] sm:text-lg">
            VivaIQ helps teachers run fair, voice based viva exams with questions grounded in their course material and feedback they can review.
          </p>
          <div className="mt-7 flex flex-col gap-3 sm:flex-row sm:items-center">
            <Link to="/login" className="w-full sm:w-auto">
              <Button size="lg" className="group w-full sm:w-auto">
                Get started <ArrowRight className="ml-1 h-4 w-4 transition-transform group-hover:translate-x-0.5" />
              </Button>
            </Link>
            <Link to="/teacher" className="w-full sm:w-auto">
              <Button variant="secondary" size="lg" className="w-full sm:w-auto">Explore teacher portal</Button>
            </Link>
          </div>
          <div className="mt-6 flex flex-wrap gap-x-5 gap-y-2 text-xs text-[var(--text-muted)]">
            {["Course grounded questions", "Explainable scoring", "Teacher reviewed"].map((label) => (
              <span key={label} className="inline-flex items-center gap-1.5"><Check className="h-3.5 w-3.5 text-[var(--accent-2)]" />{label}</span>
            ))}
          </div>
        </div>

        <div className="relative mx-auto w-full max-w-[520px] lg:ml-auto">
          <div className="absolute -inset-8 rounded-full bg-[var(--accent-1)] opacity-[0.08] blur-3xl" />
          <div className="relative overflow-hidden rounded-3xl border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-2xl shadow-black/20">
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-5 py-4 sm:px-6">
              <div>
                <p className="text-sm font-semibold text-[var(--text-primary)]">Operating Systems</p>
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">Practice viva · Question 2 of 5</p>
              </div>
              <span className="rounded-full bg-[var(--bg-card)] px-2.5 py-1 text-[11px] font-medium text-[var(--text-secondary)]">In progress</span>
            </div>
            <div className="px-5 pb-5 pt-2 sm:px-6 sm:pb-6">
              <div className="flex justify-center py-3 sm:py-5"><AudioOrb state="examiner_speaking" audioLevel={0.55} /></div>
              <div className="rounded-2xl border border-[var(--border-default)] bg-[var(--bg-card-subtle)] p-4 sm:p-5">
                <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[var(--accent-1)]">Your question</p>
                <p className="mt-2 text-sm leading-6 text-[var(--text-primary)] sm:text-base">How does mutual exclusion help prevent race conditions in a multithreaded program?</p>
              </div>
              <div className="mt-4 flex items-center justify-between gap-3 text-xs text-[var(--text-muted)]">
                <span className="inline-flex items-center gap-2"><span className="h-2 w-2 rounded-full bg-[var(--accent-2)]" />Listening when you’re ready</span>
                <span>About 8 min</span>
              </div>
              <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[var(--bg-card)]"><div className="h-full w-2/5 rounded-full bg-[var(--accent-1)]" /></div>
            </div>
          </div>
          <div className="relative mt-3 flex items-start gap-3 rounded-2xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-4 shadow-lg sm:absolute sm:-bottom-5 sm:-left-8 sm:mt-0 sm:max-w-[270px]">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--bg-card)] text-[var(--accent-2)]"><ShieldCheck className="h-4 w-4" /></span>
            <div><p className="text-xs font-semibold text-[var(--text-primary)]">People stay in control</p><p className="mt-1 text-xs leading-5 text-[var(--text-muted)]">Every score and signal is available for teacher review.</p></div>
          </div>
        </div>
      </section>

      <section id="how-it-works" className="scroll-mt-24 border-y border-[var(--border-subtle)] bg-[var(--bg-surface)] px-5 py-14 sm:px-8 sm:py-16 lg:px-10">
        <div className="mx-auto max-w-7xl">
          <div className="max-w-xl"><p className="text-xs font-semibold uppercase tracking-[0.14em] text-[var(--accent-1)]">How it works</p><h2 className="mt-3 text-2xl font-semibold tracking-tight text-[var(--text-primary)] sm:text-3xl">A clear process from course notes to useful feedback.</h2></div>
          <div className="mt-8 grid gap-4 md:grid-cols-3 md:gap-5">
            {steps.map(({ number, icon: Icon, title, description }) => <article key={number} className="rounded-2xl border border-[var(--border-default)] bg-[var(--bg-card)] p-5 sm:p-6">
              <div className="flex items-center justify-between"><span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--bg-surface)] text-[var(--accent-1)]"><Icon className="h-5 w-5" /></span><span className="font-mono text-xs text-[var(--text-muted)]">{number}</span></div>
              <h3 className="mt-5 text-base font-semibold text-[var(--text-primary)]">{title}</h3><p className="mt-2 text-sm leading-6 text-[var(--text-secondary)]">{description}</p>
            </article>)}
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-7xl px-5 py-14 sm:px-8 sm:py-20 lg:px-10">
        <div className="grid gap-10 lg:grid-cols-[0.85fr_1.15fr] lg:gap-20">
          <div><p className="text-xs font-semibold uppercase tracking-[0.14em] text-[var(--accent-1)]">Designed with care</p><h2 className="mt-3 text-2xl font-semibold tracking-tight text-[var(--text-primary)] sm:text-3xl">Technology that supports good teaching.</h2><p className="mt-4 max-w-md text-sm leading-6 text-[var(--text-secondary)]">VivaIQ makes oral assessment easier to run while keeping the experience understandable for students and accountable to teachers.</p></div>
          <div className="divide-y divide-[var(--border-default)] border-y border-[var(--border-default)]">
            {principles.map(({ icon: Icon, title, copy }) => <article key={title} className="flex gap-4 py-5 sm:py-6"><span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[var(--bg-card)] text-[var(--accent-1)]"><Icon className="h-5 w-5" /></span><div><h3 className="text-sm font-semibold text-[var(--text-primary)]">{title}</h3><p className="mt-1 text-sm leading-6 text-[var(--text-secondary)]">{copy}</p></div></article>)}
          </div>
        </div>
      </section>

      <section className="px-5 pb-14 sm:px-8 sm:pb-20 lg:px-10">
        <div className="mx-auto flex max-w-7xl flex-col gap-6 rounded-3xl border border-[var(--border-default)] bg-[var(--bg-surface)] p-6 sm:p-9 md:flex-row md:items-center md:justify-between">
          <div><h2 className="text-xl font-semibold tracking-tight text-[var(--text-primary)] sm:text-2xl">Ready to run a more thoughtful viva?</h2><p className="mt-2 text-sm text-[var(--text-secondary)]">Sign in to continue to your VivaIQ workspace.</p></div>
          <Link to="/login" className="shrink-0"><Button size="lg" className="group w-full md:w-auto">Go to sign in <ArrowRight className="ml-1 h-4 w-4 transition-transform group-hover:translate-x-0.5" /></Button></Link>
        </div>
      </section>

      <footer className="border-t border-[var(--border-subtle)] px-5 py-6 text-center sm:px-8">
        <p className="mx-auto flex max-w-3xl items-start justify-center gap-2 text-xs leading-5 text-[var(--text-muted)]"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[var(--accent-2)]" />Authenticity signals are advisory only. They never change a score, and a teacher reviews every result.</p>
        <p className="mt-3 text-[11px] text-[var(--text-muted)]">© VivaIQ · Voice based oral assessment</p>
      </footer>
    </div>
  );
}
