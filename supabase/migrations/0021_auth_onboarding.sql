-- Sign-up as a shopkeeper actually does it: language first, then name, then the mobile number,
-- then a 4-digit PIN. Nothing is written until the last step, so an owner who walks away halfway
-- through leaves no empty shop behind.
--
-- The half-finished answers live in `onboarding_sessions` (15 minutes, one row per attempt) and are
-- thrown away on commit. `meghna_owner_register_new()` is the only function that creates a shop for
-- a person; everything after it reuses 0020's login, session and device functions.

alter table shops add column if not exists secondary_language text;
alter table shops add column if not exists onboarded_at timestamptz;

do $$
begin
    if not exists (
        select 1 from pg_constraint where conname = 'shops_secondary_language_check'
    ) then
        alter table shops
            add constraint shops_secondary_language_check
            check (secondary_language is null or secondary_language in ('hi', 'mr', 'en'));
    end if;
end $$;

create table if not exists onboarding_sessions (
    id                 uuid primary key default gen_random_uuid(),
    token_hash         text not null unique
                       check (token_hash ~ '^[0-9a-f]{64}$'),
    device_id          text not null,
    name               text not null default '',
    phone              text,
    language           text not null default 'hi'
                       check (language in ('hi', 'mr', 'en')),
    secondary_language text
                       check (secondary_language is null or secondary_language in ('hi', 'mr', 'en')),
    attempts           integer not null default 0 check (attempts >= 0),
    created_at         timestamptz not null default now(),
    expires_at         timestamptz not null default now() + interval '15 minutes'
);

create index if not exists onboarding_sessions_device_idx on onboarding_sessions (device_id);

alter table onboarding_sessions enable row level security;

comment on table onboarding_sessions is
    'Half-finished sign-ups (15 min). Holds no PIN: the PIN is set on commit, into owner_credentials.';

-- The step the app should show next, and the shop it will land in. Safe to answer before the owner
-- exists: it names no phone, no books and no stock.
create or replace function meghna_device_status(p_device_id text)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_device devices;
    v_shop shops;
    v_owner owners;
begin
    if p_device_id is null or btrim(p_device_id) = '' then
        return jsonb_build_object('ok', false,
            'error', jsonb_build_object('code', 'invalid_device', 'message', 'A device id is required.'));
    end if;

    select * into v_device from devices where device_id = p_device_id;
    if v_device.device_id is null then
        -- A phone nobody has registered: the owner either logs in with a number that already has a
        -- shop, or starts a new one. Registering must never be assumed on a phone that is new.
        return jsonb_build_object(
            'ok', true,
            'known', false,
            'revoked', false,
            'has_owner', false,
            'needs_choice', true,
            'needs_registration', false,
            'needs_login', false
        );
    end if;

    select * into v_shop from shops where id = v_device.shop_id;
    if v_device.owner_id is not null then
        select * into v_owner from owners where id = v_device.owner_id;
    end if;

    return jsonb_build_object(
        'ok', true,
        'known', true,
        'revoked', v_device.revoked_at is not null,
        'shop_slug', v_shop.slug,
        'shop_name', v_shop.name,
        'language', v_shop.preferred_language,
        'secondary_language', v_shop.secondary_language,
        'has_owner', v_owner.id is not null,
        'owner_name', case when v_device.owner_id is not null then v_owner.name end,
        -- A known phone whose shop has no owner yet (a prototype shop, or a retry after a dropped
        -- connection) registers; one with an owner logs in.
        'needs_choice', false,
        'needs_registration', v_owner.id is null,
        'needs_login', v_owner.id is not null
    );
end;
$$;

-- Start (or restart) a sign-up on this phone. Refused once the phone already belongs to an owner:
-- then the answer is the PIN, not a second shop.
create or replace function meghna_onboarding_start(p_device_id text)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_device devices;
    v_owner owners;
    v_token text := encode(gen_random_bytes(32), 'hex');
begin
    if p_device_id is null or btrim(p_device_id) = '' then
        return meghna_auth_error('invalid_device', 'A device id is required.');
    end if;

    select * into v_device from devices where device_id = p_device_id;
    if v_device.owner_id is not null then
        select * into v_owner from owners where id = v_device.owner_id;
    end if;
    if v_owner.id is not null then
        return meghna_auth_error('already_registered', 'This phone already has a shop. Log in instead.');
    end if;

    delete from onboarding_sessions where expires_at < now() - interval '1 day';
    delete from onboarding_sessions where device_id = p_device_id;

    insert into onboarding_sessions (token_hash, device_id)
    values (encode(digest(v_token, 'sha256'), 'hex'), p_device_id);

    return jsonb_build_object(
        'ok', true,
        'token', v_token,
        'step', 'name',
        'expires_in_seconds', 900
    );
end;
$$;

