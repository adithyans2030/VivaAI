export type ExaminerState =
  | "idle"
  | "examiner_speaking"
  | "listening"
  | "processing"
  | "completed";

interface AudioOrbProps {
  state: ExaminerState;
  audioLevel?: number;
  onClick?: () => void;
}

const states: Record<ExaminerState, { label: string; detail: string }> = {
  idle: { label: "Ready to begin", detail: "Your viva will begin when you are ready." },
  examiner_speaking: { label: "Examiner speaking", detail: "Listen to the question." },
  listening: { label: "Listening", detail: "Speak naturally into your microphone." },
  processing: { label: "Evaluating response", detail: "Your answer is being reviewed." },
  completed: { label: "Viva completed", detail: "Your result is ready for review." },
};

const levels = [12, 18, 25, 15, 32, 42, 24, 36, 48, 30, 40, 22, 34, 26, 16, 22, 12];

export default function AudioOrb({ state, audioLevel = 0, onClick }: AudioOrbProps) {
  const current = states[state];
  const active = state === "listening" || state === "examiner_speaking";
  const content = (
    <>
      <div className="audio-meter" aria-hidden="true">
        {levels.map((height, index) => (
          <span
            key={index}
            style={{ height: state === "listening" ? Math.max(4, height * (0.25 + audioLevel * 0.75)) : active ? height : 4 }}
          />
        ))}
      </div>
      <div className="audio-status-copy">
        <p>{current.label}</p>
        <span>{current.detail}</span>
      </div>
    </>
  );

  return onClick
    ? <button type="button" className="audio-status" onClick={onClick}>{content}</button>
    : <div className="audio-status" role="status">{content}</div>;
}
