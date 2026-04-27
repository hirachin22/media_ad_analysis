# media_ad_analysis

Selenium取得 -> raw投入 -> 応募者PIIマスク更新 -> stg/mart更新 -> PowerQuery連携を、
Windows常駐PCでも運用しやすい形で実行するためのプロジェクトです。

## 1. 実装した構成

- `scripts/run_pipeline.py`
	- 手動実行とタスクスケジューラ実行の共通エントリ
- `scripts/run_gui.py`
	- GUI起動エントリ（ボタンで各機能を個別実行）
- `scripts/refresh_master_tables.py`
	- 変換マスタExcelからdim/storeテーブルを全量更新する専用エントリ
- `scripts/gui_app.py`
	- ETL制御画面本体（部分再実行・全体実行向け）
- `scripts/etl/selenium_downloader.py`
	- Selenium共通実行エンジン（サイト別Python実装をルーティング）
- `scripts/etl/sites/`
	- サイトごとのSelenium手順を記載するPython実装置き場
- `scripts/etl/csv_transformer.py`
	- CSV加工処理を明示的なステップで実装
- `scripts/etl/db_loader.py`
	- PostgreSQL投入、View作成SQL実行、PowerQuery用CSV出力
- `scripts/etl/dropbox_ingest.py`
	- Dropbox受領CSVの取込（重複取込防止、アーカイブ移動）
- `scripts/etl/settings.py`
	- `.env` ベース設定

## 2. セットアップ

### 2-1. 依存関係

```powershell
pip install -r requirements.txt
```

### 2-2. 環境変数

`.env.example` を `.env` としてコピーし、値を設定してください。

重要項目:

