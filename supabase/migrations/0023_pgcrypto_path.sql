-- pgcrypto lives in the `extensions` schema on Supabase, not in `public`.
--
-- Every SECURITY DEFINER function here pins its own search_path, which is what keeps a caller from
-- redirecting a lookup. The ones written with `public, pg_temp` could not see `gen_random_bytes`,
-- `crypt` or `gen_salt` on Supabase — sign-up answered 500 with "function gen_random_bytes(integer)
-- does not exist" while local Postgres passed, because there pgcrypto sits in `public`.
--
-- Fix it for every such function at once instead of copying bodies: reset the path of each security
-- definer function that mentions a pgcrypto routine. `extensions` is ignored where it does not
-- exist, so local databases are unaffected.

do $$
declare
    f record;
begin
    for f in
        select p.oid::regprocedure as signature
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'public'
           and p.prosecdef
           and p.prosrc ~ '(gen_random_bytes|gen_salt|gen_random_uuid|crypt\(|digest\(|hmac\()'
    loop
        execute format('alter function %s set search_path = public, extensions, pg_temp', f.signature);
    end loop;
end $$;
