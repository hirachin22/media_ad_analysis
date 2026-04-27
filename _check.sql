\echo === Rule set 1: applicant / メディア元名 ===
SELECT match_field, match_type, match_value, media_bucket, source_domain, priority
FROM dim.media_bucket_rule
WHERE source_domain='applicant' AND match_field='メディア元名'
  AND match_value IN ('採用ホームページ','Indeed（有料）','Indeed（無料）','スタンバイ（有料）','スタンバイ（無料）','求人ボックス（有料）','求人ボックス（無料）')
ORDER BY match_value;

\echo === Rule set 2: applicant / メディア = タウンワーク ===
SELECT match_field, match_type, match_value, media_bucket, source_domain, priority
FROM dim.media_bucket_rule
WHERE source_domain='applicant' AND match_field='メディア' AND match_value='タウンワーク';

\echo === Rule set 3: misc match_values ===
SELECT match_field, match_type, match_value, media_bucket, source_domain, priority
FROM dim.media_bucket_rule
WHERE match_value LIKE 'ユメックス%' OR match_value='アルバイトNEXT' OR match_value='自社HP' OR match_value='IndeedPlus' OR match_value='採用ホームページ'
ORDER BY match_value, source_domain;

\echo === Classifications ===
SELECT media_bucket, media_major, media_middle
FROM dim.media_bucket_classification
WHERE media_bucket IN ('ジョブギア','Indeed（有料）','Indeed（無料）','Findin','ユメックスネット','その他','Indeed Plus','自社ホームページ','WEB（一括掲載）')
ORDER BY media_bucket;