# データ処理フロー（現行実装）

この文書は、本システムの現在のデータ処理フローを整理したものです。
ギャップ確認や次の指示出しのための、実務用チェックリストとして利用してください。

## 0. 対象範囲

- 対象データ領域:
  - 応募データ（Findin）
  - 広告費データ（BI / 店舗別費用）
- 処理方針:
  - Python ETL による取り込み
  - 業務変換と最終マージは DB 側 SQL / View へ移行

## 1. エンドツーエンドの流れ

1. Selenium ダウンロード（またはローカルソース）
2. DB へ Raw 取り込み
3. CSV の基本クリーニング
4. クリーニング済みテーブルへロード
5. Dropbox 広告費データ取り込み
6. マスタテーブル全量更新
7. stg/mart 更新 SQL 実行
8. View 更新 SQL 実行
9. 必要に応じて PowerQuery 出力

メインエントリポイント:
- scripts/run_pipeline.py

## 2. レイヤ別データフロー

### 2.1 応募データ（Findin）

1. ダウンロード
- 実装: scripts/etl/sites/findin.py
- 出力: data/raw/Findin_*.csv（日付未指定時は半月分割）

2. Raw 取り込み
- テーブル: raw.applicant_raw
- 実装: scripts/etl/pipeline.py -> DatabasePipeline.load_raw_csv_file
- キー同期: 応募者ID + 応募者NO（同一キーはDBを書換、ファイル側のみは追記、DB側のみは削除）

3. クリーン取り込み
- テーブル: public.findin
- 実装: scripts/etl/csv_transformer.py + scripts/etl/pipeline.py

4. 応募データ業務整形（DB）
- View: vw_findin_cleaned
- SQL: toridoll_pg_sql/sql_old/vw_findin_cleaned.sql

### 2.2 広告費データ（BI）

1. 取り込み元
- フォルダ: DROPBOX_INBOX_DIR
- 実装: scripts/etl/dropbox_ingest.py
- 取込先テーブル: raw.ad_cost_raw
- キー同期: 申請番号 + 店舗コード（同一キーはDBを書換、ファイル側のみは追記、DB側のみは削除）

2. 取り込み時のカラム正規化
- 媒体大くくり -> 媒体くくり
- 媒体くくり(店舗費用) -> 媒体くくり
- CSM店舗コード -> 店舗コード
- CSM.店舗コード -> 店舗コード

3. stg/mart 変換（DB）
- SQL: toridoll_pg_sql/sql/refresh_bucketed_mart.sql
- テーブル:
  - stg.ad_cost_bucketed
  - mart.ad_cost_monthly

4. SQL で適用している業務ルール
- 合計行を除外（店舗名称 = 合計）
- 削除・空ステータス行を除外（削除ステータス in 済, 空文字）
- 店舗コード補正: 111401 -> 111402

### 2.3 最終マージ（応募 x 広告費）

- View: application_result
- SQL: toridoll_pg_sql/sql_old/vw_application_result.sql
- 役割: 既存参照の互換維持（従来利用先向け）
- 結合キー:
  - 年月
  - 店舗コード
  - 媒体（大分類）
  - 媒体（中分類）
  - 媒体くくり
- 結合種別: FULL OUTER JOIN
- 欠損した指標は 0 で補完

### 2.4 最終データテーブル（応募 x 広告費）

- Table: mart.application_result_final
- SQL: toridoll_pg_sql/sql_old/refresh_application_result_final_table.sql
- 元データ: application_result
- 更新方式: 全件入替（TRUNCATE + INSERT）

### 2.5 最終出力 View（店舗マスタ付与）

- View: vw_application_with_store
- SQL: toridoll_pg_sql/sql_old/vw_application_with_store.sql
- 依存先:
  - mart.application_result_final
  - dim.store テーブル

## 3. SQL 実行順序

現在の VIEW_SQL_FILES 既定順序:
1. vw_findin_cleaned.sql
2. vw_application_result.sql
3. refresh_application_result_final_table.sql
4. vw_application_with_store.sql

設定箇所:
- scripts/etl/settings.py
- .env / .env.example

## 4. マスタデータ / 変換ルール

### 4.1 DB 内のルールテーブル

- dim.media_bucket_rule
- dim.media_bucket_classification
- dim.store_key_map
- dim.store

利用先:
- refresh_bucketed_mart.sql

### 4.2 Excel マスタ保存場所

- excel/transformation_masters

現状:
- 保存ディレクトリは準備済み。
- Excel -> DB のマスタ取込処理を実装済み（全量入替）。

### 4.3 マスタテーブル更新処理（実装済み）

- 実装: scripts/etl/master_ingest.py
- 実行エントリ: scripts/refresh_master_tables.py
- 補助バッチ: scripts/refresh_master_tables.bat
- 更新方式: 全量入替（TRUNCATE + INSERT）
- 対象テーブル:
  - dim.media_bucket_rule
  - dim.media_bucket_classification
  - dim.store_key_map
  - dim.store
