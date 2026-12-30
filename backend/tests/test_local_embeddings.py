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
