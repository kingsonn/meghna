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
