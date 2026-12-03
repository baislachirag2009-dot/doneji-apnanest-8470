-- Initial schema for ApnaNest.
-- DoneJi ran this file against your database when it made it, and
-- recorded it in supabase_migrations.schema_migrations, the same
-- record Supabase's own GitHub integration keeps, so linking the repo
-- later applies only NEWER files. To change the schema, add a NEW file
-- with a newer timestamp. Never edit this one: applied migrations are
-- tracked by timestamp and an edited file is silently skipped.

-- GharConnect: the tables. Safe to run on every start.

-- Everyone who can log in. The role decides what each person may see and do;
-- an "approved" of false means the account waits for the App owner to let it in.
create table if not exists users (
  id             serial primary key,
  name           text not null,
  email          text not null constraint users_email_key unique,
  password_hash  text not null,
  role           text not null default 'family_member' constraint users_role_check check (role in ('family_member', 'app_owner')),
  approved       boolean not null default true,
  created_at     timestamp not null default now(),
  full_name      text
);

-- Families.
create table if not exists families (
  id             serial primary key,
  name           text not null,
  code           text constraint families_code_key unique,
  created_at     timestamp not null default now()
);

-- Family members.
create table if not exists family_members (
  id             serial primary key,
  member         integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  relation       text not null constraint family_members_relation_check check (relation in ('child', 'adult', 'parent', 'senior_citizen')),
  birth_date     date,
  language       text default 'English'::text constraint family_members_language_check check (language in ('English', 'Hindi')),
  private_profile boolean not null default false,
  created_at     timestamp not null default now(),
  constraint family_members_member_family_key unique (member, family),
  constraint family_members_member_key unique (member)
);

-- Events.
create table if not exists events (
  id             serial primary key,
  added_by       integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  title          text not null,
  date           date not null,
  notes          text,
  created_at     timestamp not null default now()
);

-- Memories.
create table if not exists memories (
  id             serial primary key,
  added_by       integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  title          text not null,
  story          text,
  photo          text,
  created_at     timestamp not null default now()
);

-- Shopping list.
create table if not exists shopping_items (
  id             serial primary key,
  added_by       integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  name           text not null,
  quantity       integer default 1::integer constraint shopping_items_quantity_range check (quantity >= 1),
  bought         boolean not null default false,
  created_at     timestamp not null default now()
);

-- Home tasks.
create table if not exists tasks (
  id             serial primary key,
  added_by       integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  title          text not null,
  assigned_to    integer references users(id) on delete cascade,
  due_on         date,
  done           boolean not null default false,
  created_at     timestamp not null default now()
);

-- Notifications.
create table if not exists notifications (
  id             serial primary key,
  member         integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  message        text not null,
  kind           text default 'reminder'::text constraint notifications_kind_check check (kind in ('reminder', 'notice')),
  remind_on      date,
  created_at     timestamp not null default now()
);

-- Memberships.
create table if not exists memberships (
  id             serial primary key,
  member         integer references users(id) on delete cascade,
  family         integer references families(id) on delete cascade,
  plan           text not null constraint memberships_plan_check check (plan in ('monthly', 'yearly', 'lifetime', 'premium')),
  status         text default 'requested'::text constraint memberships_status_check check (status in ('requested', 'active')),
  requested_on   date,
  created_at     timestamp not null default now()
);

-- Monthly gift codes.
create table if not exists gift_codes (
  id             serial primary key,
  code           text constraint gift_codes_code_key unique,
  month          date not null constraint gift_codes_month_key unique,
  created_at     timestamp not null default now()
);

-- Code redemptions.
create table if not exists code_redemptions (
  id             serial primary key,
  member         integer references users(id) on delete cascade,
  gift_code      integer references gift_codes(id) on delete cascade,
  redeemed_on    date,
  created_at     timestamp not null default now(),
  constraint code_redemptions_member_gift_code_key unique (member, gift_code)
);

-- Family games.
create table if not exists games (
  id             serial primary key,
  name           text not null,
  description    text,
  created_at     timestamp not null default now()
);

-- Game scores.
create table if not exists game_scores (
  id             serial primary key,
  player         integer references users(id) on delete cascade,
  game           integer references games(id) on delete cascade,
  score          integer constraint game_scores_score_range check (score >= 0 and score <= 1000),
  created_at     timestamp not null default now(),
  constraint game_scores_player_game_key unique (player, game)
);

-- Sample monthly gift codes, added only while the table is empty.
insert into gift_codes (code, month)
select * from (values
  ('APNA-MONTH1'::text, '2026-07-01'::date)
) as sample (code, month)
where not exists (select 1 from gift_codes);

-- Sample family games, added only while the table is empty.
insert into games (name, description)
select * from (values
  ('Antakshari'::text, 'Sing a song starting with the last letter'::text),
  ('Dumb Charades'::text, 'Act out a movie for the family to guess'::text),
  ('Ludo'::text, 'Classic board game night'::text)
) as sample (name, description)
where not exists (select 1 from games);


-- Security: lock every table against Supabase's public REST API.
-- Supabase publishes every table in the public schema on its anon
-- REST endpoint. Without this, anyone with your project's public key
-- could read and change your data (passwords, orders, everything).
-- Your app connects as the owner and is unaffected; only the public
-- API is shut out. DoneJi runs this for you; it is kept here so the
-- lock stays in place if you ever link this repo in Supabase yourself.
do $$
declare
  t record;
  has_anon boolean := exists (select 1 from pg_roles where rolname = 'anon');
  has_auth boolean := exists (select 1 from pg_roles where rolname = 'authenticated');
begin
  for t in
    select tablename from pg_tables where schemaname = 'public'
  loop
    execute format('alter table public.%I enable row level security', t.tablename);
    if has_anon then
      execute format('revoke all on public.%I from anon', t.tablename);
    end if;
    if has_auth then
      execute format('revoke all on public.%I from authenticated', t.tablename);
    end if;
  end loop;
end
$$;
