-- 公開中の道のうち、別の道と実質的に同じ区間を指しているものの数を測る
-- 判定: 短いほうの道の「起点」と「終点」が、どちらも長いほうの道の線から 1km 以内にある
--       かつ 2 本の線が 200m 以内に接近している
-- 実行: cd tools/supabase && python3 20260905_db_admin.py sql "$(cat ../../docs/20261210_重複調査.sql)"
with dup as (
  select a.id as a_id, b.id as b_id
  from public.zekkei_roads a
  join public.zekkei_roads b
    on st_dwithin(a.geom, b.geom, 200)
   and (a.length_m > b.length_m or (a.length_m = b.length_m and a.id < b.id))
  where a.status = 'published'
    and b.status = 'published'
    and st_dwithin(st_startpoint(b.geom::geometry)::geography, a.geom, 1000)
    and st_dwithin(st_endpoint(b.geom::geometry)::geography,   a.geom, 1000)
)
select
  (select count(*) from public.zekkei_roads where status = 'published') as 公開中,
  (select count(*) from dup)                                            as 重複候補ペア,
  (select count(distinct b_id) from dup)                                as 重なっている道,
  (select count(*) from public.zekkei_roads where status = 'published')
    - (select count(distinct b_id) from dup)                            as 名寄せ後の推定本数