- DB接続 (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`)
- Selenium接続
	- findin向け: `SELENIUM_BASE_URL`, `SELENIUM_LOGIN_URL`
	- jom向け: `SELENIUM_JOM_BASE_URL`, `SELENIUM_JOM_LOGIN_URL`（未設定時は `https://jom.src-japan.net` を使用）
- Selenium認証情報（サイト別推奨）
	- findin: `SELENIUM_FINDIN_USERNAME`, `SELENIUM_FINDIN_PASSWORD`
	- jom: `SELENIUM_JOM_USERNAME`, `SELENIUM_JOM_PASSWORD`
	- 共通fallback: `SELENIUM_USERNAME`, `SELENIUM_PASSWORD`
- Seleniumサイト指定 (`SELENIUM_SITE_NAME`)
- フォルダパス (`DOWNLOAD_DIR`, `RAW_APPLICANT_DIR`, `RAW_COST_DIR`, `DROPBOX_INBOX_DIR`, `DROPBOX_EXPORT_DIR`)
- マスタ設定 (`MASTER_DIR`, `MASTER_FINDIN_MEDIA_BUCKET_FILE`, `MASTER_BI_MEDIA_BUCKET_FILE`, `MASTER_MEDIA_CLASSIFICATION_FILE`, `MASTER_FINDIN_JOB_BUCKET_FILE`, `MASTER_STORE_KEY_MAP_FILE`, `MASTER_STORE_LIST_FILE`)
- 店舗マスタ投入先テーブル (`STORE_MASTER_TABLE`)
- 応募者PIIマスク更新キー (`APPLICANT_MASK_HMAC_KEY`, `APPLICANT_MASK_ENC_KEY`)
- 応募者PIIマスク鍵のCredential Manager Target (`APPLICANT_MASK_HMAC_CRED_TARGET`, `APPLICANT_MASK_ENC_CRED_TARGET`)
	- `APPLICANT_MASK_*_KEY` が空の場合、Windows Credential Manager から自動取得します
- stg/mart更新SQL (`MART_REFRESH_SQL_FILES`)
- View更新SQL (`VIEW_SQL_FILES`) は既定で `vw_mart_applicant_ad_cost_with_store.sql` と `vw_mart_applicant_ad_cost_with_store_group_by.sql` を実行
- `FINDIN_REQUIRED_COLUMNS` は raw元データの必須列のみ指定（媒体分類列はDB側で付与）
- `DROPBOX_REQUIRED_COLUMNS` も raw元データの必須列のみ指定（媒体分類列は付与列として別管理）
- 応募者raw取込では `応募者ID + 応募者NO` を複合キーとしてキー同期（同一キーは更新、ファイル側のみは追記、DB側のみは削除）
- 掲載費用raw取込では `申請番号 + 店舗コード` を複合キーとしてキー同期（同一キーは更新、ファイル側のみは追記、DB側のみは削除）
- Dropbox取込では `媒体大くくり` を `媒体くくり` に自動統合（名称ゆれ対策）
- 掲載費用の業務変換（`合計` 行除外、`削除ステータス` 除外、`111401 -> 111402` 補正）はDB側SQLで実施
- 応募者の最終集計は `raw.applicant_raw` / `raw.ad_cost_raw` から `refresh_bucketed_mart.sql` で作成
- `public.findin` / `application_result`（および関連View）は本システムの実行フローでは使用しません

### 2-3. Seleniumサイト別実装

Selenium手順はJSONではなく、サイトごとにPythonファイルへ実装します。

- findin: `scripts/etl/sites/findin.py`
- jom: `scripts/etl/sites/jom.py`

追加サイトを実装する場合:

1. `scripts/etl/sites/<site>.py` を作成
2. `download(...)` を実装
3. `scripts/etl/sites/__init__.py` のレジストリへ追加

## 3. 実行方法

### 3-1. 通常実行（Selenium取得あり）

```powershell
python scripts/run_pipeline.py --date-from 2026-04-01 --date-to 2026-04-14 --export-powerquery-csv
```

`--date-from` / `--date-to` は `YYYY-MM-DD` に加えて `YYYY-MM`（年月）も指定できます。
- findin: 年月指定時は 1か月を「前半/後半」に分割して取得
- jom: 年月指定時は 1か月単位で順次取得

応募者データのダウンロードだけ先に実行し、指定ファイルへ保存する場合:

```powershell
python scripts/download_applicant_csv.py --date-from 2026-04-01 --date-to 2026-04-14 --output-csv data/raw/applicant_latest.csv
```

findinで期間を省略した場合は、旧運用互換として「直近3か月 × 前半/後半」の6期間を取得し、
半月ごとのCSVをそのまま保持します。

`--output-csv` は単一期間ダウンロード時のみ指定してください。

JOM費用の「ダウンロード + DB投入」を自動実行する場合:

```powershell
python scripts/run_jom_cost_pipeline.py --date-from 2026-04-01 --date-to 2026-04-30
```

JOMを複数月（例: `2026-01` 〜 `2026-03`）で指定した場合は、1か月ごとに取得します。
サイト制約により、月次取得の間に30分待機します。

既存ファイルを使って投入のみ実行する場合:

```powershell
python scripts/run_jom_cost_pipeline.py --skip-download
```

特定サイトを指定する場合:

```powershell
python scripts/run_pipeline.py --selenium-site findin --date-from 2026-04-01 --date-to 2026-04-14
```

### 3-2. ローカルCSVから実行（Seleniumスキップ）

```powershell
python scripts/run_pipeline.py --source-csv data/raw/sample.csv
```

応募者CSVをフォルダ単位で一括投入する場合:

```powershell
python scripts/run_pipeline.py --source-folder data/raw_applicant --skip-download
```

掲載費用ファイル（CSV/Excel）をフォルダ単位で一括投入する場合:

```powershell
python scripts/run_jom_cost_pipeline.py --source-folder data/raw_cost --skip-download
```

マスタ更新を一時的に止める場合:

```powershell
python scripts/run_pipeline.py --skip-master-refresh
```

マスタテーブルだけ更新する場合:

```powershell
python scripts/refresh_master_tables.py
```

または:

```powershell
scripts\refresh_master_tables.bat
```

### 3-3. バッチ実行（Windows）

```powershell
scripts\run_pipeline.bat --skip-download --export-powerquery-csv
```

タスクスケジューラーでの自動実行は、以下の専用エントリを推奨します。

```powershell
scripts\run_scheduler.bat
```

`scripts\run_scheduler.bat` の実行内容:
- 掲載費用データ（JOM）: 当月分を更新
- 応募者データ（findin）: 当月を含む過去4か月分を更新
- PowerQuery向けCSV: 自動出力まで実行（`--export-powerquery-csv` を含む）

※ 最終集計（マスタ更新 / stg/mart / View更新）とPowerQuery向けCSV出力は、応募者側パイプライン実行時に反映されます。

### 3-4. GUI実行（部分再実行向け）

```powershell
python scripts/run_gui.py
```

または:

```powershell
scripts\run_gui.bat
```

GUIでは以下をボタンで実行できます。

- 1) Seleniumで元データをダウンロード（応募者データ・掲載費用データ）
- 2) 応募者データ元を選択してrawテーブルへ投入
- 3) 掲載費用データ元を選択してrawテーブルへ投入
- 4) 応募者rawのPIIマスク更新 + マスタ更新 + stg/mart集計SQL + View更新
- 5) PowerQuery CSV出力のみ
- M1-1) 媒体分類マスタをファイル指定して全入替（`dim.media_bucket_rule` + `dim.media_bucket_classification`）
- M1-2) Findin媒体くくり変換マスタをファイル指定して全入替（`dim.media_bucket_rule` + `dim.media_bucket_classification`）
- M1-3) BI媒体くくり変換マスタをファイル指定して全入替（`dim.media_bucket_rule` + `dim.media_bucket_classification`）
- M1-4) Findin職業くくり変換マスタをファイル指定して全入替（`dim.findin_job_bucket_rule`）
- M2) 店舗キー対応マスタをファイル指定して全入替（`dim.store_key_map`）
- M3) 店舗一覧マスタをファイル指定して全入替（`dim.store`）
- 全工程まとめて実行（応募者 + 任意の費用取込 + stg/mart + View）

