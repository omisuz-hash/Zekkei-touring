-- フォロー済みの投稿者（X または Instagram）の道から、紹介投稿の候補を出す
-- 使い方:
--   source ~/.zekkei_supabase
--   cd ~/Zekkei-touring/tools/supabase
--   python3 20260905_db_admin.py sql "$(cat ../../docs/20261209_紹介候補.sql)"
-- 1 チャンネルにつき絶景度の高い順に 2 本まで。紹介済みの道は除く。
select channel, road, pref, mentions, scenery, winding, km, s, e, video, note from (
  select r.youtube_channel as channel,
         r.name            as road,
         r.prefecture      as pref,
         r.mention_count   as mentions,
         round(coalesce(r.hint_scenery, 0), 1)  as scenery,
         round(coalesce(r.hint_winding, 0), 1)  as winding,
         round((r.length_m / 1000)::numeric, 1) as km,
         r.start_label as s,
         r.end_label   as e,
         r.youtube_url as video,
         left(coalesce(r.description, ''), 120) as note,
         row_number() over (partition by r.youtube_channel
                            order by coalesce(r.hint_scenery, 0) desc, r.mention_count desc) as rn
    from public.zekkei_roads r
   where r.status = 'published'
     and r.youtube_channel in (
  'さかみきた',
  '榛名【はるな】のバイクで探訪記',
  'Tsuka Walker',
  'イーザイル',
  '独男あいまいライフ',
  'SYUMIちゃんねる',
  '突然rider',
  '5にゃんずライダー',
  'chAngE',
  'STOMP',
  'W800CAFE  メルメルチャンネル',
  '正さん チャンネル',
  '朝活ライダー',
  'ありちゃん',
  'カメウマライダー',
  '軍艦巻き',
  'お燐のバイク旅チャンネル',
  '終活やりたいことは全部やるCh',
  '風鈴ライダー -wind bell rider_motovlog-',
  'そそそのバイク旅TV',
  'Cbr400r Takaprilia RS660',
  'なちの週末バイク旅',
  'akichannel',
  'NAKAのバイキャンチャンネル',
  'LitRider | ツーリングスポット×YZF-R6',
  'photographer関野温の撮影旅',
  'しーまん  | seaman bike & life vlog',
  'Rider T-L',
  'まつぼっくり',
  'TRIPOO!!チャンネル',
  'K.TOP200',
  'ESPRESSO RIDER / エスプレ',
  'リターンライダー　さくたまchan',
  'み山の雑記帳',
  'バイクおじさん',
  'H-SADA【バイクと車を楽しむチャンネル】🏍🚗',
  'sharin-jin',
  'Mi- RIDER',
  'ゼキザップ_モトブログ',
  '練り物ちっくーモトブログ',
  'イチロクのハーレーちゃんねる',
  'ZKライダー',
  'MSX4 RIDER (マジェックスフォーライダー)',
  'サルカブ',
  'しょうたろうモトブログ -Shotaro_Motovlog-',
  'Oji〜 | シニアライフと旅の楽しみ',
  '島民スタイル',
  'SHU MOTOR VLOG',
  '【ゆっくりバイクで一人旅】Nanjack Motorcycle',
  'よっしゃのバイクで旅チャンネル',
  'MIISA(みーさ)🥩🍜',
  'みぃこch',
  'Joe03 釣りとバイクとアウトドア',
  'Ray',
  'I Am Rider',
  'ケロステ',
  '旅するインドアRider',
  'やさおバイクダイアリー【モトブログ】',
  'あおたび!/aotabi',
  'サメスキー【バイク×旅】',
  'NC_muller',
  '森キャンプ公平'
     )
     and r.name not in ('国道122号','利根沼田望郷ライン','茅ヶ岳広域農道','国道173号','おが潮風街道')
) t
where rn <= 2
order by scenery desc, mentions desc;
