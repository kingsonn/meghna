/**
 * What the door is allowed to use. The back office is spoken, so the microphone is not optional: a
 * pressed door asks for microphone and camera together, then works out which one was refused so the
 * screen can say the right thing instead of a generic "not allowed".
 */

export type MediaAccess = {
  audio: boolean;
  video: boolean;
  /** Why the request fell short: a refused microphone stops the door, a refused camera does not. */
  blocked: 'none' | 'unsupported' | 'audio' | 'video';
};

type Devices = MediaDevices;

export type MicPermission = 'granted' | 'prompt' | 'denied' | 'unknown';

const REMEMBERED = 'meghna.mic';

/**
 * What the browser will do when the door asks for the microphone.
 *
 * `granted` means the door opens without a dialog and without a word about permissions; `prompt`
 * means the browser is about to show its own dialog, so she says one line over it. Browsers without
 * this query (Safari) answer `unknown`, and the remembered grant below covers the second visit.
 */
export async function microphonePermission(): Promise<MicPermission> {
  const permissions = typeof navigator === 'undefined' ? null : navigator.permissions;
  if (!permissions?.query) return 'unknown';
  try {
    const status = await permissions.query({ name: 'microphone' as PermissionName });
    return status.state as MicPermission;
  } catch {
    return 'unknown';
  }
}

/** True once this phone has granted the microphone, so a returning owner is never asked twice. */
export function micWasGranted(): boolean {
  try {
    return window.localStorage.getItem(REMEMBERED) === 'on';
  } catch {
    return false;
  }
}

export function rememberMic(granted: boolean): void {
  try {
    window.localStorage.setItem(REMEMBERED, granted ? 'on' : 'off');
  } catch {
    /* private mode: the browser will simply ask again next time */
  }
}

async function open(devices: Devices, constraints: MediaStreamConstraints): Promise<MediaStream | null> {
  try {
    return await devices.getUserMedia(constraints);
  } catch {
    return null;
  }
}

function stop(stream: MediaStream): void {
  for (const track of stream.getTracks()) track.stop();
}

export async function askForVoiceAndCamera(): Promise<MediaAccess> {
  const devices = typeof navigator === 'undefined' ? null : navigator.mediaDevices;
  if (!devices?.getUserMedia) return { audio: false, video: false, blocked: 'unsupported' };

  const both = await open(devices, { audio: true, video: true });
  if (both) {
    stop(both);
    return { audio: true, video: true, blocked: 'none' };
  }

  // One of the two was refused or is missing. Ask for them one at a time to name the right one.
  const mic = await open(devices, { audio: true });
  if (!mic) return { audio: false, video: false, blocked: 'audio' };
  stop(mic);

  const camera = await open(devices, { audio: false, video: true });
  if (!camera) return { audio: true, video: false, blocked: 'video' };
  stop(camera);
  return { audio: true, video: true, blocked: 'none' };
}