補足:
- 実行条件は固定の「実行パラメータ」欄ではなく、各ボタン押下時の対話ダイアログで入力します。
- 1) はダイアログで「応募者データ / 掲載費用データ」と「開始月 / 終了月（YYYY-MM）」を選択します。
- 4) は rawテーブルを起点に処理するため、応募者は先に 2) を実行してください。
- M1-1/M1-2/M1-3 は、選択した1ファイルだけ差し替え、残りの媒体マスタは既定ファイルを使って `dim.media_bucket_rule` / `dim.media_bucket_classification` を全入替します。
- M1-4/M2/M3 はいずれも全入替（TRUNCATE + INSERT）で更新します。

## 4. パイプラインの処理順

1. Seleniumで対象CSVを取得（またはローカルCSV指定）
2. Rawテーブルへ取り込み
3. 応募者PIIマスク層を作成/更新（`create_applicant_masking_layer.sql` / `secure.refresh_applicant_pii_map`）
4. （任意）`--with-dropbox-ingest` 指定時のみDropbox受領フォルダのCSVを取込
5. マスタテーブルを全量更新（`dim.media_bucket_rule` / `dim.media_bucket_classification` / `dim.findin_job_bucket_rule` / `dim.store_key_map` / `dim.store`）
6. stg/mart更新SQLを実行（`MART_REFRESH_SQL_FILES`）
7. View更新SQLを実行（`VIEW_SQL_FILES`）
8. 必要時、PowerQuery向けCSVをDropboxへ出力

### 4-0. 媒体/職業マスタのシート変換仕様

- 媒体分類マスタ（`MASTER_MEDIA_CLASSIFICATION_FILE`）
	- `分類` シートを優先して読込（なければ先頭シート）
	- `媒体くくり` / `大分類` / `中分類` を使用
    - 読み込んだ分類は `dim.media_bucket_classification` に全量反映
