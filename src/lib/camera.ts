/**
 * The live camera behind the one button. One rear-camera stream feeds the on-screen preview, the
 * MediaPipe detector and the frame that goes to the flash vision model, so they all see the same
 * picture and only one camera is ever open.
 */

export type CameraFault = 'denied' | 'missing' | 'unsupported';

export class CameraError extends Error {
  constructor(readonly fault: CameraFault) {
    super(`camera:${fault}`);
    this.name = 'CameraError';
  }
}

export const CAMERA_BUSY = 'camera:busy';

export async function openCamera(): Promise<MediaStream> {
  if (!navigator.mediaDevices?.getUserMedia) throw new CameraError('unsupported');
  try {
    return await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: 'environment' },
        width: { ideal: 1280 },
        height: { ideal: 720 },
      },
    });
  } catch (error) {
    const name = error instanceof DOMException ? error.name : '';
    if (name === 'NotAllowedError' || name === 'SecurityError') throw new CameraError('denied');
    if (name === 'NotFoundError' || name === 'OverconstrainedError') throw new CameraError('missing');
    throw new CameraError('unsupported');
  }
}

export function attach(video: HTMLVideoElement, stream: MediaStream): Promise<void> {
  video.srcObject = stream;
  video.muted = true;
  video.playsInline = true;
  return video.play().catch(() => undefined);
}

/**
 * Waits until the stream has actually delivered a frame. A phone's rear camera takes 1.5–3 s to warm
 * up and longer the very first time (the permission prompt holds it), a laptop's is ready at once;
 * a fixed sleep is either too long or too short, so wait for the frame itself. `null` at the
 * deadline, never the empty video: a caller that gets the video believes it has a picture.
 */
export function waitForFrame(
  video: HTMLVideoElement | null,
  timeoutMs = 2500,
): Promise<HTMLVideoElement | null> {
  if (!video) return Promise.resolve(null);
  if (video.videoWidth > 0 && video.readyState >= 2) return Promise.resolve(video);
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve) => {
    const check = () => {
      if (video.videoWidth > 0 && video.readyState >= 2) return resolve(video);
      if (Date.now() >= deadline) return resolve(null);
      window.setTimeout(check, 60);
    };
    check();
  });
}

/** The newest frame as a JPEG, long side capped: small enough to upload over a shop's mobile data. */
export function grabFrame(video: HTMLVideoElement, maxSide = 1280): Promise<Blob> {
  const width = video.videoWidth;
  const height = video.videoHeight;
  if (!width || !height) return Promise.reject(new CameraError('missing'));
  const scale = Math.min(1, maxSide / Math.max(width, height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext('2d');
  if (!context) return Promise.reject(new CameraError('unsupported'));
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new CameraError('unsupported'))),
      'image/jpeg',
      0.84,
    );
  });
}
