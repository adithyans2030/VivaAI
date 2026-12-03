/**
 * Turns per-frame face measurements into proctoring events. Pure logic (no DOM), so it can be
 * reasoned about and tested on its own.
 *
 * Every condition must last a while before it counts (a blink, a sneeze or one bad frame is not an
 * event), and must stop for a moment before it ends (one good frame does not reset it).
 */

/** What the camera saw in one frame. Ratios come from face landmarks; see face.ts. */
export interface FaceFrame {
  faces: number;
  /** Nose position between the cheeks, 0..1 (about 0.5 when facing the camera). */
  yaw?: number;
  /** Nose position between the eye line and the mouth (grows when the head tilts down). */
  pitch?: number;
  /** Eye-gaze "looking down" score, 0..1. */
  gazeDown?: number;
}

export type CameraCondition = "no_face" | "multiple_faces" | "looking_away";

export interface ConditionStart {
  kind: CameraCondition;
  at: number;
  detail?: Record<string, string | number>;
}
export interface ConditionEnd extends ConditionStart {
  durationMs: number;
}

/** How long each condition must last before it counts (ms). Generous on purpose: people look away to think. */
export const MIN_DURATION_MS: Record<CameraCondition, number> = {
  no_face: 5000,
  multiple_faces: 1500,
  looking_away: 6000,
};
/** A condition ends only after it has been false this long. */
export const RELEASE_MS = 1200;
/** If frames stop arriving (tab hidden, camera stalled) for this long, open conditions are closed. */
export const FRAME_GAP_MS = 2500;

/** Movement from the student's own resting pose that counts as looking away. */
export const SIDEWAYS_DELTA = 0.18;
export const DOWN_PITCH_DELTA = 0.18;
export const DOWN_GAZE_DELTA = 0.35;
/** Frames with exactly one face used to learn the student's resting pose (camera angle differs per laptop). */
export const CALIBRATION_FRAMES = 12;

const median = (xs: number[]) => {
  const s = [...xs].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)];
};

class Condition {
  private since: number | null = null;
  private lastTrue: number | null = null;
  private active = false;
  private detail?: Record<string, string | number>;

  constructor(
    readonly kind: CameraCondition,
    private readonly minMs: number,
  ) {}

  update(isTrue: boolean, t: number, detail?: Record<string, string | number>): { started?: ConditionStart; ended?: ConditionEnd } {
    if (isTrue) {
      if (this.since === null) {
        this.since = t;
        this.detail = detail;
      }
      this.lastTrue = t;
      if (!this.active && t - this.since >= this.minMs) {
        this.active = true;
        return { started: { kind: this.kind, at: this.since, detail: this.detail } };
      }
      return {};
    }
    if (this.since !== null && this.lastTrue !== null && t - this.lastTrue >= RELEASE_MS) {
      return { ended: this.close() ?? undefined };
    }
    return {};
  }

  /** End the condition now (frames stopped, or proctoring is stopping). */
  close(): ConditionEnd | null {
    const ended =
      this.active && this.since !== null && this.lastTrue !== null
        ? { kind: this.kind, at: this.since, durationMs: this.lastTrue - this.since, detail: this.detail }
        : null;
    this.since = null;
    this.lastTrue = null;
    this.active = false;
    this.detail = undefined;
    return ended;
  }
}

export class FaceRules {
  private readonly conditions = {
    no_face: new Condition("no_face", MIN_DURATION_MS.no_face),
    multiple_faces: new Condition("multiple_faces", MIN_DURATION_MS.multiple_faces),
    looking_away: new Condition("looking_away", MIN_DURATION_MS.looking_away),
  };
  private samples: { yaw: number; pitch: number; gaze: number }[] = [];
  private baseline: { yaw: number; pitch: number; gaze: number } | null = null;
  private lastFrameAt: number | null = null;

  get calibrated() {
    return this.baseline !== null;
  }

  /** Feed one frame; returns conditions that just started (warn now) and ones that just ended (report). */
  observe(frame: FaceFrame, t: number): { started: ConditionStart[]; ended: ConditionEnd[] } {
    const started: ConditionStart[] = [];
    const ended: ConditionEnd[] = [];
    if (this.lastFrameAt !== null && t - this.lastFrameAt > FRAME_GAP_MS) ended.push(...this.closeAll());
    this.lastFrameAt = t;

    const one = frame.faces === 1 && frame.yaw !== undefined && frame.pitch !== undefined;
    if (one && !this.baseline) {
      this.samples.push({ yaw: frame.yaw!, pitch: frame.pitch!, gaze: frame.gazeDown ?? 0 });
      if (this.samples.length >= CALIBRATION_FRAMES) {
        this.baseline = {
          yaw: median(this.samples.map((s) => s.yaw)),
          pitch: median(this.samples.map((s) => s.pitch)),
          gaze: median(this.samples.map((s) => s.gaze)),
        };
      }
    }

    let away: "sideways" | "down" | null = null;
    if (one && this.baseline) {
      if (Math.abs(frame.yaw! - this.baseline.yaw) > SIDEWAYS_DELTA) away = "sideways";
      else if (
        frame.pitch! - this.baseline.pitch > DOWN_PITCH_DELTA ||
        (frame.gazeDown ?? 0) - this.baseline.gaze > DOWN_GAZE_DELTA
      )
        away = "down";
    }

    const checks: [Condition, boolean, Record<string, string | number> | undefined][] = [
      [this.conditions.no_face, frame.faces === 0, undefined],
      [this.conditions.multiple_faces, frame.faces >= 2, { faces: frame.faces }],
      [this.conditions.looking_away, away !== null, away ? { direction: away } : undefined],
    ];
    for (const [condition, isTrue, detail] of checks) {
      const r = condition.update(isTrue, t, detail);
      if (r.started) started.push(r.started);
      if (r.ended) ended.push(r.ended);
    }
    return { started, ended };
  }

  /** Close every open condition (e.g. when proctoring stops). */
  closeAll(): ConditionEnd[] {
    return Object.values(this.conditions)
      .map((c) => c.close())
      .filter((e): e is ConditionEnd => e !== null);
  }
}

/** Calm, specific wording for the student. Never accusatory: these are reminders, not verdicts. */
export const WARNING_TEXT: Record<string, string> = {
  no_face: "We can't see you. Please stay in front of your camera.",
  multiple_faces: "Someone else seems to be in view. Vivas must be taken alone.",
  looking_away: "Please keep your eyes on the screen while you answer.",
  tab_hidden: "You left the viva tab. This has been noted for your teacher.",
  window_blur: "You switched to another window. Please stay on the viva.",
  fullscreen_exit: "You left full screen. Please return to full screen.",
  copy_paste: "Copy and paste are not needed in a viva and have been noted.",
  camera_unavailable: "Your camera stopped. Please reconnect it so the viva can continue to be proctored.",
};
