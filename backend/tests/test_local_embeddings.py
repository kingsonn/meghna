"""Exercise the installed tokenizers API without downloading model weights."""


def test_local_embedder_pads_and_truncates_batches(tmp_path, monkeypatch):
    import onnxruntime
    from tokenizers import Tokenizer, models, pre_tokenizers

    from app.providers.embeddings import LOCAL_FILES, LocalEmbedder

    for name in LOCAL_FILES:
        (tmp_path / name).touch()
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0, "pen": 1}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.save(str(tmp_path / "tokenizer.json"))
    monkeypatch.setattr(onnxruntime, "InferenceSession", lambda *args, **kwargs: object())

    _, encoder = LocalEmbedder(tmp_path, allow_download=False)._load()
    short, long = encoder.encode_batch(["pen", "pen " * 300])
    assert len(short.ids) == len(long.ids) == 256
    assert sum(short.attention_mask) == 1
    assert sum(long.attention_mask) == 256


def test_warmup_and_concurrent_requests_load_one_local_model(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from time import sleep

    import onnxruntime
    from tokenizers import Tokenizer, models

    from app.config import get_settings
    from app.providers.embeddings import LOCAL_FILES, embedder_for

    for name in LOCAL_FILES:
        (tmp_path / name).touch()
    Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]")).save(str(tmp_path / "tokenizer.json"))
    settings = get_settings().model_copy(update={"embedding_provider": "local", "embedding_model_dir": str(tmp_path)})
    sessions = []

    def load(*args, **kwargs):
        sleep(0.02)
        sessions.append(object())
        return sessions[-1]

    monkeypatch.setattr(onnxruntime, "InferenceSession", load)
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: embedder_for(settings)._load()[0], range(10)))
    assert len(sessions) == 1
    assert all(result is sessions[0] for result in results)
