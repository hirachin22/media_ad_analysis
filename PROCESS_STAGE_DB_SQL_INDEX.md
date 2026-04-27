# 応募者・掲載費用・在籍目標 データ工程一覧（現行版）

この文書は、現行実装で使っているスキーマ別オブジェクトと raw データ加工内容を、運用者向けに一覧化したものです。

更新日: 2026-04-27

## 1. スキーマ別 DB オブジェクト一覧

| スキーマ | オブジェクト | 種別 | 主用途 | 主な作成/更新処理 |
|---|---|---|---|---|
| raw | applicant_raw | table | 応募者生データの保持 | create_raw_tables.sql / run_pipeline.py / gui_app.py |
| raw | ad_cost_raw | table | 掲載費用生データの保持 | create_raw_tables.sql / run_jom_cost_pipeline.py / dropbox_ingest.py |
| raw | zaiseki_target_raw | table | 在籍目標データの保持（店舗CD+年月） | run_zaiseki_pipeline.py（必要時に自動作成） |
| dim | media_bucket_rule | table | 媒体くくり判定ルール（応募/費用） | create_bucketed_mart_tables.sql / refresh_master_tables.py |
| dim | media_bucket_classification | table | 媒体くくり -> 媒体大分類/中分類 | create_bucketed_mart_tables.sql / refresh_master_tables.py |
| dim | findin_job_bucket_rule | table | 応募者職業くくり判定 | create_bucketed_mart_tables.sql / refresh_master_tables.py |
| dim | store_key_map | table | 店舗コード/名称の正規化マップ | create_bucketed_mart_tables.sql / refresh_master_tables.py |
| dim | store | table | 店舗マスタ（最終ビュー結合用） | refresh_master_tables.py（必要時に自動作成/列追加） |
| stg | applicant_bucketed | table | 応募者の月次集計前中間データ | create_bucketed_mart_tables.sql / refresh_bucketed_mart.sql |
| stg | ad_cost_bucketed | table | 掲載費用の月次集計前中間データ | create_bucketed_mart_tables.sql / refresh_bucketed_mart.sql |
| stg | v_applicant_masked | view | 応募者マスク済みビュー | create_applicant_masking_layer.sql |
| stg | v_applicant_with_applicant_id | view | 応募者IDのみ復元した業務ビュー | create_applicant_masking_layer.sql |
| stg | findin_legacy | table | GUI用の任意クリーニング取込先 | gui_app.py（設定値 FINDIN_CLEAN_TABLE） |
| secure | applicant_pii_map | table | 応募者PIIのhash/encrypt対応表 | create_applicant_masking_layer.sql / refresh_applicant_pii_map |
| secure | v_applicant_restore | view | 権限者向けPII復元ビュー | create_applicant_masking_layer.sql |
| mart | applicant_monthly | table | 応募者月次集計 | create_bucketed_mart_tables.sql / refresh_bucketed_mart.sql |
| mart | ad_cost_monthly | table | 掲載費用月次集計 | create_bucketed_mart_tables.sql / refresh_bucketed_mart.sql |
| mart | applicant_ad_cost_monthly | table | 応募者×掲載費用の最終月次結合 | create_bucketed_mart_tables.sql / refresh_bucketed_mart.sql |
| public | vw_mart_findin_cleaned | view | 応募者の明細整形ビュー | vw_mart_findin_cleaned.sql |
| mart_work | vw_mart_applicant_step4_enriched | view | 応募者属性を追加整形した中間ビュー | vw_mart_applicant_step4_enriched.sql |
| mart_work | vw_mart_applicant_step5_monthly_bucket | view | 応募者の月次×媒体くくり集計の中間ビュー | vw_mart_applicant_step5_monthly_bucket.sql |
| mart_work | vw_mart_ad_cost_step2_normalized | view | 掲載費用の明細正規化の中間ビュー | vw_mart_ad_cost_step2_normalized.sql |
| mart_work | vw_mart_ad_cost_step3_monthly_bucket | view | 掲載費用の月次×媒体くくり集計の中間ビュー | vw_mart_ad_cost_step3_monthly_bucket.sql |
| public | vw_mart_applicant_ad_cost_with_store | view | 最終統合 + 店舗マスタ付与ビュー | vw_mart_applicant_ad_cost_with_store.sql |
| public | vw_mart_applicant_ad_cost_with_store_group_by | view | 最終統合の媒体くくり集計ビュー | vw_mart_applicant_ad_cost_with_store_group_by.sql |

## 2. raw データ加工一覧

### 2.1 raw 取込時（Python ETL）

| raw テーブル | 主入力 | 同期キー | 主な加工内容 | 実装 |
|---|---|---|---|---|
| raw.applicant_raw | Findin CSV（Selenium/手動選択） | 応募者ID + 応募者NO | 文字コードフォールバック読込、列名正規化、列別名補正、監査列追加（_source_file/_ingested_at/_run_id）、キー同期（更新/追記/削除） | db_loader.py load_raw_csv_file |
| raw.ad_cost_raw | JOM費用 CSV/Excel、Dropbox CSV | 申請番号 + 店舗コード | CSV/Excel自動判定読込、列名正規化、trim、列別名統合（CSM店舗コード系・媒体くくり系）、監査列追加、キー同期（更新/追記/削除） | db_loader.py load_ad_cost_file / dropbox_ingest.py |
| raw.zaiseki_target_raw | QlikSense-目標数データ.csv + 月別集計Excel | 店舗CD + 年月 | 在籍目標数が「-」の行を除外、年月を月初日付へ正規化、数値化、月別集計から早期退職者数/稼働人数を上書き補完、重複キーは最後勝ちで upsert | zaiseki_ingest.py |

