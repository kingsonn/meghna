/**
 * A shop door bell, driven by MediaPipe's person boxes.
 *
 * The detector runs a few times a second and its boxes flicker, so a tone on every frame would ring
 * forever. This watches the *stable* number of people in view: a rise that holds for a moment is
 * someone walking in, and it rings once. A person has to stay gone for a while before coming back
 * counts as a second arrival, and a short cooldown stops two nearby boxes from double-ringing.
 */

/** A new count only counts once it has held this long. */
const SETTLE_MS = 900;
/** Someone gone this long and back again is a new arrival. */
const GONE_MS = 3000;
/** Never two rings closer together than this, whatever the detector says. */
const COOLDOWN_MS = 2500;
/** Below this the box is usually a chair or a poster, not a person. */
const PERSON_SCORE = 0.5;

export function countPeople(objects: { label: string; score: number }[]): number {
  return objects.filter(
    (object) => object.label.toLowerCase() === 'person' && object.score >= PERSON_SCORE,
  ).length;
}

export type PresenceBell = {
  /** Feed one detector frame. Returns true when this frame rang the bell. */
  observe: (people: number, now: number) => boolean;
};

export function createPresenceBell(ring: () => void): PresenceBell {
  let people = 0;
  let candidate = 0;
  let candidateSince = 0;
  let goneSince: number | null = null;
  let lastRing = -Infinity;

  return {
    observe(next, now) {
      if (next === 0) {
        goneSince ??= now;
        if (now - goneSince >= GONE_MS) people = 0;
      } else {
        goneSince = null;
      }

      if (next !== candidate) {
        candidate = next;
        candidateSince = now;
        return false;
      }
      if (now - candidateSince < SETTLE_MS) return false;

      if (candidate > people && now - lastRing >= COOLDOWN_MS) {
        people = candidate;
        lastRing = now;
        ring();
        return true;
      }
      people = candidate;
      return false;
    },
  };
}
