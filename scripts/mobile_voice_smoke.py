"""Run after npm run build with Python Playwright and Chromium installed.

A fresh mobile browser loads dist/ at localhost, or the supplied deployed origin.
All API and socket traffic is simulated. No shop or physical microphone is used.
"""
import io
import sys
import wave
from pathlib import Path

from playwright.sync_api import sync_playwright

DIST = Path(__file__).resolve().parents[1] / "dist"
origin = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:58585"
wav = io.BytesIO()
with wave.open(wav, "wb") as audio:
    audio.setparams((1, 2, 16000, 0, "NONE", "NONE"))
    audio.writeframes(bytes(16000))

requests = []


def serve(route):
    url = route.request.url.split("?")[0]
    path = url.removeprefix(origin)
    if path == "/api/auth/status":
        return route.fulfill(json={"signed_in": True, "language": "en"})
    if path == "/api/sessions":
        return route.fulfill(json={"session_id": "test", "language": "en"})
    if path == "/api/tts":
        requests.append(route.request.post_data_json["text"])
        if len(requests) <= 2:
            return route.fulfill(status=503)
        return route.fulfill(body=wav.getvalue(), content_type="audio/wav")
    if path.startswith("/api/"):
        return route.fulfill(json={})
    if not path.startswith("/") or route.request.method != "GET":
        return route.abort()
    if len(sys.argv) > 1:
        return route.continue_()
    asset = (DIST / (path[1:] or "index.html")).resolve()
    if asset.is_relative_to(DIST) and asset.is_file():
        return route.fulfill(path=asset)
    return route.abort()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(**pw.devices["Pixel 7"], service_workers="block")
    page.set_default_timeout(12000)
    page.route("**/*", serve)
    page.add_init_script("""
    window.SpeechRecognition = class {
      start() { window.recognizer = this; }
      abort() { window.recognizer = null; }
    };
    window.hear = transcript => {
      const result = [{transcript}];
      result.isFinal = true;
      recognizer.onresult({resultIndex:0, results:[result]});
    };
    window.sockets = [];
    window.inputs = [];
    window.frames = 0;
    window.played = [];
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (...args) {
      if (this.buffer?.duration >= 0.45) played.push(this.buffer.duration);
      return start.apply(this, args);
    };
    window.WebSocket = class {
      static OPEN = 1;
      constructor(url) {
        this.url = url;
        sockets.push(this);
        setTimeout(() => { this.readyState = 1; this.onopen(); }, 10);
      }
      send(data) { if (data instanceof ArrayBuffer) frames++; }
      close() {
        if (this.readyState === 3) return;
        this.readyState = 3;
        this.onclose({code:1000});
      }
    };
    navigator.mediaDevices.getUserMedia = async options => {
      if (options.video) throw new DOMException('No camera', 'NotFoundError');
      window.sourceGraph ??= new AudioContext();
      const stream = sourceGraph.createMediaStreamDestination().stream;
      inputs.push(stream);
      return stream;
    };
    """)
    # A new phone must not fetch or play a welcome on page load or first touch.
    auth = "**/api/auth/status"
    page.route(auth, lambda r: r.fulfill(json={"signed_in": False, "device": {"known": False}}))
    page.goto(origin)
    page.wait_for_selector(".dw-cta")
    assert page.title().startswith("Tara")
    page.wait_for_timeout(400)
    assert not requests and page.evaluate("played.length === 0")
    with page.expect_request("**/api/tts") as first:
        page.locator(".dw-press").tap()
    assert "Which language" in first.value.post_data_json["text"]
    page.goto("about:blank")
    page.unroute(auth)
    requests.clear()
    page.goto(origin)
    page.locator(".dw-press").tap()
    assert not requests
    button = page.locator(".screen-tap")
    button.tap()
    page.wait_for_function("frames > 2")
    assert page.evaluate("inputs.length === 1 && sockets[0].url.includes('setup_speech=client')")
    page.evaluate("inputs[0].getAudioTracks()[0].stop()")
    page.wait_for_function("inputs.length === 2 && document.querySelector('[data-phase=listening]')")
    page.evaluate("sockets[0].close()")
    page.wait_for_function("sockets.length === 2 && inputs.length === 3")
    page.wait_for_selector("[data-phase=listening]")
    assert page.evaluate("sockets[0].url === sockets[1].url")
    page.evaluate("""sockets[1].onmessage({data: JSON.stringify({
      type:'reply', clientSpeech:true, language:'en', text:'Item 2 of 2. What is the MRP of Tea?'
    })})""")
    page.wait_for_selector("[data-phase=awake]")
    assert "retry" in button.get_attribute("aria-label")
    button.tap()
    page.wait_for_selector("[data-phase=listening]")
    assert len(requests) == 3 and len(set(requests)) == 1

    # The UPI reply's HTTP backup finished before delayed socket PCM reached the phone.
    # Count actual scheduled sources, including audio delivered after capture resumes.
    page.evaluate("""() => {
      played.length = 0;
      window.reply = turn => {
        const send = m => sockets[1].onmessage({data:JSON.stringify(m)});
        send({type:'turn', turn});
        send({type:'reply', turn, text:'Three notebooks. Total 150 rupees. UPI. Save?'});
      };
      window.pcm = () => sockets[1].onmessage({data:new ArrayBuffer(24000)});
      reply(1);
    }""")
    page.wait_for_selector("[data-phase=followup]")
    page.evaluate("pcm()")
    assert page.evaluate("played") == [0.5]
    # A new turn can stream the same words again. Do not suppress legitimate repeats.
    page.evaluate("reply(2); pcm()")
    page.wait_for_selector("[data-phase=followup]")
    assert page.evaluate("played") == [0.5, 0.75]
    assert len(requests) == 4
    button.tap()
    page.wait_for_selector("[data-phase=asleep]")
    count = page.evaluate("frames")
    page.wait_for_timeout(1700)
    assert page.evaluate("frames") == count and page.locator("[data-phase=asleep]").count()
    page.evaluate("hear('Sitara')")
    assert page.locator("[data-phase=asleep]").count()
    for name in ("Tara", "तारा", "Taara"):
        page.evaluate("name => hear(name)", name)
        page.wait_for_selector("[data-phase=listening]")
        button.tap()
        page.wait_for_selector("[data-phase=asleep]")
    print("Passed silent launch, first question and Tara wake words.")
    browser.close()
    print("Passed track loss, clean disconnect, failed playback, tap to replay, late audio, next turn and sleep.")
