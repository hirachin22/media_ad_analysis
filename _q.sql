SELECT match_field, match_value, media_bucket, priority FROM dim.media_bucket_rule
WHERE source_domain='applicant' AND match_field IN ('メディア元名','メディア')
  AND match_value IN ('Indeed（無料）','スタンバイ（無料）','スタンバイ（有料）','求人ボックス（無料）','求人ボックス（有料）','採用ホームページ','ユメックス','タウンワーク','Indeed（有料）')
ORDER BY match_field, match_value;