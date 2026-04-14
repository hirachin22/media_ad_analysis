# media_ad_analysis

Selenium取得 -> CSVクレンジング -> PostgreSQL投入 -> View更新 -> PowerQuery連携を、
Windows常駐PCでも運用しやすい形で実行するためのプロジェクトです。

## 1. 実装した構成

- `scripts/run_pipeline.py`
	- 手動実行とタスクスケジューラ実行の共通エントリ
- `scripts/run_gui.py`
	- GUI起動エントリ（ボタンで各機能を個別実行）
- `scripts/gui_app.py`
	- ETL制御画面本体（部分再実行・全体実行向け）
- `scripts/etl/selenium_downloader.py`
	- Seleniumの画面遷移を手順化した共通実行エンジン（複数サイト対応）
- `scripts/etl/examples/selenium_workflows.example.json`
	- サイトごとのSelenium手順定義ファイル（再利用・追加が容易）
- `scripts/etl/selenium_workflows.json`
	- 実運用で編集するワークフローファイル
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
- Selenium接続 (`SELENIUM_LOGIN_URL`, `SELENIUM_USERNAME`, `SELENIUM_PASSWORD`)
- Seleniumワークフロー (`SELENIUM_WORKFLOWS_FILE`, `SELENIUM_SITE_NAME`)
- フォルダパス (`DOWNLOAD_DIR`, `DROPBOX_INBOX_DIR`, `DROPBOX_EXPORT_DIR`)

### 2-3. Seleniumワークフロー

`scripts/etl/selenium_workflows.json` の `TODO` を、
実サイトのセレクタとURLに置き換えてください。

`scripts/etl/examples/selenium_workflows.example.json` はサンプルとして残しています。

サイトを追加したい場合は、`sites` 配下に新しいキーを追加して、
`steps` に画面操作を順番に定義します。

利用可能な action:

- `open`: URLを開く
- `fill`: 入力欄へ値を設定
- `click`: 要素をクリック
- `wait_visible`: 要素が見えるまで待機
- `sleep`: 指定秒待機

## 3. 実行方法

### 3-1. 通常実行（Selenium取得あり）

```powershell
python scripts/run_pipeline.py --date-from 2026-04-01 --date-to 2026-04-14 --export-powerquery-csv
```

特定サイトを指定する場合:

```powershell
python scripts/run_pipeline.py --selenium-site findin --date-from 2026-04-01 --date-to 2026-04-14
```

### 3-2. ローカルCSVから実行（Seleniumスキップ）

```powershell
python scripts/run_pipeline.py --source-csv data/raw/sample.csv --skip-dropbox-ingest
```

### 3-3. バッチ実行（Windows）

```powershell
scripts\run_pipeline.bat --skip-download --export-powerquery-csv
```

### 3-4. GUI実行（部分再実行向け）

```powershell
python scripts/run_gui.py
```

または:

```powershell
scripts\run_gui.bat
```

GUIでは以下をボタンで実行できます。

- Seleniumダウンロードのみ
- Raw取込のみ
- CSVクレンジングのみ
- クレンジング済みDB反映のみ
- Dropbox取込のみ
- View更新のみ
- PowerQuery CSV出力のみ
- 全工程まとめて実行

## 4. パイプラインの処理順

1. Seleniumで対象CSVを取得（またはローカルCSV指定）
2. Rawテーブルへ取り込み
3. CSVをステップごとにクレンジング
4. クレンジング後テーブルへ反映
5. Dropbox受領フォルダのCSVを取込
6. View更新SQLを実行
7. 必要時、PowerQuery向けCSVをDropboxへ出力

## 5. 生成される主な場所

- ログ: `output/logs/`
- Dropbox取込状態: `output/state/dropbox_ingest_state.json`
- 加工後CSV: `data/processed/`
- PowerQuery出力CSV: `.env` の `DROPBOX_EXPORT_DIR`

## 6. 運用メモ

- DB本体をDropboxへ置く運用は非推奨です（同期競合・破損リスク）。
- Dropboxは受け渡しファイル置き場として利用してください。
- PowerQueryは可能であればDBのViewへ直接接続する方が管理しやすいです。

