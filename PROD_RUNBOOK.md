# 本番環境専用 手順書

この手順書は本番環境のみを対象にしています。
開発環境の手順は含みません。

## 1. 前提

- 本番実行PCに Python と PostgreSQL クライアント（psql）がインストール済み
- 本番実行PCで本リポジトリを利用可能
- Windows Credential Manager に以下2つを登録済み
  - Target: media_ad_analysis/prd/HMAC_KEY
  - Target: media_ad_analysis/prd/ENC_KEY
- 本番DB未作成の間は、PIIマップ更新は未実施で問題ありません

## 2. 事前確認

PowerShellで本番キーが読めることを確認します。

```powershell
Import-Module CredentialManager
(Get-StoredCredential -Target "media_ad_analysis/prd/HMAC_KEY").Password.Length
(Get-StoredCredential -Target "media_ad_analysis/prd/ENC_KEY").Password.Length
```

NULLでなければOKです。

## 3. 初期構築（本番DB作成後に1回）

### 3-1. DDL適用

```powershell
$env:PGPASSWORD = "<DB_PASSWORD>"

& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1 -f "toridoll_pg_sql/sql/create_raw_tables.sql"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1 -f "toridoll_pg_sql/sql/create_applicant_masking_layer.sql"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1 -f "toridoll_pg_sql/sql/create_bucketed_mart_tables.sql"
```

### 3-2. 初回データ取込（raw）

```powershell
python scripts/run_pipeline.py --skip-view-refresh --skip-dropbox-ingest
```

### 3-3. PIIマップ更新（本番キーで実行）

```powershell
Import-Module CredentialManager
$hmacKey = (Get-StoredCredential -Target "media_ad_analysis/prd/HMAC_KEY").Password
$encKey  = (Get-StoredCredential -Target "media_ad_analysis/prd/ENC_KEY").Password
$env:PGPASSWORD = "<DB_PASSWORD>"

$sql = @"
SELECT secure.refresh_applicant_pii_map('$hmacKey', '$encKey');
"@

$sql | & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1
```

### 3-4. 件数確認

```powershell
$env:PGPASSWORD = "<DB_PASSWORD>"

& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -c "SELECT count(*) AS raw_count FROM raw.applicant_raw;"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -c "SELECT count(*) AS pii_map_count FROM secure.applicant_pii_map;"
```

## 4. 日次/定期運用

1. パイプライン実行

```powershell
python scripts/run_pipeline.py --export-powerquery-csv
```

2. raw応募データが更新された日は、PIIマップ更新を実行

```powershell
Import-Module CredentialManager
$hmacKey = (Get-StoredCredential -Target "media_ad_analysis/prd/HMAC_KEY").Password
$encKey  = (Get-StoredCredential -Target "media_ad_analysis/prd/ENC_KEY").Password
$env:PGPASSWORD = "<DB_PASSWORD>"

$sql = @"
SELECT secure.refresh_applicant_pii_map('$hmacKey', '$encKey');
"@

$sql | & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1
```

## 5. 復元View確認（必要時のみ、権限者のみ）

```powershell
Import-Module CredentialManager
$encKey = (Get-StoredCredential -Target "media_ad_analysis/prd/ENC_KEY").Password
$env:PGPASSWORD = "<DB_PASSWORD>"

$sql = @"
SET app.mask_enc_key = '$encKey';
SELECT * FROM secure.v_applicant_restore LIMIT 5;
"@

$sql | & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -p 5432 -U postgres -d media_ad_analysis -v ON_ERROR_STOP=1
```

## 6. 注意事項

- HMACキーと暗号化キーは同じ値にしない
- キーを .env やコードに保存しない
- キーをコマンド引数へ直書きしない
- 実行ログや履歴にキー値が残らない運用にする