### 2.2 raw -> stg/mart 加工（SQL）

| 起点 raw | 出力先 | 主な加工内容 | 実装 |
|---|---|---|---|
| raw.applicant_raw | stg.applicant_bucketed | 応募日時パース、媒体判定（dim.media_bucket_rule を優先順適用）、店舗正規化（dim.store_key_map）、重複フラグ/有効応募/面接設定/面接実施/採用フラグ算出 | refresh_bucketed_mart.sql |
| raw.ad_cost_raw | stg.ad_cost_bucketed | 掲載日パース、金額抽出（店舗別掲載料/割引後掲載料/掲載料）、合計行除外、削除済み除外、媒体判定（dim.media_bucket_rule）、店舗正規化（dim.store_key_map） | refresh_bucketed_mart.sql |
| stg.applicant_bucketed | mart.applicant_monthly | 年月・店舗・媒体軸で応募指標を月次集計し、媒体分類（大/中）を付与 | refresh_bucketed_mart.sql |
| stg.ad_cost_bucketed | mart.ad_cost_monthly | 年月・店舗・媒体軸で費用を月次集計し、媒体分類（大/中）を付与 | refresh_bucketed_mart.sql |
| mart.applicant_monthly + mart.ad_cost_monthly | mart.applicant_ad_cost_monthly | FULL OUTER JOIN で統合、CPA（応募単価/採用単価）を算出 | refresh_bucketed_mart.sql |

### 2.3 raw 応募者からのマスク派生

| 起点 raw | 出力先 | 主な加工内容 | 実装 |
|---|---|---|---|
| raw.applicant_raw | secure.applicant_pii_map | PII項目の hash/encrypt マップを差分更新 | create_applicant_masking_layer.sql |
| raw.applicant_raw + secure.applicant_pii_map | stg.v_applicant_masked | 一般分析向けにPIIをhashで公開 | create_applicant_masking_layer.sql |
| raw.applicant_raw + secure.applicant_pii_map | secure.v_applicant_restore | 権限者向けに復号表示（セッションキー前提） | create_applicant_masking_layer.sql |

## 3. 主要ビューの位置づけ

| ビュー | 用途 | 主な元データ |
|---|---|---|
| vw_mart_findin_cleaned | 応募明細の分析用整形 | raw.applicant_raw + stg.applicant_bucketed |
| vw_mart_applicant_step4_enriched | 応募属性（学生チェック等）追加 | vw_mart_findin_cleaned |
| vw_mart_applicant_step5_monthly_bucket | 応募月次集計（媒体くくり単位） | vw_mart_applicant_step4_enriched + dim.findin_job_bucket_rule |
| vw_mart_ad_cost_step2_normalized | 費用明細の分析用整形 | stg.ad_cost_bucketed |
| vw_mart_ad_cost_step3_monthly_bucket | 費用月次集計（媒体くくり単位） | vw_mart_ad_cost_step2_normalized |
| vw_mart_applicant_ad_cost_with_store | 応募/費用統合 + 店舗マスタ付与 | vw_mart_findin_cleaned + stg.ad_cost_bucketed + dim.store |
| vw_mart_applicant_ad_cost_with_store_group_by | 統合指標の媒体くくり集計参照 | mart_work.vw_mart_applicant_step5_monthly_bucket |

## 4. 実行エントリと更新範囲

| 実行エントリ | 主用途 | 更新範囲 |
|---|---|---|
| scripts/run_pipeline.py | 応募中心のETL一括実行 | raw.applicant_raw -> secure -> stg/mart -> view（設定次第でDropbox/マスタ含む） |
| scripts/run_jom_cost_pipeline.py | 費用データ取込 | raw.ad_cost_raw |
| scripts/run_zaiseki_pipeline.py | 在籍目標データ取込 | raw.zaiseki_target_raw + 任意CSV出力 |
| scripts/refresh_master_tables.py | 変換マスタ全量更新 | dim.media_bucket_rule / dim.media_bucket_classification / dim.findin_job_bucket_rule / dim.store_key_map / dim.store |
| scripts/gui_app.py | GUI操作で各工程を実行 | raw投入、マスク更新、stg/mart再集計、view更新、在籍目標取込 |

## 5. SQL ファイル一覧（現行）

### 5.1 DDL 系
- toridoll_pg_sql/sql/create_raw_tables.sql
- toridoll_pg_sql/sql/create_bucketed_mart_tables.sql
- toridoll_pg_sql/sql/create_applicant_masking_layer.sql

### 5.2 集計更新系
- toridoll_pg_sql/sql/refresh_bucketed_mart.sql

### 5.3 ビュー更新系
- toridoll_pg_sql/sql/vw_mart_findin_cleaned.sql
- toridoll_pg_sql/sql/vw_mart_applicant_step4_enriched.sql
- toridoll_pg_sql/sql/vw_mart_applicant_step5_monthly_bucket.sql
- toridoll_pg_sql/sql/vw_mart_ad_cost_step2_normalized.sql
- toridoll_pg_sql/sql/vw_mart_ad_cost_step3_monthly_bucket.sql
- toridoll_pg_sql/sql/vw_mart_applicant_ad_cost_with_store.sql
- toridoll_pg_sql/sql/vw_mart_applicant_ad_cost_with_store_group_by.sql

## 6. 運用上の補足

- VIEW_SQL_FILES の実行順は scripts/etl/settings.py と .env で管理。
- mart は refresh_bucketed_mart.sql 実行時に TRUNCATE 後、再計算で再構築する設計。
- 在籍目標（raw.zaiseki_target_raw）は SQL DDL ではなく、取込実行時に必要に応じて作成される。
