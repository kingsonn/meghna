-- Meghna 0008: a read-only per-line projection of the cart.
--
-- The reporting code, and anything that still thinks of "a sale" as one row per product, reads this
-- view. It is derived from sales + sale_items, so it can never disagree with the cart it shows, and
-- it is not writable: writes go through meghna_confirm_sale or the sales service.

create or replace view sale_lines with (security_invoker = true) as
select si.id                as id,
       s.id                 as sale_id,
       s.shop_id            as shop_id,
       si.product_id        as product_id,
       s.customer_id        as customer_id,
       si.quantity          as quantity,
       si.unit_price_paise  as unit_price_paise,
       si.line_total_paise  as total_paise,
       s.payment_mode       as payment_mode,
       s.transcript         as transcript,
       s.created_at         as created_at
  from sale_items si
  join sales s on s.id = si.sale_id;
