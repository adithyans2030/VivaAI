import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { api, Subject, VivaSession, Turn } from "@/lib/api";
import { QuestionPayload, VivaWebSocketClient } from "@/lib/ws";
import { AudioStreamRecorder } from "@/lib/audio-recorder";
import AudioOrb, { ExaminerState } from "@/components/AudioOrb";
import MicCheckModal from "@/components/MicCheckModal";
import StudentHome from "@/components/student/StudentHome";
import { FullscreenBanner, ProctorPreview, ProctorToast } from "@/components/student/ProctorOverlay";
import { ProctorSession, enterFullscreen, type ProctorStatus, type ProctorWarning } from "@/lib/proctor/session";
import Button from "@/components/ui/Button";
import Badge from "@/components/ui/Badge";
import { ArrowLeft, ArrowRight, FileText, Mic, RotateCcw } from "lucide-react";

// Minimal Web Speech API typings (not yet in lib.dom). Used only for live captions;
// the authoritative transcript comes from server-side Whisper.
interface CaptionRecognitionEvent {
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
}
interface CaptionRecognition {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: CaptionRecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}
type SpeechWindow = Window & {
  SpeechRecognition?: new () => CaptionRecognition;
  webkitSpeechRecognition?: new () => CaptionRecognition;
};

const errorMessage = (err: unknown, fallback: string) => (err instanceof Error && err.message) || fallback;

// Server errors after which the same question is still open and the student should simply answer again.
const RETRY_ANSWER_CODES = new Set(["EMPTY_AUDIO", "STT_FAILED"]);
// Caption errors that just mean "nothing heard yet"; anything else means captions cannot work here.
const BENIGN_CAPTION_ERRORS = new Set(["no-speech", "aborted"]);
const SLOW_EVALUATION_SECONDS = 20;
// Required proctoring: how often to retry a held question once the camera and face check work.
// (The server ignores heartbeats less than 4 s apart.)
const HOLD_RETRY_MS = 5000;

/** What the student needs to do while the next question waits for proctoring. */
function holdMessage(status: ProctorStatus | null): string {
  if (!status || status.camera === "starting") return "Starting your camera…";
  if (status.camera === "off") {
    return "Your camera is off. Allow camera access (the camera icon in the address bar), and the viva continues by itself.";
  }
  if (!status.detector) return "The face check is still loading. This can take a moment on a slow connection.";
  if (document.visibilityState !== "visible") return "Come back to this tab to continue.";
  return "Proctoring is working. Your next question is on its way…";
}

