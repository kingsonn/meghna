-- Supplier orders leave by email now. "logged" is a delivered-to-the-log order: the mailer wrote the
-- whole message because the deployment has no SMTP host yet. It is not a failure and must not be
-- retried as one.

alter table purchase_orders drop constraint if exists purchase_orders_dispatch_status_check;
alter table purchase_orders add constraint purchase_orders_dispatch_status_check
    check (dispatch_status in ('pending', 'sent', 'logged', 'failed', 'skipped'));
