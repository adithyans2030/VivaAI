# Voice and photo checks

Most proctoring relies on what the student's browser reports. These checks use evidence the server handles
itself, to answer one question: **was it the same, single person for the whole viva?**

They are optional, advisory, and off by default. They never end a viva or change a score.

## What they can and cannot show

| They can show | They cannot show |
|---|---|
| Someone else gave one or more answers | **Who** the person is. There is no enrolled voice or face to compare with, so one impostor for the whole viva looks consistent. The teacher gets one photo to compare with the student |
| Someone else spoke during an answer, and when | Whispered, very short or silent help (a phone, a note, an earpiece) |
| A different face, several faces or no face at a random moment | A live video of the student fed to the browser in place of the camera |
| The camera sending the same still picture again | |

## Turning them on

1. Install `requirements-ml.txt` on the server, then download the models once (about 67 MB, checked against
   pinned checksums): `python -m app.scripts.download_identity_models`
2. Confirm that your institution allows biometric processing for this purpose
   (see [privacy-and-retention.md](privacy-and-retention.md)).
3. Tick **Voice and photo checks** on the subject. It needs proctoring to be advisory or required.
4. Each student is asked separately in the consent dialog, and may decline without losing the viva.

## How they work

**During the viva** the server asks for a camera photo at random moments: the first 10–30 s into the
connection, then every 1–2½ minutes, 12 at most. It asks only while a question is open and proctoring is
reporting a working camera. The page must answer within 20 s (plus 10 s of grace). One missed photo is a low
event; when at least half are missed (and at least two), each becomes medium.

**After the viva** one background job at a time compares the evidence, on the CPU. Allow roughly a second per
photo and a few seconds per answer. A restart resumes unfinished jobs.

- **Voice.** Each answer with at least 3 s of speech becomes a vector (CAM++ speaker network). The largest
  group of answers that sound alike is taken to be the student, so it works even when the first answer is the
  odd one out. An answer with similarity below 0.28 to that group is reported (`voice_change`). In the other
  answers, 3 s windows are compared with the group; two in a row below 0.20 are reported with their times
  (`second_voice`).
- **Photos.** Faces are counted (YuNet) and, where there is exactly one large enough, compared (SFace). Below
  0.20 similarity to the main group is reported as a different face. Two byte-identical photos are reported
  as a still picture, because a live camera never repeats itself exactly.

Afterwards the vectors are gone, and so are photos with nothing wrong, except one.

## Measured accuracy

The thresholds were chosen to miss some changes rather than accuse someone wrongly. They were measured on
simulated vivas built from public data, **not on real students**.

**Voice:** 75 simulated vivas of 7 answers (4–18 s each) from 26 LibriSpeech speakers, with added noise,
different loudness and a narrower frequency range.

| Simulated viva | Result |
|---|---|
| Same person throughout | 0 of 75 reported |
| One answer by someone else | 92% caught |
| Last three answers by someone else | 93% of those answers caught |
| Helper speaks for 5 s inside an answer, at half the loudness | 63% caught |
| Helper speaks for 8 s | 77% caught |

**Photos:** 100 simulated vivas of 9 photos from the LFW face set.

| Simulated viva | Result |
|---|---|
| Same person throughout | 0 of 100 reported |
| One photo of someone else | 95–96% caught |

### Read these numbers with care

- No false alarms in 75 or 100 vivas still allows a true rate of up to about 3–4%. With a large class, expect
  some.
- The thresholds were chosen using the same simulated vivas, so the figures are somewhat optimistic.
- The speech is US English read aloud in one sitting. **Indian accents, other languages, phone headsets,
  strong background noise and nervous or whispered speech have not been tested.** Try the checks on
  consenting volunteers before relying on them.
- Face comparison is known to work less well for some groups of people than others, and LFW does not
  represent your students.
- A cold, a changed microphone, a family member in the background or a poster behind the student can all cause
  an event. Listen to the answer or look at the photo, and talk to the student, before concluding anything.

## Models

| Model | Job | Licence |
|---|---|---|
| CAM++ zh-en, 3D-Speaker | Voice vectors | Apache 2.0 |
| YuNet, OpenCV Zoo | Finding faces | MIT |
| SFace, OpenCV Zoo | Face vectors | Apache 2.0 |

Code: `backend/app/services/identity_checks.py` (the flow), `voice_check.py` and `face_check.py` (the rules
and thresholds), `voice_print.py` (voice vectors), `identity_models.py` (model files).
