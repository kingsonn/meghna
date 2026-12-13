/**
 * The short sounds the assistant makes, synthesised in the browser so they cost nothing and never
 * wait on the network. They are deliberately short (under half a second): the beep is what tells a
 * shopkeeper who cannot look at the screen that Meghna is awake, or that she has taken the line.
 */

type AudioCtor = typeof AudioContext;

let context: AudioContext | null = null;

function audio(): AudioContext | null {
  if (typeof window === 'undefined') return null;
  const Ctor: AudioCtor | undefined =
    window.AudioContext ?? (window as unknown as { webkitAudioContext?: AudioCtor }).webkitAudioContext;
  if (!Ctor) return null;
  if (!context || context.state === 'closed') context = new Ctor();
  // Browsers start the context suspended until the first gesture; a wake word is not a gesture, so
  // resume it on every call — an already running context resumes instantly.
  if (context.state === 'suspended') void context.resume();
  return context;
}

/** One gliding tone with an exponential decay, the building block of both chimes. */
function glide(
  target: AudioContext,
  at: number,
  from: number,
  to: number,
  seconds: number,
  level: number,
  shape: OscillatorType = 'sine',
) {
  const oscillator = target.createOscillator();
  const gain = target.createGain();
  oscillator.type = shape;
  oscillator.frequency.setValueAtTime(from, at);
  oscillator.frequency.exponentialRampToValueAtTime(to, at + seconds);
  gain.gain.setValueAtTime(0.0001, at);
  gain.gain.exponentialRampToValueAtTime(level, at + 0.02);
  gain.gain.exponentialRampToValueAtTime(0.0001, at + seconds);
  oscillator.connect(gain).connect(target.destination);
  oscillator.start(at);
  oscillator.stop(at + seconds + 0.03);
}

/** A short burst of filtered noise: the "shimmer" that makes the chime sound electronic. */
function shimmer(target: AudioContext, at: number, seconds: number, level: number) {
  const frames = Math.floor(target.sampleRate * seconds);
  const buffer = target.createBuffer(1, frames, target.sampleRate);
  const data = buffer.getChannelData(0);
  for (let i = 0; i < frames; i += 1) {
    const fade = 1 - i / frames;
    data[i] = (Math.random() * 2 - 1) * fade * fade;
  }
  const source = target.createBufferSource();
  source.buffer = buffer;
  const filter = target.createBiquadFilter();
  filter.type = 'bandpass';
  filter.frequency.value = 3200;
  filter.Q.value = 1.4;
  const gain = target.createGain();
  gain.gain.value = level;
  source.connect(filter).connect(gain).connect(target.destination);
  source.start(at);
}

/** Rising two-step chirp with a shimmer: "I am awake". */
export function playWake(): void {
  const target = audio();
  if (!target) return;
  const at = target.currentTime + 0.01;
  glide(target, at, 640, 1180, 0.13, 0.16, 'triangle');
  glide(target, at + 0.11, 1320, 1760, 0.18, 0.11, 'sine');
  shimmer(target, at, 0.16, 0.05);
}

/** Falling pair: "I am going quiet". */
export function playSleep(): void {
  const target = audio();
  if (!target) return;
  const at = target.currentTime + 0.01;
  glide(target, at, 880, 520, 0.18, 0.12, 'triangle');
  glide(target, at + 0.16, 520, 330, 0.24, 0.09, 'sine');
}

/** One soft blip: the follow-up window closed on its own. */
export function playNudge(): void {
  const target = audio();
  if (!target) return;
  glide(target, target.currentTime + 0.01, 1180, 880, 0.1, 0.07, 'sine');
}

/**
 * A soft, low two-note "tup-ting": "I have taken what you said". Played the moment a line reaches
 * the assistant and she starts thinking — quiet enough under the room, and gone before she talks,
 * so it never colours the answer.
 */
export function playHeard(): void {
  const target = audio();
  if (!target) return;
  console.debug('[beep] playHeard', target.state);
  const at = target.currentTime + 0.005;
  glide(target, at, 520, 600, 0.095, 0.26, 'triangle');
  glide(target, at + 0.055, 780, 745, 0.14, 0.17, 'sine');
}

/**
 * Two soft blips: "your turn". The door plays it the moment the microphone opens, so an owner who
 * cannot see the screen knows exactly when to speak instead of guessing into silence.
 */
export function playListen(): void {
  const target = audio();
  if (!target) return;
  const at = target.currentTime + 0.01;
  glide(target, at, 880, 880, 0.07, 0.11, 'sine');
  glide(target, at + 0.13, 1320, 1320, 0.1, 0.11, 'sine');
}

/** A single quiet tick under a key: the pad is pressed by touch, so it answers with a sound. */
export function playTap(): void {
  const target = audio();
  if (!target) return;
  glide(target, target.currentTime + 0.005, 1560, 1180, 0.055, 0.05, 'sine');
}

/** A door bell: a bright two-note "ting-ting" when someone new steps into the camera's view. */
export function playEntryBell(): void {
  const target = audio();
  if (!target) return;
  const at = target.currentTime + 0.01;
  glide(target, at, 1568, 1568, 0.28, 0.13, 'sine');
  glide(target, at + 0.16, 2093, 2060, 0.42, 0.09, 'sine');
  shimmer(target, at, 0.22, 0.04);
}

/** Warms the audio context up inside the first user gesture, so later chimes never get queued. */
export function primeAudio(): void {
  audio();
}
