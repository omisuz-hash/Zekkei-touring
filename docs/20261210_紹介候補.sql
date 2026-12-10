-- RSS で検知した新着動画の道のうち、12月に走れるものの紹介文用データ
-- 実行: cd tools/supabase && python3 20260905_db_admin.py sql "$(cat ../../docs/20261210_紹介候補.sql)"
select
  r.name                         as 道,
  r.prefecture                   as 県,
  r.start_label                  as 起点,
  r.end_label                    as 終点,
  round((r.length_m/1000)::numeric, 1) as km,
  r.hint_scenery                 as 絶景度,
  r.hint_winding                 as ワインディング,
  r.mention_count                as 言及数,
  left(coalesce(r.description,''), 160) as 説明,
  r.youtube_channel              as DB上のチャンネル
from public.zekkei_roads r
where r.status = 'published'
  and (
    r.name ilike '%しまなみ海道%'
 or r.name ilike '%羽山渓%'
 or r.name ilike '%鷲羽山%'
 or r.name ilike '%琴弾%'
 or r.name ilike '%ミルクロード%'
 or r.name ilike '%マゼノ%'
 or r.name ilike '%岡山ブルーライン%'
 or r.name ilike '%はりまシーサイド%'
 or r.name ilike '%利根沼田望郷%'
 or r.name ilike '%椎坂%'
 or r.name ilike '%天城越え%'
 or r.name ilike '%日本平パークウェイ%'
 or r.name ilike '%丹後半島%'
 or r.name ilike '%瀬戸設楽%'
 or r.name ilike '%福山グリーンライン%'
  )
order by r.hint_scenery desc nulls last, r.mention_count desc