- Findin媒体くくり変換マスタ（`MASTER_FINDIN_MEDIA_BUCKET_FILE`）
	- `メディア` / `メディア備考` / `メディア元名` の各シートを個別読込
	- シートごとに `match_field` を固定してルール化
	- 任意列として `適応開始日`（または `適用開始日`）/ `適応終了日`（または `適用終了日`）を指定可能
	- 期間判定は応募データの `applied_at`（日単位）で実施
    - 読み込んだ変換ルールは `dim.media_bucket_rule` に全量反映（媒体くくり変換のみ）
- BI媒体くくり変換マスタ（`MASTER_BI_MEDIA_BUCKET_FILE`）
	- `掲載媒体略名` シートを優先して読込（なければ先頭シート）
	- `掲載媒体略名_検索キーワード`（または同義列）と `媒体くくり` を使用
    - 読み込んだ変換ルールは `dim.media_bucket_rule` に全量反映（媒体くくり変換のみ）
- Findin職業くくり変換マスタ（`MASTER_FINDIN_JOB_BUCKET_FILE`）
	- `職業` / `職業_元` / `現在の職業` のシート名を優先して読込
	- 上記シート名が無い場合、先頭2シートを `職業_元` / `現在の職業` として順序割当
	- `検索キーワード`（または `変換前` / `key` / 各職業列）と `職業くくり`（または同義列）を使用
	- 読み込んだルールは `dim.findin_job_bucket_rule` に全量反映（現行のraw起点フローでは未使用）

### 4-1. 店舗一覧マスタ（store）更新の仕様

- 対象ファイル: `MASTER_STORE_LIST_FILE`（既定: `store_master.xlsx`）
- 取込先テーブル: `STORE_MASTER_TABLE`（既定: `dim.store`）
- キー列: `CSM店舗コード`（必須）
- 取込時の整形:
	- 列名正規化を実施
	- `CSM店舗コード` の末尾 `.0` を除去
	- `CSM店舗コード` が空の行は除外
	- `CSM店舗コード` 重複時は後勝ちで採用
- 列構成:
	- 店舗一覧Excelの実列
	- 既定列セット（店舗関連の主要列）
	- `vw_mart_applicant_ad_cost_with_store.sql` の `st."..."` 参照列
	- 上記を結合した列集合で `dim.store` を更新
- テーブル整備:
	- `dim.store` が未作成なら自動作成
	- 不足列は `ALTER TABLE ADD COLUMN` で自動追加
	- `CSM店舗コード` にインデックスを作成（存在しない場合）

### 4-2. 最終データ（raw起点）

- 集計元テーブル: `raw.applicant_raw` / `raw.ad_cost_raw`
- 中間/最終集計: `stg.applicant_bucketed` / `stg.ad_cost_bucketed` / `mart.applicant_ad_cost_monthly`
- 出力View: `vw_mart_applicant_ad_cost_with_store`
- 反映SQL: `refresh_bucketed_mart.sql` と `vw_mart_applicant_ad_cost_with_store.sql`

## 5. 生成される主な場所

- ログ: `output/logs/`
- Dropbox取込状態: `output/state/dropbox_ingest_state.json`
- 加工後CSV: `data/processed/`
- PowerQuery出力CSV: `.env` の `DROPBOX_EXPORT_DIR`

## 6. 運用メモ

- DB本体をDropboxへ置く運用は非推奨です（同期競合・破損リスク）。
- Dropboxは受け渡しファイル置き場として利用してください。
- PowerQueryは可能であればDBのViewへ直接接続する方が管理しやすいです。
- マスタ更新を実行する場合は、`MASTER_STORE_LIST_FILE` / `MASTER_STORE_KEY_MAP_FILE` / `STORE_MASTER_TABLE` の設定値を事前確認してください。

## 6.1 直近反映した実装（2026-04）

- 応募者raw取込をキー同期へ変更
	- キー: `応募者ID + 応募者NO`
	- 同一キー: 更新、ファイル側のみ: 追記、DB側のみ: 削除
