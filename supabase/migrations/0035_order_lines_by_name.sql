-- A purchase order used to require a catalogue row for every item, which pushed the shop into
-- creating products for things it has never stocked - and the catalogue may only change while the
-- shop is closed. A purchase order is not the catalogue: it names what was ordered, and the row
-- links to a product only when that product already exists. Stock still moves through the same
-- delivery path, which pairs a line with a product before anything touches the shelf.

alter table po_items alter column product_id drop not null;
alter table po_items add column if not exists name text not null default '';
alter table po_items add column if not exists unit text not null default '';
