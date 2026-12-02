-- 走らずに、既存の道へ評価を投稿できるようにするための調整。
--
-- road_ratings.ride_log_id はもともと任意の列であり、データベース側は空のままの
-- 評価を受け付けられる状態だった。塞いでいたのはアプリの入口だけである。
-- 入口を開けるにあたり、二点だけ手当てする。

-- 1. 重複の防止
--
-- 既存の制約は unique (road_id, user_id, ride_log_id) だが、Postgres では
-- NULL 同士は重複とみなされない。そのため走行記録のない評価は、同じ人が
-- 同じ道へ何件でも入れられてしまう。一人一道につき 1 件に制限する。
-- 取り消した（status = 'removed'）ものは対象から外し、投稿し直せるようにする。
create unique index if not exists road_ratings_no_ride_unique
  on public.road_ratings (road_id, user_id)
  where ride_log_id is null and status <> 'removed';

-- 2. 閲覧枠の扱い
--
-- 投稿 1 件につき閲覧枠が 3 つ増える仕組みがあるが、走らずに投稿できるように
-- すると、枠を稼ぐためだけの投稿を招く。走行記録のある投稿にだけ枠を付ける。
-- 自分が投稿した道を枠なしで見られる点は、どちらの投稿でも変えない。
-- 自分の貢献を確かめるのに枠を使わせないという筋は、走行の有無によらないため。
create or replace function public.trg_grant_contribution_credit()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  if new.ride_log_id is not null then
    insert into public.view_credits(user_id, kind, amount, expires_at, ref_road_id)
    values (new.user_id, 'contribution', 3, date_trunc('month', now()) + interval '1 month', new.road_id);
  end if;
  -- 投稿した本人は、その道を枠なしで見られる
  insert into public.road_unlocks(user_id, road_id)
  values (new.user_id, new.road_id)
  on conflict do nothing;
  return new;
end;
$$;
