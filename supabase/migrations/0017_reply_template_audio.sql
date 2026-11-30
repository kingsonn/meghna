-- Meghna 0016: the lines Meghna says hundreds of times a day, synthesized once.
--
-- `0004` already defines reply_templates (shop_id, template_key, language, body): the copy is a row,
-- not a deploy. What is missing is the sound. "ठीक है।", "और कुछ?", "समझ नहीं आया" cost the same to
-- say through the TTS stream as anything else, and waiting for that synthesis is most of the reply
-- latency. They never change, so they are synthesized once (`app/services/reply_templates.py::warm`)
-- and replayed from here as raw PCM. Only the variable part of a reply goes through TTS.
--
-- shop_id stays nullable: a row without a shop is the product's own voice, shared by every shop.

alter table reply_templates
    add column if not exists audio bytea,
    add column if not exists sample_rate integer not null default 22050,
    add column if not exists voice text not null default '',
    add column if not exists synthesized_at timestamptz;

alter table reply_templates enable row level security;
