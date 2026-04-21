WITH src AS (
    SELECT
        f."職業",
        f."媒体（中分類）",
        f."媒体（大分類）",
        f."媒体くくり",
        f."応募者ID",
        f."店舗コード",
        f."店舗",
        f."性別",
        f."応募時年齢",
        f."応募日時",
        f."国籍",
        f."職業_元",
        f."現在の職業",
        f."メディア",
        f."メディア備考",
        f."メディア元名",
        f."ステータス",
        f."サブステータス",
        f."重複",
        f."面接開始日時",
        f."面接終了日時",
        f."面接設定日時",
        f."ステータス更新日時",
        f."メモ",
        f."店舗へ共有事項",
        f."チャットボット開封日時",
        f."クロールサイト",
        f."電話番号",
        f."社員番号",
        regexp_replace(f."媒体くくり", '[[:space:]　]+'::text, ''::text, 'g'::text) AS mk_norm
    FROM findin f
)
SELECT
    "年月",
    "媒体（大分類）",
    "媒体（中分類）",
    "媒体くくり",
    "メディア",
    "メディア備考",
    "メディア元名",
    "店舗コード",
    "重複",
    CASE
        WHEN "性別" = '男性'::text THEN '男性'::text
        WHEN "性別" = '女性'::text THEN '女性'::text
        ELSE '不明'::text
    END AS "性別",
    CASE
        WHEN TRIM(BOTH FROM "職業") IS NULL OR TRIM(BOTH FROM "職業") = 'nan'::text OR TRIM(BOTH FROM "職業") = ''::text THEN '不明'::text
        ELSE TRIM(BOTH FROM "職業")
    END AS "職業",
    CASE
        WHEN TRIM(BOTH FROM "職業_元") IS NULL OR TRIM(BOTH FROM "職業_元") = 'nan'::text OR TRIM(BOTH FROM "職業_元") = ''::text THEN '不明'::text
        ELSE TRIM(BOTH FROM "職業_元")
    END AS "職業_元",
    CASE
        WHEN TRIM(BOTH FROM "現在の職業") IS NULL OR TRIM(BOTH FROM "現在の職業") = 'nan'::text OR TRIM(BOTH FROM "現在の職業") = ''::text THEN '不明'::text
        ELSE TRIM(BOTH FROM "現在の職業")
    END AS "現在の職業",
    CASE
        WHEN TRIM(BOTH FROM "国籍") IS NULL OR TRIM(BOTH FROM "国籍") = 'nan'::text OR TRIM(BOTH FROM "国籍") = ''::text THEN '不明'::text
        ELSE TRIM(BOTH FROM "国籍")
    END AS "国籍",
    "ステータス",
    CASE
        WHEN "重複" = '○'::text THEN 1
        ELSE 0
    END AS "重複フラグ",
    "年齢",
    CASE
        WHEN "年齢" IS NULL THEN '不明'::text
        WHEN "年齢" < 18 THEN '18歳未満'::text
        WHEN "年齢" >= 18 AND "年齢" <= 29 THEN '18～29歳'::text
        WHEN "年齢" >= 30 AND "年齢" <= 39 THEN '30～39歳'::text
        WHEN "年齢" >= 40 AND "年齢" <= 49 THEN '40～49歳'::text
        WHEN "年齢" >= 50 AND "年齢" <= 65 THEN '50～65歳'::text
        WHEN "年齢" >= 66 THEN '66歳以上'::text
        ELSE '不明'::text
    END AS "応募時年齢くくり",
    CASE
        WHEN "社員番号" IS NULL THEN 0
        ELSE 1
    END AS "社員番号あり",
    1 AS "応募数",
    CASE
        WHEN "ステータス" = ANY (
            ARRAY[
                '【店舗対応】面接日案内'::text,
                '面接前辞退（来ず）'::text,
                '【店舗対応】録画面接確認'::text,
                'WEB-ライブ面接'::text,
                '【店舗対応】面接'::text,
                '【店舗対応】合否連絡'::text,
                '合格辞退'::text,
                '不合格'::text,
                '雇用契約条件入力済み'::text,
                '【店舗対応】オリエンテーション'::text,
                '【店舗対応】採用書類作成'::text,
                '入社（従業員番号入力済）'::text,
                'キャンセル'::text,
                'WEB-録画面接'::text,
                '録画面接アップロード完了'::text,
                '不合格※以降面接設定不可'::text,
                '＜人事確認＞雇用条件'::text,
                '＜人事確認＞連携エラー'::text
            ]
        ) THEN 1
        ELSE 0
    END AS "有効応募数",
    CASE
        WHEN "ステータス" = ANY (
            ARRAY[
                '面接前辞退（来ず）'::text,
                '【店舗対応】録画面接確認'::text,
                'WEB-ライブ面接'::text,
                '【店舗対応】面接'::text,
                '【店舗対応】合否連絡'::text,
                '合格辞退'::text,
                '不合格'::text,
                '雇用契約条件入力済み'::text,
                '【店舗対応】オリエンテーション'::text,
                '【店舗対応】採用書類作成'::text,
                '入社（従業員番号入力済）'::text,
                '録画面接アップロード完了'::text,
                '不合格※以降面接設定不可'::text,
                '＜人事確認＞雇用条件'::text,
                '＜人事確認＞連携エラー'::text
            ]
        ) THEN 1
        ELSE 0
    END AS "面接設定者数",
    CASE
        WHEN "ステータス" = ANY (
            ARRAY[
                '【店舗対応】録画面接確認'::text,
                '【店舗対応】合否連絡'::text,
                '合格辞退'::text,
                '不合格'::text,
                '雇用契約条件入力済み'::text,
                '【店舗対応】オリエンテーション'::text,
                '【店舗対応】採用書類作成'::text,
                '入社（従業員番号入力済）'::text,
                '録画面接アップロード完了'::text,
                '不合格※以降面接設定不可'::text,
                '＜人事確認＞雇用条件'::text,
                '＜人事確認＞連携エラー'::text
            ]
        ) THEN 1
        ELSE 0
    END AS "面接実施者数",
    CASE
        WHEN "ステータス" = ANY (
            ARRAY[
                '合格辞退'::text,
                '雇用契約条件入力済み'::text,
                '【店舗対応】オリエンテーション'::text,
                '【店舗対応】採用書類作成'::text,
                '入社（従業員番号入力済）'::text,
                '＜人事確認＞雇用条件'::text,
                '＜人事確認＞連携エラー'::text
            ]
        ) THEN 1
        ELSE 0
    END AS "合格者数",
    CASE
        WHEN "ステータス" = '入社（従業員番号入力済）'::text THEN 1
        ELSE 0
    END AS "採用者数"
