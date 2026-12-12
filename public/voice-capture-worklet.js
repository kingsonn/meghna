/**
 * Microphone capture on the audio render thread.
 *
 * A ScriptProcessorNode runs its callback on the main thread, so a React render or a camera frame
 * delayed the mic and the reply. This worklet accumulates 4096 samples (~256 ms at 16 kHz) and posts
 * them straight to the page, which only has to forward the buffer to the socket.
 *
 * The page closes the tap when the counter sleeps and opens it when it wakes. The node stays alive
 * in between, so a wake streams on its next buffer instead of rebuilding the graph and refetching
 * this module.
 */
class VoiceCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Float32Array(4096);
    this.length = 0;
    this.open = true;
    this.port.onmessage = (event) => {
      if (!event.data || event.data.type !== 'gate') return;
      this.open = Boolean(event.data.open);
      // A half-filled frame belongs to the listen that just ended: drop it rather than replay it
      // into the next one.
      if (!this.open) this.length = 0;
    };
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel || !this.open) return true;

    for (let i = 0; i < channel.length; i += 1) {
      this.frame[this.length] = channel[i];
      this.length += 1;
      if (this.length === this.frame.length) {
        this.port.postMessage(this.frame);
        this.frame = new Float32Array(4096);
        this.length = 0;
      }
    }
    return true;
  }
}

registerProcessor('voice-capture', VoiceCapture);