- 掲載費用raw取込をキー同期へ変更
	- キー: `申請番号 + 店舗コード`
	- 同一キー: 更新、ファイル側のみ: 追記、DB側のみ: 削除
- 店舗一覧マスタ（store）取込を追加
	- `MASTER_STORE_LIST_FILE` / `STORE_MASTER_TABLE` 設定を追加
	- 列自動補完・不足列自動追加・インデックス作成を実装
- 最終データを別テーブル化
	- 最終集計は `mart.applicant_ad_cost_monthly` を利用
	- PowerQuery出力は `vw_mart_applicant_ad_cost_with_store` と `vw_application_with_store_group_by` を参照

## 7. 応募者PIIマスク運用

- 生成SQL: `toridoll_pg_sql/sql/create_applicant_masking_layer.sql`
- 対象生データ: `raw.applicant_raw`
- 対応表(復元用): `secure.applicant_pii_map`
- 一般向けView(マスク): `stg.v_applicant_masked`
- 応募者IDのみ残すView: `stg.v_applicant_with_applicant_id`
- 復元View(要キー): `secure.v_applicant_restore`
- キー取得優先順:
	1. `.env` の `APPLICANT_MASK_HMAC_KEY` / `APPLICANT_MASK_ENC_KEY`
	2. Windows Credential Manager (`APPLICANT_MASK_HMAC_CRED_TARGET` / `APPLICANT_MASK_ENC_CRED_TARGET`)

初回/更新時に対応表を作る例:

```sql
SELECT secure.refresh_applicant_pii_map('HMAC_KEY', 'ENC_KEY');
```

復元Viewを使う例（権限者のみ）:

```sql
SET app.mask_enc_key = 'ENC_KEY';
SELECT * FROM secure.v_applicant_restore LIMIT 10;
```

## 8. 本番環境初期化チェックリスト（PII運用含む）

本番専用の手順は `PROD_RUNBOOK.md` を参照してください。

前提:

- 本番実行PCの Windows Credential Manager に以下2つを登録済み
	- `media_ad_analysis/prd/HMAC_KEY`
	- `media_ad_analysis/prd/ENC_KEY`
- 本番DBが未作成の間は、PIIマップ更新（`secure.refresh_applicant_pii_map`）は未実施で問題ありません。

本番DBを作成したら、以下の順で実施してください。

1. DDL適用

```powershell
$env:PGPASSWORD = '<DB_PASSWORD>'
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1 -f "toridoll_pg_sql/sql/create_raw_tables.sql"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1 -f "toridoll_pg_sql/sql/create_applicant_masking_layer.sql"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1 -f "toridoll_pg_sql/sql/create_bucketed_mart_tables.sql"
```

2. 初回データ取込（raw）を実施

```powershell
python scripts/run_pipeline.py --source-folder data/raw_applicant --skip-download --skip-view-refresh
python scripts/run_jom_cost_pipeline.py --source-folder data/raw_cost --skip-download
```

3. Credential Manager から prd キーを取得して PIIマップ更新

```powershell
Import-Module CredentialManager
$hmacKey = (Get-StoredCredential -Target "media_ad_analysis/prd/HMAC_KEY").Password
$encKey  = (Get-StoredCredential -Target "media_ad_analysis/prd/ENC_KEY").Password
$env:PGPASSWORD = '<DB_PASSWORD>'

$sql = @"
SELECT secure.refresh_applicant_pii_map('$hmacKey', '$encKey');
"@

$sql | & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1
```

4. 件数確認

```sql
SELECT count(*) AS raw_count FROM raw.applicant_raw;
SELECT count(*) AS pii_map_count FROM secure.applicant_pii_map;
```

5. 復元View確認（必要時のみ、権限者のみ）

```powershell
$sql = @"
SET app.mask_enc_key = '$encKey';
SELECT * FROM secure.v_applicant_restore LIMIT 5;
"@

$sql | & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1
```

