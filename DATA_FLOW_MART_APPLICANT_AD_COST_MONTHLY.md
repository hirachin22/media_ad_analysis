# mart.applicant_ad_cost_monthly までのデータフロー（説明用）

## 1. この文書の目的
この文書は、最終的な応募者 x 掲載費用の結合テーブルである `mart.applicant_ad_cost_monthly` が作られるまでの流れを、
次の3つの観点で分かりやすく説明するためのものです。

- ユーザーが操作する工程
- システムが自動で行う工程
- システム管理者が操作する工程

---

## 2. ゴールとなるテーブル
- 最終結合テーブル: `mart.applicant_ad_cost_monthly`
- 結合元:
  - `mart.applicant_monthly`（応募者側の月次集計）
  - `mart.ad_cost_monthly`（費用側の月次集計）
- 結合キー:
  - `ym`
  - `canonical_store_code`
  - `media_major`
  - `media_middle`
  - `media_bucket`
- 結合方式: FULL OUTER JOIN（どちらか片側だけのデータも残す）

---

## 3. 全体像（要約）
1. 応募者データ（Findin）を取得して `raw.applicant_raw` へ投入
2. 掲載費用データ（JOM/手元フォルダ）を取得して `raw.ad_cost_raw` へ投入
3. ルールマスタ（媒体/店舗）を参照しながら `stg.*_bucketed` を再作成
4. `mart.applicant_monthly` と `mart.ad_cost_monthly` を再作成
5. 上記2つを結合して `mart.applicant_ad_cost_monthly` を再作成

---

## 4. ユーザーが操作する工程

### 4.1 応募者データ（Findin）
GUIでは以下を利用します（`scripts/run_gui.py`）。

- `1) Seleniumで元データをダウンロード（応募者データ・掲載費用データ）` を `site=findin` で実行
- `2) 応募者データ元を選択してrawテーブルへ投入`（`raw.applicant_raw`、単一/複数）
- 必要に応じて `4) 応募者CSVクレンジング＋DB反映＋マスタ集計＋View更新`

応募者ファイル保存先は `data/raw_applicant` です。

### 4.2 掲載費用データ（JOM）
GUIでは以下を利用します。

- `1) Seleniumで元データをダウンロード（応募者データ・掲載費用データ）` を `site=jom` で実行
- `3) 掲載費用データ元を選択してrawテーブルへ投入`（`raw.ad_cost_raw`、単一/複数）

費用ファイル保存先は `data/raw_cost` です。

### 4.3 注意点（重要）
現行GUIでは `4) 応募者CSVクレンジング＋DB反映＋マスタ集計＋View更新` ボタンで、
応募者/費用のraw投入後に最終結合 `mart.applicant_ad_cost_monthly` まで更新できます。

---

## 5. システムが自動で行う工程

### 5.1 ダウンロードとファイル配置
- siteごとに保存先を自動分離します。
  - findin -> `data/raw_applicant`
  - jom -> `data/raw_cost`

### 5.2 raw投入時の自動処理
- 応募者raw（`raw.applicant_raw`）
  - 列名正規化
  - メタ列付与（`_source_file`, `_ingested_at`, `_run_id`）
  - 複合キー同期（`応募者ID + 応募者NO`）
- 費用raw（`raw.ad_cost_raw`）
  - CSV/Excelの自動判定読み込み
  - 列名正規化、文字列trim
  - メタ列付与
  - 複合キー同期（`申請番号 + CSM.店舗コード`）

### 5.3 mart作成時の自動処理（SQL）
`toridoll_pg_sql/sql/refresh_bucketed_mart.sql` 実行時に自動で次を行います。

- `stg.applicant_bucketed` 再作成
- `stg.ad_cost_bucketed` 再作成
- `mart.applicant_monthly` 再作成
- `mart.ad_cost_monthly` 再作成
- `mart.applicant_ad_cost_monthly` 再作成
- CPA列（`cpa_per_applicant`, `cpa_per_hire`）算出

---

## 6. システム管理者が操作する工程

### 6.1 初期セットアップ
- `.env` の設定
- DDL適用（raw/stg/mart/dim関連SQL）
- 必要スキーマ・権限の準備

### 6.2 マスタ管理
- 媒体・店舗ルールを更新
  - `dim.media_bucket_rule`
  - `dim.store_key_map`
  - `dim.store`
- 実行入口: `scripts/refresh_master_tables.py`（またはGUIのマスタ更新）

### 6.3 結合テーブル更新の実行
`mart.applicant_ad_cost_monthly` まで反映するには、`stg/mart集計SQL` 実行が必要です。

推奨運用の例:
- 方式A: GUIの `4) 応募者CSVクレンジング＋DB反映＋マスタ集計＋View更新` を手動実行
- 方式B: `scripts/run_pipeline.py` を定期実行し、STEP 6（stg/mart集計SQL）を回す
- 方式C: DBジョブで `refresh_bucketed_mart.sql` を定期実行する

---

## 7. 責任分界（誰がどこまで）

- ユーザー: データ取得・raw投入（応募者/費用）
- システム: 正規化・キー同期・集計SQLロジックの実行
- 管理者: マスタ更新、定期実行設定、最終テーブル更新ジョブの運用

---

## 8. 最短で最終テーブルを更新する運用
1. ユーザーが応募者データを更新（findin）
2. ユーザーが掲載費用データを更新（JOMまたは費用ファイル選択投入）
3. ユーザーが GUI の `4) 応募者CSVクレンジング＋DB反映＋マスタ集計＋View更新` を実行（または管理者が `refresh_bucketed_mart.sql` / `run_pipeline.py` でSTEP 6実行）
4. `mart.applicant_ad_cost_monthly` を確認

この4ステップで、結合データを最新化できます。