- 取込元（既定）:
  - Findin媒体くくり変換マスタ.xlsx
  - BI媒体くくり変換マスタ.xlsx
  - 媒体くくり変換_大分類_中分類マスタ.xlsx
  - store_master.xlsx
- 備考:
  - store_key_map 用マスタファイルが未配置の場合は `dim.store_key_map` 更新をスキップ
  - 店舗一覧マスタファイルが未配置の場合は `dim.store` 更新をスキップ

### 4.4 店舗一覧マスタ（dim.store）取込の実装詳細

- キー列:
  - `CSM店舗コード`（必須）
- 取込前整形:
  - 列名正規化を実施
  - `CSM店舗コード` の末尾 `.0` を除去
  - `CSM店舗コード` が空の行は除外
  - `CSM店舗コード` 重複時は後勝ちで採用
- 列構成:
  - 店舗一覧Excelの実列
  - 既定列セット（店舗関連の主要列）
  - `vw_application_with_store.sql` の `st."..."` 参照列
  - 上記を結合した列集合で `dim.store` を更新
- 列補完（代表例）:
  - `住所` -> `住所1`
  - `電話番号` -> `電話番号1`
  - `都道府県名` -> `都道府県コード_名称`
  - `緯度` / `経度` -> `GoogleMap緯度` / `GoogleMap経度`
- テーブル整備:
  - `dim.store` が未作成なら自動作成
  - 不足列は `ALTER TABLE ADD COLUMN` で自動追加
  - `CSM店舗コード` にインデックスを作成（存在しない場合）

## 5. 運用チェックポイント

実行前:
- .env が設定済みであること（DB、Selenium、各種フォルダパス）
- Selenium 認証情報がサイトごとに設定されていること
- 広告費更新が必要な場合、DROPBOX_INBOX_DIR に新規 CSV が配置されていること
- マスタ更新を行う場合、以下を確認すること
  - MASTER_STORE_LIST_FILE
  - MASTER_STORE_KEY_MAP_FILE
  - STORE_MASTER_TABLE

実行後:
- Raw 取込件数確認:
  - raw.applicant_raw
  - raw.ad_cost_raw
- stg/mart 更新結果確認:
  - stg.applicant_bucketed
  - stg.ad_cost_bucketed
  - mart.applicant_monthly
  - mart.ad_cost_monthly
  - mart.applicant_ad_cost_monthly
  - mart.application_result_final
- View 結果確認:
  - application_result
  - vw_findin_cleaned
  - vw_application_with_store
- マスタ更新結果確認:
  - dim.media_bucket_rule
  - dim.media_bucket_classification
  - dim.store_key_map
  - dim.store
  - dim.store の `CSM店舗コード` の重複有無
  - `vw_application_with_store` 参照列の欠損有無

## 6. 既知ギャップ / 未解決事項

1. JOM Selenium ダウンロードは実装済みですが、リンク有効化タイミングに関する安定化対応を継続中です。
2. Python 側の応募データクリーニングは最小限で、詳細業務ルールは DB 側へ順次移管中です。
3. ルールマスタ運用（Excel の更新者、更新承認フロー、適用タイミング）の確定が必要です。
4. 店舗一覧マスタ（dim.store）更新は実装済みですが、列マッピング・列命名ゆれの維持（店舗一覧フォーマット変更時の追随）が必要です。

## 7. 直近反映した実装（2026-04）

- 応募者Rawの取込をキー同期へ変更
  - キー: `応募者ID + 応募者NO`
  - 同一キー: 更新、ファイル側のみ: 追記、DB側のみ: 削除
- 広告費Rawの取込をキー同期へ変更
  - キー: `申請番号 + 店舗コード`
  - 同一キー: 更新、ファイル側のみ: 追記、DB側のみ: 削除
- 店舗一覧マスタ（dim.store）取込を追加
  - `MASTER_STORE_LIST_FILE` / `STORE_MASTER_TABLE` 設定を追加
  - 列自動補完・不足列自動追加・インデックス作成を実装
- 最終データを別テーブル化
  - 互換用 `application_result` は維持
  - 最終データは `mart.application_result_final` へ反映
  - `vw_application_with_store` は `mart.application_result_final` を参照

## 8. レビュー用チェックリスト（次の指示出し向け）

- [ ] 必要な業務ルールは SQL 側にすべて表現されていますか（Python 側だけに残っていませんか）？
- [ ] ルールマスタ更新フロー（Excel 更新 -> 全量入替実行 -> 結果確認）は確定していますか？
- [ ] まだファイルベース処理が必要なレガシー出力は残っていますか？
- [ ] JOM ダウンロードのタイミング / リトライ挙動は運用上許容できますか？
- [ ] 下流 BI 利用者は application_result / vw_application_with_store の列定義と整合していますか？
- [ ] 店舗一覧Excelの列変更時に、store取込の列補完ルールを更新できていますか？