-- Name, number and the language pair. Every field is optional so the app can save one answer per
-- spoken turn; the phone is echoed back digit by digit for the owner to confirm.
create or replace function meghna_onboarding_update(
    p_token              text,
    p_name               text default null,
    p_phone              text default null,
    p_language           text default null,
    p_secondary_language text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v_onb onboarding_sessions;
    v_phone text;
    v_name text;
    v_lang text;
    v_secondary text;
begin
    select * into v_onb from onboarding_sessions
     where token_hash = encode(digest(coalesce(p_token, ''), 'sha256'), 'hex')
       and expires_at > now();
    if v_onb.id is null then
        return meghna_auth_error('onboarding_expired', 'That sign-up timed out. Start again.');
    end if;

    v_name := coalesce(nullif(btrim(coalesce(p_name, '')), ''), nullif(v_onb.name, ''));
    if p_name is not null and (char_length(v_name) < 1 or char_length(v_name) > 60) then
        return meghna_auth_error('invalid_name', 'Say the name of the shop owner.');
    end if;

    if p_phone is not null then
        v_phone := meghna_normalise_phone(p_phone);
        if v_phone is null then
            return meghna_auth_error('invalid_phone', 'Enter a 10-digit mobile number.');
        end if;
        if exists (select 1 from owners where phone = v_phone) then
            return meghna_auth_error('phone_in_use', 'That number is already registered. Log in instead.');
        end if;
    else
        v_phone := v_onb.phone;
    end if;

    v_lang := coalesce(p_language, v_onb.language);
    if v_lang not in ('hi', 'mr', 'en') then
        return meghna_auth_error('invalid_language', 'Choose Hindi, Marathi or English.');
    end if;
    v_secondary := coalesce(p_secondary_language, v_onb.secondary_language);
    if v_secondary is not null and v_secondary not in ('hi', 'mr', 'en') then
        return meghna_auth_error('invalid_language', 'Choose Hindi, Marathi or English.');
    end if;
    if v_secondary = v_lang then
        v_secondary := null;
    end if;

    update onboarding_sessions
       set name = coalesce(v_name, ''),
           phone = v_phone,
           language = v_lang,
           secondary_language = v_secondary
     where id = v_onb.id;

    return jsonb_build_object(
        'ok', true,
        'step', case
                    when v_phone is null then 'phone'
                    when char_length(coalesce(v_name, '')) = 0 then 'name'
                    else 'pin'
                end,
        'name', v_name,
        'phone', v_phone,
        'phone_digits', case
                            when v_phone is null then null
                            else to_jsonb(string_to_array(v_phone, null))
                        end,
        'language', v_lang,
        'secondary_language', v_secondary
    );
end;
$$;

-- The commit. One transaction: shop (or the phone's unowned shop), owner, PIN hash, device binding
-- and a signed-in session. A failure anywhere leaves no half-created shop.
create or replace function meghna_owner_register_new(
    p_token        text,
    p_pin          text,
    p_shop_name    text default '',
    p_device_label text default '',
    p_platform     text default '',
    p_ip           inet default null,
    p_user_agent   text default ''
)
returns jsonb
language plpgsql
security definer
set search_path = public, extensions, pg_temp
as $$
declare
    v_onb     onboarding_sessions;
    v_name    text;
    v_phone   text;
    v_shop    shops;
    v_device  devices;
    v_owner   owners;
    v_slug    text;
    v_bound   jsonb;
    v_session jsonb;
begin
    select * into v_onb from onboarding_sessions
     where token_hash = encode(digest(coalesce(p_token, ''), 'sha256'), 'hex')
       and expires_at > now();
    if v_onb.id is null then
        return meghna_auth_error('onboarding_expired', 'That sign-up timed out. Start again.');
    end if;

    v_name := btrim(coalesce(v_onb.name, ''));
    v_phone := meghna_normalise_phone(v_onb.phone);
    if char_length(v_name) < 1 or char_length(v_name) > 60 then
        return meghna_auth_error('invalid_name', 'Say the name of the shop owner.');
    end if;
    if v_phone is null then
        return meghna_auth_error('invalid_phone', 'Enter a 10-digit mobile number.');
    end if;
    if meghna_pin_is_weak(p_pin) then
        return meghna_auth_error('weak_pin', 'Choose a 4-digit PIN that is not 0000, 1234 or a run.');
    end if;
    if exists (select 1 from owners where phone = v_phone) then
        return meghna_auth_error('phone_in_use', 'That number is already registered. Log in instead.');
    end if;

    -- A phone that used the prototype already owns a shop: claim it, never create a second one.
    select * into v_device from devices where device_id = v_onb.device_id;
    if v_device.device_id is not null then
        select * into v_shop from shops where id = v_device.shop_id;
        if v_shop.id is not null and exists (select 1 from owners where shop_id = v_shop.id) then
            return meghna_auth_error('already_registered', 'This shop already has an owner. Log in instead.');
        end if;
    end if;

    if v_shop.id is null then
        v_slug := 'shop-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 10);
        insert into shops (slug, name, owner_name, address, currency,
                           preferred_language, secondary_language, onboarded_at)
        values (v_slug,
                coalesce(nullif(btrim(coalesce(p_shop_name, '')), ''), v_name || ' ki dukaan'),
                v_name, '', 'INR', v_onb.language, v_onb.secondary_language, now())
        returning * into v_shop;
        insert into shop_setup (shop_id, status, items_count)
        values (v_shop.id, 'pending', 0);
    end if;

    update shops
       set name = coalesce(nullif(btrim(coalesce(p_shop_name, '')), ''), name),
           owner_name = v_name,
           preferred_language = v_onb.language,
           secondary_language = v_onb.secondary_language,
           onboarded_at = now()
     where id = v_shop.id
    returning * into v_shop;

    insert into owners (shop_id, phone, name, role)
    values (v_shop.id, v_phone, v_name, 'owner')
    returning * into v_owner;

    insert into owner_credentials (owner_id, pin_hash)
    values (v_owner.id, crypt(p_pin, gen_salt('bf', 12)));

    v_bound := meghna_bind_device(v_owner.id, v_shop.id, v_onb.device_id, p_device_label, p_platform);
    if v_bound ? 'error' then
        delete from owners where id = v_owner.id;
        return v_bound;
    end if;

    v_session := meghna_issue_session(v_owner.id, v_shop.id, v_onb.device_id, p_ip, p_user_agent);
    if v_session ? 'error' then
        delete from owners where id = v_owner.id;
        return v_session;
    end if;

    update owners set last_login_at = now() where id = v_owner.id;
    insert into auth_attempts (phone, owner_id, device_id, ip, method, outcome)
    values (v_phone, v_owner.id, v_onb.device_id, p_ip, 'pin', 'success');
    perform meghna_auth_audit(v_shop.id, 'owner_registered', 'new shop and owner registered',
        jsonb_build_object('owner_id', v_owner.id, 'device_id', v_onb.device_id,
                           'language', v_onb.language, 'secondary_language', v_onb.secondary_language));

    delete from onboarding_sessions where id = v_onb.id;

    return jsonb_build_object(
        'ok', true,
        'token', v_session ->> 'token',
        'expires_at', v_session -> 'expires_at',
        'owner', jsonb_build_object('id', v_owner.id, 'name', v_owner.name,
                                    'phone', v_owner.phone, 'role', v_owner.role),
        'shop', jsonb_build_object('id', v_shop.id, 'slug', v_shop.slug, 'name', v_shop.name,
                                   'owner_name', v_shop.owner_name,
                                   'language', v_shop.preferred_language,
                                   'secondary_language', v_shop.secondary_language),
        'device', v_bound
    );
end;
$$;

-- Changing the language pair later ("speak Marathi from now on") is a five-second job, not a PIN
-- dialog: the session already proves who is asking.
create or replace function meghna_owner_set_language(
    p_token              text,
    p_language           text,
    p_secondary_language text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    v record;
    v_secondary text := p_secondary_language;
begin
    select * into v from meghna_lookup_session(p_token);
    if v.session_id is null or v.revoked_at is not null or v.expires_at <= now() then
        return meghna_auth_error('no_session', 'Not logged in.');
    end if;
    if p_language is null or p_language not in ('hi', 'mr', 'en') then
        return meghna_auth_error('invalid_language', 'Choose Hindi, Marathi or English.');
    end if;
    if v_secondary is not null and v_secondary not in ('hi', 'mr', 'en') then
        return meghna_auth_error('invalid_language', 'Choose Hindi, Marathi or English.');
    end if;
    if v_secondary = p_language then
        v_secondary := null;
    end if;

    update shops
       set preferred_language = p_language,
           secondary_language = v_secondary
     where id = v.shop_id;

    update auth_sessions set expires_at = now() + interval '180 days' where id = v.session_id;

    return jsonb_build_object('ok', true, 'language', p_language, 'secondary_language', v_secondary);
end;
$$;

-- ---------------------------------------------------------------------------------------------
-- No public execution (same rule as 0020): the API connects as the owner role, anon gets nothing.
-- ---------------------------------------------------------------------------------------------
revoke execute on function
    meghna_device_status(text),
    meghna_onboarding_start(text),
    meghna_onboarding_update(text, text, text, text, text),
    meghna_owner_register_new(text, text, text, text, text, inet, text),
    meghna_owner_set_language(text, text, text)
from public;

do $$
declare
    role_name text;
begin
    for role_name in select rolname from pg_roles where rolname in ('anon', 'authenticated') loop
        execute format(
            'revoke execute on function '
            'meghna_device_status(text), '
            'meghna_onboarding_start(text), '
            'meghna_onboarding_update(text, text, text, text, text), '
            'meghna_owner_register_new(text, text, text, text, text, inet, text), '
            'meghna_owner_set_language(text, text, text) '
            'from %I', role_name);
    end loop;
end $$;