FROM (
    SELECT
        date_trunc('month'::text, s."応募日時"::timestamp without time zone)::date AS "年月",
        CASE
            WHEN s.mk_norm LIKE 'ユメックス%'::text THEN 'WEB（一括掲載）'::text
            WHEN s.mk_norm = 'アルバイトNEXT'::text THEN 'その他'::text
            WHEN s."メディア元名" = ANY (
                ARRAY[
                    'スタンバイ（有料）'::text,
                    'スタンバイ（無料）'::text,
                    '求人ボックス（無料）'::text,
                    '求人ボックス（有料）'::text,
                    'Indeed（有料）'::text,
                    'Indeed（無料）'::text
                ]
            ) THEN '自社ホームページ'::text
            WHEN s."媒体（中分類）" = 'Indeed Plus'::text OR s."媒体（中分類）" = '自社ホームページ'::text THEN '自社ホームページ'::text
            WHEN s."メディア" = 'タウンワーク'::text THEN '自社ホームページ'::text
            WHEN s."メディア元名" = '採用ホームページ'::text THEN '自社ホームページ'::text
            ELSE s."媒体（大分類）"
        END AS "媒体（大分類）",
        CASE
            WHEN s.mk_norm LIKE 'ユメックス%'::text THEN 'ユメックスネット'::text
            WHEN s.mk_norm = 'アルバイトNEXT'::text THEN 'その他'::text
            WHEN s."メディア元名" = '採用ホームページ'::text THEN '自社ホームページ'::text
            WHEN s."メディア元名" = ANY (ARRAY['Indeed（有料）'::text, 'Indeed（無料）'::text]) THEN 'Indeed Plus'::text
            WHEN s."メディア元名" = ANY (
                ARRAY[
                    'スタンバイ（有料）'::text,
                    'スタンバイ（無料）'::text,
                    '求人ボックス（無料）'::text,
                    '求人ボックス（有料）'::text
                ]
            ) THEN '自社ホームページ'::text
            WHEN s."メディア" = 'タウンワーク'::text THEN 'Indeed Plus'::text
            ELSE s."媒体（中分類）"
        END AS "媒体（中分類）",
        CASE
            WHEN s."メディア元名" = '採用ホームページ'::text THEN 'ジョブギア'::text
            WHEN s."媒体くくり" = '自社HP'::text THEN 'ジョブギア'::text
            WHEN s."メディア元名" = 'Indeed（有料）'::text THEN 'Indeed（有料）'::text
            WHEN s."メディア元名" = 'Indeed（無料）'::text THEN 'Indeed（無料）'::text
            WHEN s."媒体くくり" = 'IndeedPlus'::text THEN 'Indeed（有料）'::text
            WHEN s."メディア" = 'タウンワーク'::text THEN 'Indeed（有料）'::text
            WHEN s."メディア元名" = ANY (
                ARRAY[
                    'スタンバイ（有料）'::text,
                    'スタンバイ（無料）'::text,
                    '求人ボックス（無料）'::text,
                    '求人ボックス（有料）'::text
                ]
            ) THEN 'Findin'::text
            ELSE s."媒体くくり"
        END AS "媒体くくり",
        s."応募者ID",
        s."店舗コード",
        s."店舗",
        s."性別",
        s."応募時年齢",
        s."応募日時",
        s."職業",
        s."国籍",
        s."職業_元",
        s."現在の職業",
        s."メディア",
        s."メディア備考",
        s."メディア元名",
        s."ステータス",
        s."サブステータス",
        s."重複",
        s."面接開始日時",
        s."面接終了日時",
        s."面接設定日時",
        s."ステータス更新日時",
        s."メモ",
        s."店舗へ共有事項",
        s."チャットボット開封日時",
        s."クロールサイト",
        s."電話番号",
        s."社員番号",
        regexp_replace(
            translate(s."応募時年齢", '０１２３４５６７８９'::text, '0123456789'::text),
            '[^0-9]'::text,
            ''::text,
            'g'::text
        ) AS age_str,
        NULLIF(
            regexp_replace(
                translate(s."応募時年齢", '０１２３４５６７８９'::text, '0123456789'::text),
                '[^0-9]'::text,
                ''::text,
                'g'::text
            ),
            ''::text
        )::integer AS "年齢"
    FROM src s
) t
WHERE
    "店舗コード" !~~* '%A%'::text
    AND "店舗コード" !~~* '%D%'::text
    AND "店舗コード" !~~* '%H%'::text;
