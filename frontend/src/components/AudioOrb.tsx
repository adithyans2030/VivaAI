import React from "react";
import { Mic, Volume2, Loader2, Sparkles, CheckCircle2 } from "lucide-react";

export type ExaminerState =
  | "idle"
  | "examiner_speaking"
  | "listening"
  | "processing"
  | "completed";

interface AudioOrbProps {
  state: ExaminerState;
  audioLevel?: number; // 0 to 1
  onClick?: () => void;
}

const orbConfig = {
  idle: {
    label: "Ready to Begin",
    sublabel: "Initiate your voice examination",
    icon: Sparkles,
    gradient: "linear-gradient(145deg, var(--bg-card) 0%, var(--bg-card-hover) 50%, var(--bg-surface) 100%)",
    glow: "var(--glow-blue)",
    border: "var(--border-emphasis)",
    iconColor: "var(--text-muted)",
    dotColor: "var(--text-muted)",
  },
  examiner_speaking: {
    label: "Examiner Speaking",
    sublabel: "Listen carefully to the question",
    icon: Volume2,
    gradient: "linear-gradient(145deg, var(--bg-card) 0%, color-mix(in srgb, var(--accent-1) 35%, var(--bg-card)) 50%, var(--bg-card-hover) 100%)",
    glow: "var(--glow-blue)",
    border: "var(--accent-1)",
    iconColor: "var(--accent-1)",
    dotColor: "var(--accent-1)",
  },
  listening: {
    label: "Listening to You...",
    sublabel: "Speak naturally in your own words",
    icon: Mic,
    gradient: "linear-gradient(145deg, var(--bg-card) 0%, color-mix(in srgb, var(--accent-2) 35%, var(--bg-card)) 50%, var(--bg-card-hover) 100%)",
    glow: "var(--glow-green)",
    border: "var(--accent-2)",
    iconColor: "var(--accent-2)",
    dotColor: "var(--accent-2)",
  },
  processing: {
    label: "Evaluating Response...",
    sublabel: "Analyzing against grounded rubric",
    icon: Loader2,
    gradient: "linear-gradient(145deg, var(--bg-card) 0%, color-mix(in srgb, var(--accent-warm) 30%, var(--bg-card)) 50%, var(--bg-card-hover) 100%)",
    glow: "color-mix(in srgb, var(--accent-warm) 35%, transparent)",
    border: "var(--accent-warm)",
    iconColor: "var(--accent-warm)",
    dotColor: "var(--accent-warm)",
  },
  completed: {
    label: "Viva Completed",
    sublabel: "Review your score report below",
    icon: CheckCircle2,
    gradient: "linear-gradient(145deg, var(--bg-card) 0%, color-mix(in srgb, var(--accent-2) 35%, var(--bg-card)) 50%, var(--bg-card-hover) 100%)",
    glow: "var(--glow-green)",
    border: "var(--accent-2)",
    iconColor: "var(--accent-2)",
    dotColor: "var(--accent-2)",
  },
} as const;

export default function AudioOrb({ state, audioLevel = 0, onClick }: AudioOrbProps) {
  const cfg = orbConfig[state];
  const IconComponent = cfg.icon;

  // Dynamic ring scale based on audio level
  const dynamicScale = state === "listening" ? 1 + audioLevel * 0.3 : 1;

  return (
    <div
      onClick={onClick}
      className="flex flex-col items-center justify-center space-y-5 select-none relative group"
    >
      {/* Outer glow rings */}
      <div className="relative flex items-center justify-center">
        {/* Ambient glow ring — always present */}
        <div
          className="absolute rounded-full pointer-events-none transition-all duration-500"
          style={{
            width: 200,
            height: 200,
            background: `radial-gradient(ellipse, ${cfg.glow} 0%, transparent 70%)`,
          }}
        />

        {/* Pulse ring for active states */}
        {(state === "examiner_speaking" || state === "listening") && (
          <div
            className="absolute rounded-full border animate-pulse-ring pointer-events-none"
            style={{
              width: 172,
              height: 172,
              borderColor: cfg.border,
              opacity: 0.5,
              animationDuration: state === "listening" ? "2s" : "2.8s",
            }}
          />
        )}

        {/* Audio-reactive ring for listening */}
        {state === "listening" && (
          <div
            className="absolute rounded-full border pointer-events-none transition-transform duration-75"
            style={{
              width: 148,
              height: 148,
              borderColor: cfg.border,
              transform: `scale(${1 + audioLevel * 0.5})`,
              opacity: 0.3 + audioLevel * 0.5,
            }}
          />
        )}

        {/* Central Orb */}
        <div
          className="relative w-32 h-32 rounded-full flex items-center justify-center transition-transform duration-150 overflow-hidden"
          style={{
            background: cfg.gradient,
            border: `1.5px solid ${cfg.border}`,
            boxShadow: `0 0 40px ${cfg.glow}, 0 8px 32px rgba(0,0,0,0.5), inset 0 1px 0 rgba(255,255,255,0.08)`,
            transform: `scale(${dynamicScale})`,
          }}
        >
          {/* Gloss highlight */}
          <div
            className="absolute rounded-full pointer-events-none"
            style={{
              width: 64,
              height: 28,
              top: 10,
              left: 14,
              background: "rgba(255,255,255,0.12)",
              filter: "blur(6px)",
              transform: "rotate(-30deg)",
            }}
          />

          {/* Inner glow */}
          <div
            className="absolute inset-0 rounded-full pointer-events-none"
            style={{
              background: `radial-gradient(ellipse at 35% 35%, ${cfg.glow} 0%, transparent 60%)`,
            }}
          />

          {/* Icon */}
          <div className="relative z-10">
            <IconComponent
              className={state === "processing" ? "animate-spin" : ""}
              style={{
                width: 38,
                height: 38,
                color: cfg.iconColor,
                filter: `drop-shadow(0 0 8px ${cfg.glow})`,
              }}
            />
          </div>
        </div>
      </div>

      {/* Labels */}
      <div className="text-center space-y-1.5">
        <div className="flex items-center justify-center gap-2">
          {(state === "listening" || state === "examiner_speaking") && (
            <span
              className="w-2 h-2 rounded-full animate-beacon shrink-0"
              style={{ background: cfg.dotColor }}
            />
          )}
          <span
            className="text-sm font-semibold tracking-tight"
            style={{ color: "var(--text-primary)" }}
          >
            {cfg.label}
          </span>
        </div>
        <p className="text-xs max-w-[200px]" style={{ color: "var(--text-muted)" }}>
          {cfg.sublabel}
        </p>
      </div>
    </div>
  );
}
