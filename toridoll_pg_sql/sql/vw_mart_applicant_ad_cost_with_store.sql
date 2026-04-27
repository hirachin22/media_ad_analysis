DROP VIEW IF EXISTS vw_mart_applicant_ad_cost_with_store CASCADE;

CREATE VIEW vw_mart_applicant_ad_cost_with_store AS
WITH src AS (
	SELECT
		"年月"::date AS ym,
		COALESCE(NULLIF(TRIM("媒体くくり"), ''), '不明') AS media_bucket,
		COALESCE(NULLIF(TRIM(regexp_replace(COALESCE("店舗コード", ''), '\\.0$', '')), ''), 'UNKNOWN') AS store_code,
		COALESCE(NULLIF(TRIM("ステータス"), ''), '不明') AS status_raw,
		COALESCE(NULLIF(TRIM("性別"), ''), '未設定') AS gender_raw,
		COALESCE(NULLIF(TRIM("国籍"), ''), '不明') AS nation_raw,
		"年齢" AS age,
		COALESCE(NULLIF(TRIM("応募時年齢くくり"), ''), '不明') AS age_bucket,
		COALESCE(NULLIF(TRIM("職業"), ''), '不明') AS job_raw,
		NULLIF(TRIM("職業_元"), '') AS job_origin_raw,
		NULLIF(TRIM("現在の職業"), '') AS job_current_raw,
		COALESCE("応募数", 1) AS applicants,
		COALESCE("有効応募数", 0) AS effective_applicants,
		COALESCE("面接設定者数", 0) AS interview_set,
		COALESCE("面接実施者数", 0) AS interviewed,
		COALESCE("合格者数", 0) AS passed,
		COALESCE("採用者数", 0) AS hired
	FROM vw_mart_findin_cleaned
),
job_rule_applied AS (
	SELECT
		s.*,
		CASE
			WHEN COALESCE(NULLIF(TRIM(s.nation_raw), ''), '') = '海外'
				OR COALESCE(s.job_current_raw, '') LIKE '%留学生%'
				OR COALESCE(s.job_origin_raw, '') LIKE '%留学生%'
				OR COALESCE(s.job_raw, '') LIKE '%留学生%'
				THEN '外国人'
			ELSE COALESCE(mapped.job_bucket, s.job_raw, '不明')
		END AS job_bucket
	FROM src s
	LEFT JOIN LATERAL (
		SELECT r.job_bucket
		FROM dim.findin_job_bucket_rule r
		JOIN (
			VALUES
				('現在の職業', s.job_current_raw, 1),
				('職業_元', s.job_origin_raw, 2),
				('職業', s.job_raw, 3),
				('国籍', s.nation_raw, 4)
		) AS candidate(match_field, match_value, source_priority)
			ON candidate.match_field = r.match_field
		WHERE candidate.match_value IS NOT NULL
			AND r.is_active = TRUE
			AND s.ym >= r.valid_from
			AND (r.valid_to IS NULL OR s.ym <= r.valid_to)
			AND (
				(r.match_type = 'exact' AND candidate.match_value = r.match_value)
				OR (r.match_type = 'prefix' AND candidate.match_value LIKE r.match_value || '%')
				OR (r.match_type = 'contains' AND candidate.match_value LIKE '%' || r.match_value || '%')
				OR (r.match_type = 'regex' AND candidate.match_value ~ r.match_value)
			)
		ORDER BY
			candidate.source_priority,
			r.priority
		LIMIT 1
	) mapped ON TRUE
),
normalized AS (
	SELECT
		ym,
		media_bucket,
		store_code,
		CASE
			WHEN status_raw = 'WEB-ライブ面接' THEN 'WEB - ライブ面接'
			WHEN status_raw = 'WEB-録画面接' THEN 'WEB - 録画面接'
			ELSE status_raw
		END AS status,
		CASE
			WHEN gender_raw IN ('男性', '女性') THEN gender_raw
			ELSE '未設定'
		END AS gender,
		CASE
			WHEN nation_raw IN ('日本', '海外') THEN nation_raw
			ELSE '不明'
		END AS nation,
		age,
		age_bucket,
		CASE
			WHEN age IS NULL THEN '不明'
			WHEN age <= 17 THEN '高校生以下_17歳以下'
			WHEN age <= 22 THEN '学生_18歳から22歳'
			ELSE '-'
		END AS student_bucket,
		job_bucket,
		applicants,
		effective_applicants,
		interview_set,
		interviewed,
		passed,
		hired
	FROM job_rule_applied
),
applicant_store_normalized AS (
	SELECT
		n.*,
		COALESCE(mapped.canonical_store_code, n.store_code, 'UNKNOWN') AS unified_store_code
	FROM normalized n
	LEFT JOIN LATERAL (
		SELECT NULLIF(TRIM(skm.canonical_store_code), '') AS canonical_store_code
		FROM dim.store_key_map skm
		WHERE
			skm.source_domain = 'applicant'
			AND skm.is_active
			AND n.ym >= skm.valid_from
			AND (skm.valid_to IS NULL OR n.ym <= skm.valid_to)
			AND (
				NULLIF(TRIM(skm.source_store_code), '') = n.store_code
				OR NULLIF(TRIM(skm.source_store_name), '') = n.store_code
			)
		ORDER BY skm.valid_from DESC, skm.map_id DESC
		LIMIT 1
	) mapped ON TRUE
),
fi_agg AS (
	SELECT
		ym AS "年月",
		media_bucket AS "媒体くくり",
		unified_store_code AS "店舗コード",
		SUM(applicants)::integer AS "応募数",
		SUM(effective_applicants)::integer AS "有効応募数",
		SUM(interview_set)::integer AS "面接設定数",
		SUM(interviewed)::integer AS "面接数",
		SUM(passed)::integer AS "合格数",
		SUM(hired)::integer AS "採用数",
		SUM(CASE WHEN status = 'WEB - ライブ面接' THEN 1 ELSE 0 END)::integer AS "ステータス_WEB - ライブ面接",
		SUM(CASE WHEN status = 'WEB - 録画面接' THEN 1 ELSE 0 END)::integer AS "ステータス_WEB - 録画面接",
		SUM(CASE WHEN status = '【対応完了】問合せ' THEN 1 ELSE 0 END)::integer AS "ステータス_【対応完了】問合せ",
		SUM(CASE WHEN status = '【店舗対応】オリエンテーション' THEN 1 ELSE 0 END)::integer AS "ステータス_【店舗対応】オリエンテーション",
		SUM(CASE WHEN status = '【店舗対応】合否連絡' THEN 1 ELSE 0 END)::integer AS "ステータス_【店舗対応】合否連絡",
		SUM(CASE WHEN status = '【店舗対応】採用書類作成' THEN 1 ELSE 0 END)::integer AS "ステータス_【店舗対応】採用書類作成",
		SUM(CASE WHEN status = '【店舗対応】録画面接確認' THEN 1 ELSE 0 END)::integer AS "ステータス_【店舗対応】録画面接確認",
		SUM(CASE WHEN status = '【店舗対応】面接' THEN 1 ELSE 0 END)::integer AS "ステータス_【店舗対応】面接",
		SUM(CASE WHEN status = '【店舗対応】面接日案内' THEN 1 ELSE 0 END)::integer AS "ステータス_【店舗対応】面接日案内",
		SUM(CASE WHEN status = 'キャンセル' THEN 1 ELSE 0 END)::integer AS "ステータス_キャンセル",
		SUM(CASE WHEN status = 'センター受付せず' THEN 1 ELSE 0 END)::integer AS "ステータス_センター受付せず",
		SUM(CASE WHEN status = 'センター対応中' THEN 1 ELSE 0 END)::integer AS "ステータス_センター対応中",
		SUM(CASE WHEN status = 'チャット・面接日案内' THEN 1 ELSE 0 END)::integer AS "ステータス_チャット・面接日案内",
		SUM(CASE WHEN status = 'チャット対応中' THEN 1 ELSE 0 END)::integer AS "ステータス_チャット対応中",
		SUM(CASE WHEN status = '不合格' THEN 1 ELSE 0 END)::integer AS "ステータス_不合格",
		SUM(CASE WHEN status = '不合格※以降面接設定不可' THEN 1 ELSE 0 END)::integer AS "ステータス_不合格※以降面接設定不可",
		SUM(CASE WHEN status = '不明' THEN 1 ELSE 0 END)::integer AS "ステータス_不明",
		SUM(CASE WHEN status = '保留' THEN 1 ELSE 0 END)::integer AS "ステータス_保留",
		SUM(CASE WHEN status = '入社（従業員番号入力済）' THEN 1 ELSE 0 END)::integer AS "ステータス_入社（従業員番号入力済）",
		SUM(CASE WHEN status = '内定' THEN 1 ELSE 0 END)::integer AS "ステータス_内定",
		SUM(CASE WHEN status = '合格辞退' THEN 1 ELSE 0 END)::integer AS "ステータス_合格辞退",
		SUM(CASE WHEN status = '対応中' THEN 1 ELSE 0 END)::integer AS "ステータス_対応中",
		SUM(CASE WHEN status = '採用以外の案件' THEN 1 ELSE 0 END)::integer AS "ステータス_採用以外の案件",
		SUM(CASE WHEN status = '日程調整済み' THEN 1 ELSE 0 END)::integer AS "ステータス_日程調整済み",
		SUM(CASE WHEN status = '未対応' THEN 1 ELSE 0 END)::integer AS "ステータス_未対応",
		SUM(CASE WHEN status = '本部対応案件' THEN 1 ELSE 0 END)::integer AS "ステータス_本部対応案件",
		SUM(CASE WHEN status = '要連絡 ※相手へ' THEN 1 ELSE 0 END)::integer AS "ステータス_要連絡 ※相手へ",
		SUM(CASE WHEN status = '辞退' THEN 1 ELSE 0 END)::integer AS "ステータス_辞退",
		SUM(CASE WHEN status = '送信済み（未開封）' THEN 1 ELSE 0 END)::integer AS "ステータス_送信済み（未開封）",
		SUM(CASE WHEN status = '送信済み（開封）' THEN 1 ELSE 0 END)::integer AS "ステータス_送信済み（開封）",
		SUM(CASE WHEN status = '連絡待ち ※相手から' THEN 1 ELSE 0 END)::integer AS "ステータス_連絡待ち ※相手から",
		SUM(CASE WHEN status = '録画面接アップロード完了' THEN 1 ELSE 0 END)::integer AS "ステータス_録画面接アップロード完了",
		SUM(CASE WHEN status = '雇用契約条件入力済み' THEN 1 ELSE 0 END)::integer AS "ステータス_雇用契約条件入力済み",
		SUM(CASE WHEN status = '面接前辞退（来ず）' THEN 1 ELSE 0 END)::integer AS "ステータス_面接前辞退（来ず）",
		SUM(CASE WHEN gender = '女性' THEN 1 ELSE 0 END)::integer AS "性別_女性",
		SUM(CASE WHEN gender = '未設定' THEN 1 ELSE 0 END)::integer AS "性別_未設定",
		SUM(CASE WHEN gender = '男性' THEN 1 ELSE 0 END)::integer AS "性別_男性",
		SUM(CASE WHEN nation = '不明' THEN 1 ELSE 0 END)::integer AS "国籍_不明",
		SUM(CASE WHEN nation = '日本' THEN 1 ELSE 0 END)::integer AS "国籍_日本",
		SUM(CASE WHEN nation = '海外' THEN 1 ELSE 0 END)::integer AS "国籍_海外",
		SUM(CASE WHEN age_bucket = '18歳未満' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_18歳未満",
		SUM(CASE WHEN age_bucket = '18～29歳' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_18～29歳",
		SUM(CASE WHEN age_bucket = '30～39歳' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_30～39歳",
		SUM(CASE WHEN age_bucket = '40～49歳' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_40～49歳",
		SUM(CASE WHEN age_bucket = '50～65歳' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_50～65歳",
		SUM(CASE WHEN age_bucket = '66歳以上' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_66歳以上",
		SUM(CASE WHEN age_bucket = '不明' THEN 1 ELSE 0 END)::integer AS "応募時年齢くくり_不明",
		SUM(CASE WHEN student_bucket = '不明' THEN 1 ELSE 0 END)::integer AS "学生チェック_不明",
		SUM(CASE WHEN student_bucket = '学生_18歳から22歳' THEN 1 ELSE 0 END)::integer AS "学生チェック_学生_18歳から22歳",
		SUM(CASE WHEN student_bucket = '高校生以下_17歳以下' THEN 1 ELSE 0 END)::integer AS "学生チェック_高校生以下_17歳以下",
		SUM(
			CASE
				WHEN job_bucket NOT IN ('フリーター', '不明', '主婦', '会社員', '外国人', '学生', '社員') THEN 1
				ELSE 0
			END
		)::integer AS "職業_その他",
		SUM(CASE WHEN job_bucket = 'フリーター' THEN 1 ELSE 0 END)::integer AS "職業_フリーター",
		SUM(CASE WHEN job_bucket = '不明' THEN 1 ELSE 0 END)::integer AS "職業_不明",
		SUM(CASE WHEN job_bucket = '主婦' THEN 1 ELSE 0 END)::integer AS "職業_主婦",
		SUM(CASE WHEN job_bucket = '会社員' THEN 1 ELSE 0 END)::integer AS "職業_会社員",
		SUM(CASE WHEN job_bucket = '外国人' THEN 1 ELSE 0 END)::integer AS "職業_外国人",
		SUM(CASE WHEN job_bucket = '学生' THEN 1 ELSE 0 END)::integer AS "職業_学生",
		SUM(CASE WHEN job_bucket = '社員' THEN 1 ELSE 0 END)::integer AS "職業_社員"
	FROM applicant_store_normalized
	GROUP BY
		ym,
		media_bucket,
		unified_store_code
),
media_classification AS (
	SELECT DISTINCT ON (mc.media_bucket)
		mc.media_bucket,
		COALESCE(NULLIF(mc.media_major, ''), '不明') AS media_major,
		COALESCE(NULLIF(mc.media_middle, ''), '不明') AS media_middle
	FROM dim.media_bucket_classification mc
	WHERE
		mc.is_active
		AND CURRENT_DATE >= mc.valid_from
		AND (mc.valid_to IS NULL OR CURRENT_DATE <= mc.valid_to)
	ORDER BY mc.media_bucket, mc.priority, mc.classification_id
),
bi_agg AS (
	SELECT
		c.ym::date AS "年月",
		COALESCE(NULLIF(TRIM(c.media_bucket), ''), '不明') AS "媒体くくり",
		COALESCE(
			NULLIF(
				TRIM(
					regexp_replace(
						COALESCE(c.canonical_store_code, c.source_store_code, ''),
						'\\.0$',
						''
					)
				),
				''
			),
			'UNKNOWN'
		) AS "店舗コード",
		SUM(c.ad_cost)::numeric(14, 2) AS "求人費"
	FROM stg.ad_cost_bucketed c
	GROUP BY
		c.ym,
		COALESCE(NULLIF(TRIM(c.media_bucket), ''), '不明'),
		COALESCE(
			NULLIF(
				TRIM(
					regexp_replace(
						COALESCE(c.canonical_store_code, c.source_store_code, ''),
						'\\.0$',
						''
					)
				),
				''
			),
			'UNKNOWN'
		)
),
ar AS (
	SELECT
		COALESCE(f."年月", b."年月") AS "年月",
		COALESCE(f."媒体くくり", b."媒体くくり") AS "媒体くくり",
		f."店舗コード" AS "応募側店舗コード",
		b."店舗コード" AS "費用側店舗コード",
		COALESCE(f."店舗コード", b."店舗コード") AS "店舗コード",
		COALESCE(b."求人費", 0::numeric(14, 2)) AS "求人費",
		COALESCE(f."応募数", 0)::integer AS "応募数",
		COALESCE(f."有効応募数", 0)::integer AS "有効応募数",
		COALESCE(f."面接設定数", 0)::integer AS "面接設定数",
		COALESCE(f."面接数", 0)::integer AS "面接数",
		COALESCE(f."合格数", 0)::integer AS "合格数",
		COALESCE(f."採用数", 0)::integer AS "採用数",
		COALESCE(f."ステータス_WEB - ライブ面接", 0)::integer AS "ステータス_WEB - ライブ面接",
		COALESCE(f."ステータス_WEB - 録画面接", 0)::integer AS "ステータス_WEB - 録画面接",
		COALESCE(f."ステータス_【対応完了】問合せ", 0)::integer AS "ステータス_【対応完了】問合せ",
		COALESCE(f."ステータス_【店舗対応】オリエンテーション", 0)::integer AS "ステータス_【店舗対応】オリエンテーション",
		COALESCE(f."ステータス_【店舗対応】合否連絡", 0)::integer AS "ステータス_【店舗対応】合否連絡",
		COALESCE(f."ステータス_【店舗対応】採用書類作成", 0)::integer AS "ステータス_【店舗対応】採用書類作成",
		COALESCE(f."ステータス_【店舗対応】録画面接確認", 0)::integer AS "ステータス_【店舗対応】録画面接確認",
		COALESCE(f."ステータス_【店舗対応】面接", 0)::integer AS "ステータス_【店舗対応】面接",
		COALESCE(f."ステータス_【店舗対応】面接日案内", 0)::integer AS "ステータス_【店舗対応】面接日案内",
		COALESCE(f."ステータス_キャンセル", 0)::integer AS "ステータス_キャンセル",
		COALESCE(f."ステータス_センター受付せず", 0)::integer AS "ステータス_センター受付せず",
		COALESCE(f."ステータス_センター対応中", 0)::integer AS "ステータス_センター対応中",
		COALESCE(f."ステータス_チャット・面接日案内", 0)::integer AS "ステータス_チャット・面接日案内",
		COALESCE(f."ステータス_チャット対応中", 0)::integer AS "ステータス_チャット対応中",
		COALESCE(f."ステータス_不合格", 0)::integer AS "ステータス_不合格",
		COALESCE(f."ステータス_不合格※以降面接設定不可", 0)::integer AS "ステータス_不合格※以降面接設定不可",
		COALESCE(f."ステータス_不明", 0)::integer AS "ステータス_不明",
		COALESCE(f."ステータス_保留", 0)::integer AS "ステータス_保留",
		COALESCE(f."ステータス_入社（従業員番号入力済）", 0)::integer AS "ステータス_入社（従業員番号入力済）",
		COALESCE(f."ステータス_内定", 0)::integer AS "ステータス_内定",
		COALESCE(f."ステータス_合格辞退", 0)::integer AS "ステータス_合格辞退",
		COALESCE(f."ステータス_対応中", 0)::integer AS "ステータス_対応中",
		COALESCE(f."ステータス_採用以外の案件", 0)::integer AS "ステータス_採用以外の案件",
		COALESCE(f."ステータス_日程調整済み", 0)::integer AS "ステータス_日程調整済み",
		COALESCE(f."ステータス_未対応", 0)::integer AS "ステータス_未対応",
		COALESCE(f."ステータス_本部対応案件", 0)::integer AS "ステータス_本部対応案件",
		COALESCE(f."ステータス_要連絡 ※相手へ", 0)::integer AS "ステータス_要連絡 ※相手へ",
		COALESCE(f."ステータス_辞退", 0)::integer AS "ステータス_辞退",
		COALESCE(f."ステータス_送信済み（未開封）", 0)::integer AS "ステータス_送信済み（未開封）",
		COALESCE(f."ステータス_送信済み（開封）", 0)::integer AS "ステータス_送信済み（開封）",
		COALESCE(f."ステータス_連絡待ち ※相手から", 0)::integer AS "ステータス_連絡待ち ※相手から",
		COALESCE(f."ステータス_録画面接アップロード完了", 0)::integer AS "ステータス_録画面接アップロード完了",
		COALESCE(f."ステータス_雇用契約条件入力済み", 0)::integer AS "ステータス_雇用契約条件入力済み",
		COALESCE(f."ステータス_面接前辞退（来ず）", 0)::integer AS "ステータス_面接前辞退（来ず）",
		COALESCE(f."性別_女性", 0)::integer AS "性別_女性",
		COALESCE(f."性別_未設定", 0)::integer AS "性別_未設定",
		COALESCE(f."性別_男性", 0)::integer AS "性別_男性",
		COALESCE(f."国籍_不明", 0)::integer AS "国籍_不明",
		COALESCE(f."国籍_日本", 0)::integer AS "国籍_日本",
		COALESCE(f."国籍_海外", 0)::integer AS "国籍_海外",
		COALESCE(f."応募時年齢くくり_18歳未満", 0)::integer AS "応募時年齢くくり_18歳未満",
		COALESCE(f."応募時年齢くくり_18～29歳", 0)::integer AS "応募時年齢くくり_18～29歳",
		COALESCE(f."応募時年齢くくり_30～39歳", 0)::integer AS "応募時年齢くくり_30～39歳",
		COALESCE(f."応募時年齢くくり_40～49歳", 0)::integer AS "応募時年齢くくり_40～49歳",
		COALESCE(f."応募時年齢くくり_50～65歳", 0)::integer AS "応募時年齢くくり_50～65歳",
		COALESCE(f."応募時年齢くくり_66歳以上", 0)::integer AS "応募時年齢くくり_66歳以上",
		COALESCE(f."応募時年齢くくり_不明", 0)::integer AS "応募時年齢くくり_不明",
		COALESCE(f."学生チェック_不明", 0)::integer AS "学生チェック_不明",
		COALESCE(f."学生チェック_学生_18歳から22歳", 0)::integer AS "学生チェック_学生_18歳から22歳",
		COALESCE(f."学生チェック_高校生以下_17歳以下", 0)::integer AS "学生チェック_高校生以下_17歳以下",
		COALESCE(f."職業_その他", 0)::integer AS "職業_その他",
		COALESCE(f."職業_フリーター", 0)::integer AS "職業_フリーター",
		COALESCE(f."職業_不明", 0)::integer AS "職業_不明",
		COALESCE(f."職業_主婦", 0)::integer AS "職業_主婦",
		COALESCE(f."職業_会社員", 0)::integer AS "職業_会社員",
		COALESCE(f."職業_外国人", 0)::integer AS "職業_外国人",
		COALESCE(f."職業_学生", 0)::integer AS "職業_学生",
		COALESCE(f."職業_社員", 0)::integer AS "職業_社員"
	FROM fi_agg f
	FULL OUTER JOIN bi_agg b
		ON f."年月" = b."年月"
		AND f."媒体くくり" = b."媒体くくり"
		AND f."店舗コード" = b."店舗コード"
)
SELECT
	ar."年月",
	COALESCE(NULLIF(TRIM(mc.media_major), ''), '不明') AS "媒体（大分類）",
	COALESCE(NULLIF(TRIM(mc.media_middle), ''), '不明') AS "媒体（中分類）",
	ar."媒体くくり",
	ar."応募側店舗コード",
	ar."費用側店舗コード",
	ar."店舗コード",
	ar."求人費",
	ar."応募数",
	ar."有効応募数",
	ar."面接設定数",
	ar."面接数",
	ar."合格数",
	ar."採用数",
	ar."ステータス_WEB - ライブ面接",
	ar."ステータス_WEB - 録画面接",
	ar."ステータス_【対応完了】問合せ",
	ar."ステータス_【店舗対応】オリエンテーション",
	ar."ステータス_【店舗対応】合否連絡",
	ar."ステータス_【店舗対応】採用書類作成",
	ar."ステータス_【店舗対応】録画面接確認",
	ar."ステータス_【店舗対応】面接",
	ar."ステータス_【店舗対応】面接日案内",
	ar."ステータス_キャンセル",
	ar."ステータス_センター受付せず",
	ar."ステータス_センター対応中",
	ar."ステータス_チャット・面接日案内",
	ar."ステータス_チャット対応中",
	ar."ステータス_不合格",
	ar."ステータス_不合格※以降面接設定不可",
	ar."ステータス_不明",
	ar."ステータス_保留",
	ar."ステータス_入社（従業員番号入力済）",
	ar."ステータス_内定",
	ar."ステータス_合格辞退",
	ar."ステータス_対応中",
	ar."ステータス_採用以外の案件",
	ar."ステータス_日程調整済み",
	ar."ステータス_未対応",
	ar."ステータス_本部対応案件",
	ar."ステータス_要連絡 ※相手へ",
	ar."ステータス_辞退",
	ar."ステータス_送信済み（未開封）",
	ar."ステータス_送信済み（開封）",
	ar."ステータス_連絡待ち ※相手から",
	ar."ステータス_録画面接アップロード完了",
	ar."ステータス_雇用契約条件入力済み",
	ar."ステータス_面接前辞退（来ず）",
	ar."性別_女性",
	ar."性別_未設定",
	ar."性別_男性",
	ar."国籍_不明",
	ar."国籍_日本",
	ar."国籍_海外",
	ar."応募時年齢くくり_18歳未満",
	ar."応募時年齢くくり_18～29歳",
	ar."応募時年齢くくり_30～39歳",
	ar."応募時年齢くくり_40～49歳",
	ar."応募時年齢くくり_50～65歳",
	ar."応募時年齢くくり_66歳以上",
	ar."応募時年齢くくり_不明",
	ar."学生チェック_不明",
	ar."学生チェック_学生_18歳から22歳",
	ar."学生チェック_高校生以下_17歳以下",
	ar."職業_その他",
	ar."職業_フリーター",
	ar."職業_不明",
	ar."職業_主婦",
	ar."職業_会社員",
	ar."職業_外国人",
	ar."職業_学生",
	ar."職業_社員",
	st."店舗名称",
	st."店舗カナ名称",
	st."店舗略称名称",
	st."都道府県コード_名称",
	st."郵便番号",
	st."住所1",
	st."所在地1",
	st."所在地2",
	st."所在地3",
	st."席数",
	st."プレオープン日",
	st."開店日",
	st."閉店日",
	st."屋号コード_名称",
	st."屋号詳細",
	st."屋号詳細_名称",
	st."立地コード",
	st."立地コード_名称",
	st."出店年度",
	st."立地詳細コード_名称",
	st."駐車台数",
	st."事業部コード_名称",
	st."会社名",
	st."事業部長従業員コード_名称",
	st."CMGR従業員コード_名称",
	st."MGR従業員コード_名称",
	st."店長従業員コード_名称",
	st."課名",
	st."課略名",
	st."組織エリア名",
	st."組織エリア略名",
	st."最寄駅1",
	st."最寄駅2",
	st."GoogleMap緯度",
	st."GoogleMap経度",
	st."出店中止日",
	st."HP掲載フラグ",
	st."HP掲載フラグ_名称",
	st."HP掲載情報備考欄",
	st."HP掲載営業時間備考欄",
	st."店舗ステータス",
	st."店舗ステータス_名称",
	st."屋号名",
	st."屋号詳細名",
	st."都道府県名",
	st."営業部名",
	st."営業部長氏名",
	st."CMGR氏名",
	st."MGR氏名",
	st."店長氏名",
	st."JMGR区分",
	st."住所",
	st."立地名",
	st."立地詳細名",
	st."緯度",
	st."経度"
FROM ar
LEFT JOIN media_classification mc
	ON mc.media_bucket = COALESCE(NULLIF(TRIM(ar."媒体くくり"), ''), '不明')
LEFT JOIN dim.store st ON ar."店舗コード" = st."CSM店舗コード"
WHERE
	ar."店舗コード" !~~* '%A%'::text
	AND ar."店舗コード" !~~* '%D%'::text
	AND ar."店舗コード" !~~* '%H%'::text;
