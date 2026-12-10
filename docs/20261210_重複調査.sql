-- 公開中の道のうち、別の道と実質的に同じ区間を指しているものの数を測る
-- 判定: 短いほうの道の「起点」と「終点」が、どちらも長いほうの道の線から 1km 以内にある
--       かつ 2 本の線が 200m 以内に接近している
-- 内訳: 長さの比が 70% 以上 → ほぼ同じ道（名寄せの対象）
--       70% 未満           → 長い道の一部区間（見どころ区間として残す余地あり）
-- 実行: cd tools/supabase && python3 20260905_db_admin.py sql "$(cat ../../docs/20261210_重複調査.sql)"
-- 2026-12-10 の実測: 公開中 4,485 / 重複候補ペア 2,232 / 重なっている道 1,294 / 名寄せ後 3,191
with dup as (
  select a.id as a_id, b.id as b_id,
         b.length_m / nullif(a.length_m, 0) as ratio
  from public.zekkei_roads a
  join public.zekkei_roads b
    on st_dwithin(a.geom, b.geom, 200)
   and (a.length_m > b.length_m or (a.length_m = b.length_m and a.id < b.id))
  where a.status = 'published'
    and b.status = 'published'
    and st_dwithin(st_startpoint(b.geom::geometry)::geography, a.geom, 1000)
    and st_dwithin(st_endpoint(b.geom::geometry)::geography,   a.geom, 1000)
),
per_b as (
  select b_id, max(ratio) as best_ratio from dup group by b_id
)
select
  (select count(*) from public.zekkei_roads where status = 'published') as 公開中,
  (select count(*) from per_b)                                          as 重なっている道,
  (select count(*) from per_b where best_ratio >= 0.7)                  as うちほぼ同じ道,
  (select count(*) from per_b where best_ratio <  0.7)                  as うち長い道の一部区間,
  (select count(*) from public.zekkei_roads where status = 'published')
    - (select count(*) from per_b where best_ratio >= 0.7)              as ほぼ同じ道だけ除いた本数,
  (select count(*) from public.zekkei_roads where status = 'published')
    - (select count(*) from per_b)                                      as すべて除いた本数
