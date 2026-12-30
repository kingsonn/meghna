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
    window.sockets = [];
    window.inputs = [];
    window.frames = 0;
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
    page.goto(origin)
    page.locator(".dw-press").tap()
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
    button.tap()
    page.wait_for_selector("[data-phase=asleep]")
    count = page.evaluate("frames")
    page.wait_for_timeout(1700)
    assert page.evaluate("frames") == count and page.locator("[data-phase=asleep]").count()
    browser.close()
    print("Passed track loss, clean disconnect, failed playback, tap to replay and intentional sleep.")
