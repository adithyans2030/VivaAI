import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, ScanFace, ShieldCheck, Check, AlertCircle, Volume2 } from "lucide-react";
import Button from "@/components/ui/Button";
import CameraCheck, { type CameraCheckResult } from "@/components/student/CameraCheck";
import type { WebkitWindow } from "@/lib/audio-recorder";
import type { ProctoringMode } from "@/lib/api";

interface MicCheckModalProps {
  isOpen: boolean;
  /** `identityChecks`: whether the student agreed to the voice and photo checks. */
  onConsentAndProceed: (identityChecks: boolean) => void;
  onCancel: () => void;
  subjectName: string;
  /** The subject's proctoring mode; "off" skips the camera check and the proctoring rules. */
  proctoringMode?: ProctoringMode;
  /** The subject uses voice and photo checks, so the student is asked whether they agree to them. */
  identityChecks?: boolean;
}

export default function MicCheckModal({
  isOpen,
  onConsentAndProceed,
  onCancel,
  subjectName,
  proctoringMode = "advisory",
  identityChecks = false,
}: MicCheckModalProps) {
  const proctored = proctoringMode !== "off";
  const asksIdentityChecks = proctored && identityChecks;
  const [identityAgreed, setIdentityAgreed] = useState(false);
  const [micGranted, setMicGranted] = useState(false);
  const [micVolume, setMicVolume] = useState(0); // 0 to 100
  const [consentChecked, setConsentChecked] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [cameraResult, setCameraResult] = useState<CameraCheckResult>("pending");

  const audioContextRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const animFrameRef = useRef<number | null>(null);

  const stopMic = useCallback(() => {
    if (animFrameRef.current) cancelAnimationFrame(animFrameRef.current);
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close().catch(() => {});
      audioContextRef.current = null;
    }
    setMicVolume(0);
  }, []);

  const startMicCheck = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      setErrorMsg(null);
      setMicGranted(true);

      const audioCtx = new (window.AudioContext || (window as WebkitWindow).webkitAudioContext)();
      audioContextRef.current = audioCtx;
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 256;
      analyserRef.current = analyser;

      const source = audioCtx.createMediaStreamSource(stream);
      source.connect(analyser);

      const buffer = new Uint8Array(analyser.frequencyBinCount);

      const updateLevel = () => {
        analyser.getByteFrequencyData(buffer);
        let sum = 0;
        for (let i = 0; i < buffer.length; i++) {
          sum += buffer[i];
        }
        const avg = sum / buffer.length;
        const normalized = Math.min(100, Math.round((avg / 128) * 100));
        setMicVolume(normalized);
        animFrameRef.current = requestAnimationFrame(updateLevel);
      };

      updateLevel();
    } catch {
      setErrorMsg("Microphone access was denied. Please allow microphone permissions in your browser.");
      setMicGranted(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    // Start after the effect commits so permission/state updates never run inside it.
    const timer = setTimeout(() => void startMicCheck(), 0);
    return () => {
      clearTimeout(timer);
      stopMic();
    };
  }, [isOpen, startMicCheck, stopMic]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-200">
      <div className="w-full max-w-lg max-h-[92vh] overflow-y-auto bg-[var(--bg-card)] rounded-3xl p-6 sm:p-8 border border-[var(--border-default)] shadow-2xl space-y-6 text-[var(--text-primary)] transition-colors">
        {/* Header */}
        <div className="flex items-center gap-3.5">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] flex items-center justify-center text-[var(--accent-primary)]">
            <Mic className="w-5 h-5" />
          </div>
          <div>
            <h2 className="font-editorial text-2xl font-normal text-[var(--text-primary)] tracking-tight">
              {proctored ? <>Camera, microphone &amp; rules</> : <>Microphone &amp; consent</>}
            </h2>
            <p className="text-xs text-[var(--text-secondary)]">
              Oral viva voce for: <span className="font-semibold text-[var(--text-primary)]">{subjectName}</span>
            </p>
          </div>
        </div>

        {/* Mic Level Meter */}
        <div className="bg-[var(--bg-card-subtle)] rounded-2xl p-4 border border-[var(--border-default)] space-y-3">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[var(--text-primary)] font-medium flex items-center gap-1.5">
              <Volume2 className="w-4 h-4 text-[var(--accent-primary)]" />
              Microphone Sensitivity Check
            </span>
            <span className={micGranted ? "text-emerald-500 font-semibold" : "text-amber-500 font-semibold"}>
              {micGranted ? "Microphone Detected" : "Awaiting Permission"}
            </span>
          </div>

          {/* Level Bar */}
          <div className="w-full h-3 rounded-full bg-[var(--bg-card)] border border-[var(--border-default)] overflow-hidden relative">
            <div
              className="h-full bg-[var(--accent-primary)] transition-all duration-75 rounded-full"
              style={{ width: `${Math.max(4, micVolume)}%` }}
            />
          </div>
          <p className="text-[11px] text-[var(--text-muted)]">
            Say a few words out loud to test your microphone input level.
          </p>

          {errorMsg && (
            <div className="flex items-start gap-2 text-xs text-[var(--error-text)] bg-[var(--error-bg)] p-2.5 rounded-xl border border-[var(--error-border)]">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}
        </div>

        {proctored && <CameraCheck onResult={setCameraResult} />}

        {/* Privacy & Recording Consent */}
        <div className="bg-[var(--bg-card-subtle)] rounded-2xl p-4 border border-[var(--border-default)] space-y-3">
          <div className="flex items-center gap-2 text-[var(--text-primary)] font-medium text-xs">
            <ShieldCheck className="w-4 h-4 text-[var(--accent-primary)]" />
            {proctored ? "This viva is proctored" : "This viva is not proctored"}
          </div>
          {proctored && (
          <ul className="text-xs text-[var(--text-secondary)] leading-relaxed space-y-1 list-disc pl-4">
            <li>Be alone, face the screen, and keep phones and notes away.</li>
            <li>The viva runs in full screen. Stay on this tab until it ends.</li>
            <li>
              Your camera stays on. Face checks run on your own device; no video is uploaded. {asksIdentityChecks
                ? "Photos are saved at moments that get flagged and, if you agree below, at a few random moments."
                : "A photo is saved only at a moment that gets flagged."}
            </li>
            <li>
              You&rsquo;ll see a reminder if something looks off. Your teacher reviews the notes; nothing ends your viva
              automatically.
            </li>
            <li>
              Your teacher can see whether proctoring kept running. Closing the camera, reloading or leaving the page shows
              up as time that wasn&rsquo;t proctored.
            </li>
            {proctoringMode === "required" && (
              <li>
                <span className="font-semibold text-[var(--text-primary)]">Proctoring is required for this subject:</span>{" "}
                each new question waits until your camera and face check are working.
              </li>
            )}
          </ul>
          )}
          <p className="text-xs text-[var(--text-secondary)] leading-relaxed">
            {proctored
              ? "Your answers are recorded and transcribed for grading. Recordings, photos and proctoring notes are seen only by your course teachers and deleted on the university\u2019s retention schedule."
              : "Your answers are recorded and transcribed for grading. Recordings are seen only by your course teachers and deleted on the university\u2019s retention schedule."}
          </p>
          <label className="flex items-center gap-3 cursor-pointer pt-1 group">
            <input
              type="checkbox"
              checked={consentChecked}
              onChange={(e) => setConsentChecked(e.target.checked)}
              className="w-4 h-4 rounded border-[var(--border-default)] text-[var(--accent-primary)] focus:ring-[var(--border-focus)] bg-[var(--bg-card)] cursor-pointer"
            />
            <span className="text-xs font-medium text-[var(--text-secondary)] group-hover:text-[var(--text-primary)] transition-colors">
              {proctored
                ? "I agree to audio recording and camera proctoring during this viva."
                : "I agree to audio recording during this viva."}
            </span>
          </label>
        </div>

        {/* Asked for separately: comparing voices and faces uses biometric data, so it must be a free choice */}
        {asksIdentityChecks && (
          <div className="bg-[var(--bg-card-subtle)] rounded-2xl p-4 border border-[var(--border-default)] space-y-3">
            <div className="flex items-center gap-2 text-[var(--text-primary)] font-medium text-xs">
              <ScanFace className="w-4 h-4 text-[var(--accent-primary)]" />
              Voice and photo checks (your choice)
            </div>
            <ul className="text-xs text-[var(--text-secondary)] leading-relaxed space-y-1 list-disc pl-4">
              <li>
                During the viva, your camera takes a few photos at random moments. Afterwards, a computer compares them with each
                other, and your recorded answers with each other, to check that the same person took the whole viva.
              </li>
              <li>
                No voiceprint or faceprint is stored. Photos that were fine are deleted straight after the check, except one. Your
                teacher sees the results and decides what they mean.
              </li>
              <li>You can take the viva without agreeing. Your teacher will see that these checks did not run.</li>
            </ul>
            <label className="flex items-center gap-3 cursor-pointer pt-1 group">
              <input
                type="checkbox"
                checked={identityAgreed}
                onChange={(e) => setIdentityAgreed(e.target.checked)}
                className="w-4 h-4 rounded border-[var(--border-default)] text-[var(--accent-primary)] focus:ring-[var(--border-focus)] bg-[var(--bg-card)] cursor-pointer"
              />
              <span className="text-xs font-medium text-[var(--text-secondary)] group-hover:text-[var(--text-primary)] transition-colors">
                I agree to the voice and photo checks. (Optional)
              </span>
            </label>
          </div>
        )}

        {/* Actions */}
        <div className="flex items-center justify-end gap-3 pt-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onCancel}
          >
            Cancel
          </Button>

          <Button
            type="button"
            variant="primary"
            size="md"
            disabled={!micGranted || !consentChecked || (proctored && cameraResult !== "ready")}
            onClick={() => onConsentAndProceed(asksIdentityChecks && identityAgreed)}
          >
            <Check className="w-4 h-4" />
            <span>Enter Examination Room</span>
          </Button>
        </div>
      </div>
    </div>
  );
}