/** Elapsed-time readout so a slow transcription never looks like a frozen page. */
function EvaluationTimer({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return (
    <span>
      Transcribing and grading your answer… {seconds}s
      {seconds >= SLOW_EVALUATION_SECONDS && (
        <span className="block mt-1 text-amber-600 dark:text-amber-400">
          This is taking longer than usual. The server may be busy; please keep this page open.
        </span>
      )}
    </span>
  );
}

export default function StudentVivaPage() {
  const navigate = useNavigate();
  // Opened from a Moodle activity: that activity's subject only, and its score goes back to Moodle.
  const [searchParams] = useSearchParams();
  const ltiLaunchId = searchParams.get("lti_launch");
  const ltiSubjectId = ltiLaunchId ? searchParams.get("subject") : null;
  const ltiPromptedRef = useRef(false);
  // Catalog & Session state
  const [subjects, setSubjects] = useState<Subject[] | null>(null); // null = still loading
  const [selectedSubject, setSelectedSubject] = useState<Subject | null>(null);
  const [session, setSession] = useState<VivaSession | null>(null);
  const [isMicModalOpen, setIsMicModalOpen] = useState(false);
  const [isInitializing, setIsInitializing] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);

  // Active examination state
  const [examinerState, setExaminerState] = useState<ExaminerState>("idle");
  const [currentTurnIndex, setCurrentTurnIndex] = useState(0);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [currentTranscript, setCurrentTranscript] = useState("");
  const [audioLevel, setAudioLevel] = useState(0);
  const [repeatedCount, setRepeatedCount] = useState(0);
  const [currentQuestion, setCurrentQuestion] = useState<QuestionPayload | null>(null);
  const [evaluatingSince, setEvaluatingSince] = useState<number | null>(null);
  const [captionsNote, setCaptionsNote] = useState<string | null>(null);

  // Proctoring (camera + browser checks); warnings are reminders for the student, events go to the teacher.
  const [proctorStatus, setProctorStatus] = useState<ProctorStatus | null>(null);
  const [proctorWarning, setProctorWarning] = useState<ProctorWarning | null>(null);
  const [cameraStream, setCameraStream] = useState<MediaStream | null>(null);
  const proctorRef = useRef<ProctorSession | null>(null);
  // Required proctoring held back the next question until the camera and face check work.
  const [proctorHold, setProctorHold] = useState(false);
  const dismissWarning = useCallback(() => setProctorWarning(null), []);

  // WebSocket callbacks live for the whole session, so they read these refs rather than
  // render-time state (which would be frozen at the moment the socket was created).
  const wsClientRef = useRef<VivaWebSocketClient | null>(null);
  const recorderRef = useRef<AudioStreamRecorder | null>(null);
  const recognitionRef = useRef<CaptionRecognition | null>(null);
  const playbackRef = useRef<HTMLAudioElement | null>(null);
  // Held so Chrome cannot garbage-collect the utterance mid-sentence (which silently drops `onend`).
  const utteranceRef = useRef<SpeechSynthesisUtterance | null>(null);
  const speechWatchdogRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // True once the mic has opened for the question currently being asked; a late `onend` must not reopen it.
  const listenedForQuestionRef = useRef(false);
  const questionRef = useRef<QuestionPayload | null>(null);
  const transcriptRef = useRef("");
  // Identifies the recording whose chunks may still be sent. Bumping it discards an in-flight
  // recording (repeat, new question) so its tail cannot leak into the next answer.
  const recordingIdRef = useRef(0);

  const updateTranscript = (text: string) => {
    transcriptRef.current = text;
    setCurrentTranscript(text);
  };

  const loadSubjects = useCallback(async () => {
    setFetchError(null);
    try {
      const list = await api.listSubjects();
      const fromMoodle = ltiSubjectId ? list.filter((s) => s.id === ltiSubjectId) : [];
      setSubjects(ltiSubjectId && fromMoodle.length ? fromMoodle : list);
      // Coming from Moodle the student wants exactly this viva: open its consent dialog once.
      if (fromMoodle.length && !ltiPromptedRef.current) {
        ltiPromptedRef.current = true;
        setSelectedSubject(fromMoodle[0]);
        setIsMicModalOpen(true);
      }
    } catch (err) {
      setFetchError(errorMessage(err, "Unable to connect to VivaIQ server. Please ensure the backend is running."));
    }
  }, [ltiSubjectId]);

  /** Stop the camera and checks, send the last events, and leave full screen. */
  const stopProctoring = useCallback(() => {
    const proctor = proctorRef.current;
    proctorRef.current = null;
    void proctor?.stop();
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
  }, []);

  useEffect(() => {
    // Fetch on mount; state updates happen after the request resolves.
    const timer = setTimeout(() => void loadSubjects(), 0);
    return () => {
      clearTimeout(timer);
      stopProctoring();
      wsClientRef.current?.disconnect();
      void recorderRef.current?.stop();
      recognitionRef.current?.stop();
      playbackRef.current?.pause();
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      if (speechWatchdogRef.current) clearTimeout(speechWatchdogRef.current);
    };
  }, [loadSubjects, stopProctoring]);

  // Held question: once proctoring is healthy, report it straight away and ask for the question again.
  useEffect(() => {
    if (!proctorHold) return;
    const id = setInterval(() => {
      const proctor = proctorRef.current;
      if (!proctor?.healthy) return;
      proctor.heartbeatNow();
      wsClientRef.current?.sendReady(); // same socket, so the server reads the heartbeat first
    }, HOLD_RETRY_MS);
    return () => clearInterval(id);
  }, [proctorHold]);

  // The viva is over (finished, or ended by the student): proctoring ends with it.
  useEffect(() => {
    if (examinerState === "completed") stopProctoring();
  }, [examinerState, stopProctoring]);

  /** Silence the examiner: no more speech, and no pending timer may reopen the mic for this question. */
  const silenceExaminer = () => {
    if (speechWatchdogRef.current) clearTimeout(speechWatchdogRef.current);
    speechWatchdogRef.current = null;
    if (utteranceRef.current) {
      utteranceRef.current.onend = null;
      utteranceRef.current.onerror = null;
    }
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    if (playbackRef.current) {
      playbackRef.current.onended = null;
      playbackRef.current.pause();
    }
    listenedForQuestionRef.current = true;
  };

  const stopListening = async () => {
    recognitionRef.current?.stop();
    recognitionRef.current = null;
    const recorder = recorderRef.current;
    recorderRef.current = null;
    setAudioLevel(0);
    return recorder ? recorder.stop() : undefined;
  };

  /** Stop the mic and throw the recording away instead of submitting it. */
  const abandonListening = () => {
    recordingIdRef.current++;
    void stopListening();
  };

  // Send speech_end only after the recorder has flushed its final chunk.
  const submitAnswer = async (durationMs?: number) => {
    const question = questionRef.current;
    setExaminerState("processing");
    setEvaluatingSince(Date.now());
    const measured = await stopListening();
    if (question) {
      wsClientRef.current?.sendSpeechEnd(question.turn_id, durationMs ?? measured);
    }
  };

  const startListening = () => {
    if (speechWatchdogRef.current) clearTimeout(speechWatchdogRef.current);
    speechWatchdogRef.current = null;
    if (listenedForQuestionRef.current) return; // already listened (or answered) for this question
    listenedForQuestionRef.current = true;
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    playbackRef.current?.pause();
    updateTranscript("");
    setExaminerState("listening");
    setEvaluatingSince(null);

    const recordingId = ++recordingIdRef.current;
    const recorder = new AudioStreamRecorder({
      onAudioChunk: (chunkB64, chunkIndex) => {
        if (recordingId !== recordingIdRef.current) return; // recording was abandoned
        const question = questionRef.current;
        if (question) wsClientRef.current?.sendAudioChunk(question.turn_id, chunkIndex, chunkB64);
      },
      onVolumeChange: setAudioLevel,
      onSpeechEnd: (durationMs) => void submitAnswer(durationMs),
    });
    recorderRef.current = recorder;
    recorder.start().catch((err) => {
      recorderRef.current = null;
      setLiveError(errorMessage(err, "Microphone unavailable. Please allow microphone access and retry."));
    });

    const w = window as SpeechWindow;
    const Recognition = w.SpeechRecognition || w.webkitSpeechRecognition;
    const captionsUnavailable =
      "Live captions aren't available in this browser (use Chrome or Edge to see them). " +
      "Your answer is still being recorded and will be transcribed when you submit.";
    if (!Recognition) {
      setCaptionsNote(captionsUnavailable);
      return;
    }
    try {
      const recognition = new Recognition();
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.lang = "en-IN";
      recognition.onresult = (event) => {
        let interim = "";
        let final = "";
        for (let i = 0; i < event.results.length; ++i) {
          const result = event.results[i];
          if (result.isFinal) final += result[0].transcript;
          else interim += result[0].transcript;
        }
        updateTranscript(final || interim);
      };
      // Brave and some Chromium builds expose the API but every request fails ("network",
      // "service-not-allowed"). Say so instead of leaving the box on "Awaiting speech input".
      recognition.onerror = (event) => {
        if (BENIGN_CAPTION_ERRORS.has(event.error)) return;
        recognition.onend = null;
        if (recognitionRef.current === recognition) recognitionRef.current = null;
        setCaptionsNote(captionsUnavailable);
      };
      // Chrome ends "continuous" recognition after a pause; restart it while this answer is live.
      recognition.onend = () => {
        if (recognitionRef.current !== recognition) return;
        try {
          recognition.start();
        } catch {
          recognitionRef.current = null;
        }
      };
      recognition.start();
      recognitionRef.current = recognition;
    } catch (err) {
      console.warn("Live captions unavailable", err);
    }
  };

  // Play the server's neural TTS when provided; fall back to browser speech synthesis.
  const speakQuestion = (question: QuestionPayload) => {
    // A question can arrive while the mic is open (repeat, or a reconnect replaying it).
    if (recorderRef.current) abandonListening();
    setEvaluatingSince(null);
    setExaminerState("examiner_speaking");
    listenedForQuestionRef.current = false;
    if (speechWatchdogRef.current) clearTimeout(speechWatchdogRef.current);
    if (utteranceRef.current) {
      utteranceRef.current.onend = null;
      utteranceRef.current.onerror = null;
    }
    playbackRef.current?.pause();
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();

    const browserSpeak = () => {
      if (!("speechSynthesis" in window)) {
        startListening();
        return;
      }
      const utterance = new SpeechSynthesisUtterance(question.question_text);
      utterance.rate = 0.95; // Calm, deliberate examiner pace
      utterance.onend = startListening;
      utterance.onerror = startListening;
      utteranceRef.current = utterance;
      window.speechSynthesis.speak(utterance);
      // Chrome sometimes never fires onend/onerror (long sentences, network voices, blocked autoplay).
      // Open the microphone anyway once the question should have finished (~2.5 words/s + margin).
      const words = question.question_text.split(/\s+/).length;
      speechWatchdogRef.current = setTimeout(startListening, (words / 2.5) * 1000 + 3000);
    };

    if (!question.audio_b64) {
      browserSpeak();
      return;
    }
    const audio = new Audio(`data:${question.audio_mime ?? "audio/mpeg"};base64,${question.audio_b64}`);
    playbackRef.current = audio;
    audio.onended = startListening;
    audio.onerror = browserSpeak;
    audio.play().catch(browserSpeak);
  };

  // Start Real Exam Flow
  const handleProceedAfterConsent = async (identityChecks: boolean) => {
    const proctored = (selectedSubject?.proctoring_mode ?? "advisory") !== "off";
    // Browsers only allow full screen from a click, so request it before anything is awaited.
    if (proctored) enterFullscreen();
    setIsMicModalOpen(false);
    if (!selectedSubject) return;

    setLiveError(null);
    setIsInitializing(true);

    try {
      // 1. Create real session on backend
      const sess = await api.createSession(
        selectedSubject.id,
        selectedSubject.id === ltiSubjectId ? ltiLaunchId : null
      );
      // 2. Record the student's consent to recording, and separately to the voice and photo checks
      await api.recordConsent(sess.id, true, identityChecks);
      setSession(sess);

      if (proctored) {
        const proctor = new ProctorSession({
          sessionId: sess.id,
          onWarning: setProctorWarning,
          onStatus: setProctorStatus,
          sendHeartbeat: (heartbeat) => wsClientRef.current?.sendProctorHeartbeat(heartbeat),
        });
        proctorRef.current = proctor;
        void proctor.stream.then(setCameraStream);
        void proctor.start();
      }

      // 3. Obtain short-lived, single-use WebSocket ticket (WS-2.3)
      const ticket = await api.getWsTicket(sess.id);

      // 4. Connect WebSocket with ticket
      const ws = new VivaWebSocketClient(sess.id, ticket, {
        onOpen: () => {
          setIsInitializing(false);
          ws.sendReady();
        },
        onQuestion: (q) => {
          setProctorHold(false);
          questionRef.current = q;
          setCurrentQuestion(q);
          setCurrentTurnIndex(q.turn_number - 1);
          if (!q.is_repeat) setRepeatedCount(0);
          speakQuestion(q);
        },
        onTranscript: (text) => {
          if (text) updateTranscript(text);
        },
        onFeedback: (fb) => {
          const question = questionRef.current;
          const completedTurn: Turn = {
            id: fb.turn_id,
            turn_number: question?.turn_number ?? 0,
            question_text: question?.question_text ?? "",
            question_type: question?.question_type ?? "",
            topic: question?.topic ?? "",
            transcript: transcriptRef.current.trim(),
            score_0_10: fb.score_0_10 ?? undefined,
            rubric_breakdown: fb.rubric,
            feedback: fb.feedback,
            authenticity_likelihood: "unknown", // teacher-only; never sent to students
          };
          setTurns((prev) => [...prev, completedTurn]);
          setEvaluatingSince(null);
          ws.sendReady();
        },
        onSessionComplete: () => {
          silenceExaminer();
          setExaminerState("completed");
          ws.disconnect();
        },
        onStateChange: (st) => {
          // Speaking/listening are driven by local playback and the mic; the server
          // is authoritative for processing and completion.
          if (st === "processing" || st === "completed") setExaminerState(st);
          if (st === "processing") setEvaluatingSince((since) => since ?? Date.now());
        },
        onPhotoRequest: ({ id }) => void proctorRef.current?.answerPhotoRequest(id),
        onError: (err) => {
          if (err.code === "PROCTORING_REQUIRED") {
            // Not a failure: the question waits until proctoring works (see the notice under the orb).
            setProctorHold(true);
            return;
          }
          setLiveError(err.message || "An error occurred during examination.");
          // The server kept the question open (nothing heard / transcription failed): reopen the
          // mic so the student can answer again instead of being stuck on "Evaluating".
          if (RETRY_ANSWER_CODES.has(err.code) && questionRef.current) {
            listenedForQuestionRef.current = false;
            startListening();
          }
        },
      }, { getTicket: () => api.getWsTicket(sess.id) });

      ws.connect();
      wsClientRef.current = ws;
    } catch (err) {
      setIsInitializing(false);
      stopProctoring();
      setLiveError(errorMessage(err, "Failed to start viva session. Please check connection and retry."));
    }
  };

  const handleSubmitAnswer = () => void submitAnswer();

  const handleStart = (subject: Subject) => {
    setSelectedSubject(subject);
    setIsMicModalOpen(true);
  };

  /** Leave the finished viva room and go back to the dashboard (which reloads the results). */
  const backToDashboard = () => {
    silenceExaminer();
    wsClientRef.current?.disconnect();
    wsClientRef.current = null;
    void stopListening();
    stopProctoring();
    setCameraStream(null);
    setProctorStatus(null);
    setProctorWarning(null);
    setProctorHold(false);
    questionRef.current = null;
    updateTranscript("");
    setSession(null);
    setTurns([]);
    setCurrentQuestion(null);
    setCurrentTurnIndex(0);
    setExaminerState("idle");
    setLiveError(null);
  };

  // Repeat question (at most 1 repeat per turn); the server replays it as an is_repeat question.
  const handleRepeatQuestion = async () => {
    const question = questionRef.current;
    if (repeatedCount >= 1 || !question) return;
    setRepeatedCount((c) => c + 1);
    abandonListening(); // what was said so far is discarded; the student answers after the repeat
    wsClientRef.current?.sendRepeatQuestion(question.turn_id);
  };

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-8 text-[var(--text-primary)]">
      {/* ------------------------------------------------------------- */}
      {/* Subject Selection View                                        */}
      {/* ------------------------------------------------------------- */}
      {!session ? (
        <StudentHome
          subjects={subjects}
          subjectsError={fetchError}
          onRetry={loadSubjects}
          onStart={handleStart}
          isStarting={isInitializing}
        />
      ) : (
        /* ------------------------------------------------------------- */
        /* Active Viva Examination Room                                  */
        /* ------------------------------------------------------------- */
        <div className="space-y-6">
          {/* Top Status Bar */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-4 rounded-2xl bg-[var(--bg-card)] border border-[var(--border-default)]">
            <div className="flex items-center gap-3">
              <div>
                <h3 className="text-sm font-semibold">{selectedSubject?.name}</h3>
                <div className="text-[11px] text-[var(--text-muted)]">
                  Live Examination • Turn {currentTurnIndex + 1}
                </div>
              </div>
            </div>

            {examinerState === "completed" ? (
              <Button size="sm" variant="ghost" onClick={backToDashboard}>
                <ArrowLeft className="w-3.5 h-3.5" />
                Back to dashboard
              </Button>
            ) : (
              <Badge variant="advisory">
                <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                Viva in progress
              </Badge>
            )}
          </div>

          {/* Live Error Notification */}
          {liveError && (
            <div className="p-4 rounded-xl bg-[var(--error-bg)] border border-[var(--error-border)] flex items-center justify-between text-xs text-[var(--error-text)]">
              <span>{liveError}</span>
              <Button size="sm" variant="ghost" onClick={() => setLiveError(null)}>
                Dismiss
              </Button>
            </div>
          )}

          {examinerState !== "completed" && proctorStatus && document.fullscreenEnabled && !proctorStatus.fullscreen && (
            <FullscreenBanner />
          )}

          {/* Main Visual Arena & Spoken Output */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-center">
            <div className="lg:col-span-6 flex flex-col items-center justify-center p-6 rounded-lg bg-[var(--bg-surface)] border border-[var(--border-default)] min-h-[260px] space-y-5">
              <AudioOrb state={examinerState} audioLevel={audioLevel} />

              {examinerState === "processing" && evaluatingSince && (
                <EvaluationTimer since={evaluatingSince} />
              )}

              {proctorHold && examinerState !== "completed" && (
                <div
                  role="status"
                  className="max-w-sm text-center space-y-1 p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-700 dark:text-amber-400"
                >
                  <p className="font-semibold">This subject requires proctoring</p>
                  <p>{holdMessage(proctorStatus)}</p>
                </div>
              )}

              {examinerState === "examiner_speaking" && currentQuestion && (
                <Button size="sm" variant="outline" onClick={startListening}>
                  <Mic className="w-3.5 h-3.5 mr-1.5" />
                  I&rsquo;m ready to answer
                </Button>
              )}
            </div>

            {/* Question Card & Live Speech Output */}
            <div className="lg:col-span-6 space-y-4">
              <div className="p-6 rounded-2xl bg-[var(--bg-card)] border border-[var(--border-default)] shadow-xs space-y-4">
                <div className="flex items-center justify-between">
                  <Badge variant="eyebrow">
                    Question #{currentTurnIndex + 1} • {currentQuestion?.topic || "Topic"}
                  </Badge>
                  <button
                    onClick={handleRepeatQuestion}
                    disabled={repeatedCount >= 1 || examinerState !== "listening"}
                    className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    Repeat Question ({1 - repeatedCount} left)
                  </button>
                </div>

                <div className="font-editorial text-xl sm:text-2xl font-normal leading-relaxed text-[var(--text-primary)]">
                  &ldquo;{currentQuestion?.question_text || "Preparing your next grounded question..."}&rdquo;
                </div>

                {examinerState === "completed" ? (
                  <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-3">
                    <p className="text-sm text-[var(--text-secondary)]">
                      Your viva is complete. Your teacher will review the recording, transcript and scores.
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {session && (
                        <Button size="sm" onClick={() => navigate(`/student/results/${session.id}`)}>
                          <FileText className="w-3.5 h-3.5" />
                          See your results
                        </Button>
                      )}
                      <Button size="sm" variant="outline" onClick={backToDashboard}>
                        Back to dashboard
                      </Button>
                    </div>
                  </div>
                ) : (
                  <>
                    {/* Candidate Live Transcription Output */}
                    <div className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-2">
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] flex items-center justify-between">
                        <span>Your Spoken Answer:</span>
                        {examinerState === "listening" && (
                          <span className="flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
                            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                            Listening
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-[var(--text-secondary)] italic min-h-[44px]">
                        {currentTranscript
                          ? `“${currentTranscript}”`
                          : examinerState === "listening"
                            ? "(Speak now — your words will appear here…)"
                            : "(Awaiting speech input...)"}
                      </p>
                      {captionsNote && examinerState === "listening" && !currentTranscript && (
                        <p className="text-[11px] text-[var(--text-muted)] not-italic">{captionsNote}</p>
                      )}
                    </div>

                    {/* Control Actions */}
                    <div className="flex items-center justify-between pt-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={async () => {
                          silenceExaminer();
                          await stopListening();
                          wsClientRef.current?.sendEndSession();
                          setExaminerState("completed");
                        }}
                      >
                        End Session
                      </Button>

                      {examinerState === "listening" && (
                        <Button size="sm" onClick={handleSubmitAnswer}>
                          Submit Answer
                          <ArrowRight className="w-3.5 h-3.5 ml-1.5" />
                        </Button>
                      )}
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>

          {/* Turn Progression History */}
          {turns.length > 0 && (
            <div className="p-6 rounded-2xl bg-[var(--bg-card)] border border-[var(--border-default)] shadow-xs space-y-4">
              <h3 className="font-editorial text-lg font-normal">Completed Turn Feedback</h3>
              <div className="space-y-3">
                {turns.map((t, i) => (
                  <div
                    key={i}
                    className="p-4 rounded-xl bg-[var(--bg-card-subtle)] border border-[var(--border-default)] space-y-2"
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-[var(--text-primary)]">
                        Turn #{t.turn_number}: {t.topic}
                      </span>
                      <span className="font-semibold text-emerald-600 dark:text-emerald-400">
                        {t.question_type === "warmup" ? "Warm-up · not scored" : `${t.score_0_10 ?? "—"}/10`}
                      </span>
                    </div>
                    <p className="text-xs text-[var(--text-secondary)] italic">&ldquo;{t.transcript}&rdquo;</p>
                    <p className="text-xs text-[var(--text-muted)]">{t.feedback}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {session && examinerState !== "completed" && <ProctorPreview stream={cameraStream} status={proctorStatus} />}
      <ProctorToast warning={examinerState === "completed" ? null : proctorWarning} onDismiss={dismissWarning} />

      {/* Microphone Check Modal: mounted only while open, so consent is given afresh for every viva */}
      {isMicModalOpen && (
        <MicCheckModal
          isOpen
          onCancel={() => setIsMicModalOpen(false)}
          onConsentAndProceed={(identityChecks) => void handleProceedAfterConsent(identityChecks)}
          subjectName={selectedSubject?.name || "Viva Voce"}
          proctoringMode={selectedSubject?.proctoring_mode}
          identityChecks={selectedSubject?.identity_checks}
        />
      )}
    </div>
  );
}
