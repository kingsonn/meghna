/**
 * On-device seeing, before any model is called: MediaPipe's object detector runs on the phone over
 * the live preview a few times a second. It costs nothing, works offline once loaded, and gives the
 * flash vision model a short list of what the detector already labelled.
 *
 * The wasm runtime and the model are served from this app's own origin (public/mediapipe,
 * public/models). Same-origin on purpose: Google's model bucket sends no CORS header, so a browser
 * fetch of it fails, and a kirana's phone gets the detector without a 5 MB download every visit.
 *
 * The CPU delegate is deliberate. The GPU delegate can leave the main thread blocked while it tries
 * to get a WebGL context, which starves the camera preview and every timer on the page; the int8
 * model is small enough that CPU detection a few times a second is plenty for "what is in frame".
 */
import type { ObjectDetector } from '@mediapipe/tasks-vision';

export const WASM_PATH = '/mediapipe/wasm';
export const OBJECT_MODEL = '/models/efficientdet_lite0.tflite';

export type Box = { x: number; y: number; w: number; h: number };

export type SeenObject = { label: string; score: number; box: Box };

export type Scene = {
  objects: SeenObject[];
  at: number;
};

export type Watcher = {
  /** Distinct labels of what is in frame right now, most confident first. */
  labels: () => string[];
  stop: () => void;
};

const FRAME_MS = 300;

export async function startWatching(
  video: HTMLVideoElement,
  onScene: (scene: Scene) => void,
): Promise<Watcher> {
  const mp = await import('@mediapipe/tasks-vision');
  const files = await mp.FilesetResolver.forVisionTasks(WASM_PATH);
  const detector: ObjectDetector = await mp.ObjectDetector.createFromOptions(files, {
    baseOptions: { modelAssetPath: OBJECT_MODEL, delegate: 'CPU' },
    runningMode: 'VIDEO',
    scoreThreshold: 0.35,
    maxResults: 5,
  });

  let stop = false;
  let raf = 0;
  let lastRun = 0;
  let stamp = 0;
  let latest: Scene = { objects: [], at: 0 };

  const tick = () => {
    if (stop) return;
    raf = requestAnimationFrame(tick);
    const now = performance.now();
    if (now - lastRun < FRAME_MS || video.readyState < 2 || !video.videoWidth) return;
    lastRun = now;
    // detectForVideo wants strictly increasing timestamps, even when two frames land in one ms.
    stamp = Math.max(Math.round(now), stamp + 1);
    const width = video.videoWidth;
    const height = video.videoHeight;
    try {
      const found = detector.detectForVideo(video, stamp);
      const objects: SeenObject[] = [];
      for (const detection of found.detections) {
        const best = detection.categories[0];
        const area = detection.boundingBox;
        if (!best || !area) continue;
        objects.push({
          label: best.categoryName || 'object',
          score: best.score,
          box: {
            x: area.originX / width,
            y: area.originY / height,
            w: area.width / width,
            h: area.height / height,
          },
        });
      }
      latest = { objects, at: now };
      onScene(latest);
    } catch (error) {
      console.warn('mediapipe frame skipped', error);
    }
  };
  raf = requestAnimationFrame(tick);

  return {
    labels: () => latest.objects.map((object) => object.label),
    stop: () => {
      stop = true;
      cancelAnimationFrame(raf);
      detector.close();
    },
  };
}
