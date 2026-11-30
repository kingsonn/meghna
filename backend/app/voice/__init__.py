"""Phase 5: the realtime voice path.

Browser audio goes up one websocket as raw PCM, Sarvam transcribes it in a streaming call, the
orchestrator answers, and Sarvam speaks the reply back down the same socket. Hot lines skip the TTS
call entirely and play from `reply_templates`. The whole path is behind `VOICE_PIPELINE`; when it is
off (or the socket fails) the browser keeps the old Web Speech path.
"""
