-- A shop is closed until its shelf is set up. `shops.is_open` was born `true`, so every new owner had
-- a shop that said "open" with nothing on the shelf, and "dukaan khol do" on the first turn opened a
-- shop that had never been set up (setup capabilities 10 and 7).
alter table shops alter column is_open set default false;

-- Shops still open only because of that default: nothing on the shelf, setup never finished.
update shops s
   set is_open = false
 where s.is_open = true
   and not exists (
        select 1 from products p where p.shop_id = s.id and p.is_active
   )
   and not exists (
        select 1 from shop_setup ss where ss.shop_id = s.id and ss.completed_at is not null
   );
