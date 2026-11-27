# lead-intake-automation

[English README](README.md)

スプレッドシートに届く Web フォームの問い合わせを、整形・優先度付けしたリード通知に変換します。
再実行しても二重送信しません。

例として使う事業は架空です（小さなリフォーム・修理会社「Cedar Lane Home Services」）。
このリポジトリ内の氏名、メールアドレス（`@example.com`）、電話番号（555 番台）はすべて架空です。

## Problem（課題）

小さなサービス業では、Web フォームの問い合わせが Google スプレッドシートに行として溜まっていきます。
誰かが毎日シートを見て、名前やメールの表記ゆれを直し、2回問い合わせてきた顧客に気づき、
どの案件から折り返すかを決めて担当者に回さなければなりません。
その結果、行を見落としたり、同じリードを2人が追いかけたりします。

## What it does（できること）

1回の実行（`python -m lead_intake run`）で、まだ処理していない行に対して次を行います。

1. **新しい行を検出**: 行の指紋（fingerprint）と、前回書き戻した `Lead ID` を使います
   （スタッフが後から行を編集しても新規扱いになりません）。
2. **整形と検証**: 空白の除去、全部大文字／全部小文字の名前の修正（`marcus   reyes` → `Marcus Reyes`）、
   メールの小文字化と形式チェック、電話番号の整形（`312.555.0103` → `+1 (312) 555-0103`）、
   `$35,000 - $45,000`・`5k-8k`・`2500` などの予算を数値に変換、サービス名を大文字小文字を無視して照合。
3. **再問い合わせの検出**: 同じメールアドレスで N 日以内（既定 30 日）に過去の問い合わせがあるもの。
   元のリードに紐づけ、元のリードの担当者に送ります。
4. **優先度の判定**: `config.yaml` のルール（予算のしきい値、"leak" や "urgent" などのキーワード、サービス名）。
   どのルールに一致したかをメールに表示します。
5. **担当者ごとに HTML のまとめメールを1通送信**（テキスト版付き）: 優先度、連絡先、予算、
   その優先度になった理由、元の行へのリンク。
6. **すべてのリードを SQLite に保存**（`leads` テーブル）し、実行記録を残します（`runs` テーブル）。
7. **シートに状態を書き戻し**: `Notified (high)`、`Duplicate of L-…`、
   `Needs review: invalid email '…'` と、`Lead ID`・`Processed At` 列。

検証に通らない行（名前なし、メール不正、日付が読めない）は**捨てません**。
`needs_review` として保存・書き戻しし、office 宛てのまとめメールに件数と理由を載せます。

```mermaid
flowchart LR
    A[Sheet / CSV rows] --> B{Seen before?<br/>fingerprint or Lead ID}
    B -- yes --> Z[skip]
    B -- no --> C[Clean & validate]
    C -- invalid --> R[needs_review]
    C -- valid --> D{Same email<br/>within 30 days?}
    D -- yes --> P[duplicate<br/>owner of original lead]
    D -- no --> E[Priority rules<br/>+ owner routing]
    R --> S[(SQLite: leads<br/>notify_state = pending)]
    P --> S
    E --> S
    S --> M[One HTML digest per owner<br/>via SMTP]
    M -- accepted --> N[mark sent]
    M -- failed --> F[mark failed<br/>retried next run]
    N --> W[Write Status / Lead ID<br/>back to the row]
    F --> W
```

**再実行しても安全です。** リードはメール送信前に `pending` として保存し、
SMTP サーバーがメールを受け付けた後で初めて `sent` にします。
次の実行では既知の行を飛ばし、`pending` か `failed` のリードだけを再送し、
終わっていないシートへの書き戻しをやり直します。ロックファイルで実行の重複を防ぎます。
`--dry-run` は送信も保存もせず、メール内容だけを表示します。

## Quick start（すぐ試す）

対応する Python は 3.10〜3.13 です。開発と動作確認は Python 3.13（Windows 11）で行っています。
インストール先はプロジェクト内の `.venv` フォルダだけです。
デモはネットワークに接続しません。メールは、デモが `127.0.0.1` で起動し終了時に止める SMTP サーバーに届きます。

**Windows（PowerShell）**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m lead_intake demo
.\.venv\Scripts\python.exe -m lead_intake demo
```

（`py` ランチャーがない場合は、1行目を `python -m venv .venv` にしてください。）

**macOS / Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python -m lead_intake demo
.venv/bin/python -m lead_intake demo
```

1回目の `demo` は `data/sample_leads.csv`（40行）を、Google シートの代わりとなる
`.demo/leads_sheet.csv` にコピーします。続いて各行を処理し、ローカル SMTP サーバーが受け取ったメールと
データベースの中身を表示します。2回目の `demo` では、何も二重に送信・登録されないことを確認できます。

`requirements-dev.txt` は、`requirements.txt` の実行用ライブラリに pytest を加えたものです。
ジョブを動かすだけのマシンには `requirements.txt` だけで足ります。

`.demo/received/` の中身は、`demo` を実行するたびにその回の出力で置き換わります。
1回目の後はメール3通（`.eml` と `.html`）と、`sheet_after_run.csv`・`db_leads.csv`・`db_runs.csv` が入ります。
2回目はメールを送らないので、実行後に残るのは CSV 3つだけです。
両方の回の出力は `sample_output/python/run1/` と `run2/` にもあります。
出力を別の場所に残すには `--out <フォルダ>` を付けます。

便利なオプション:

```bash
python -m lead_intake demo --simulate-new-lead   # フォームの新しい行を1件追加して処理
python -m lead_intake demo --reset               # サンプルシートからやり直す
```

### 定期実行用の `run` コマンドをデモ用シートで試す

`config.yaml` は `run` の対象を `.demo/` のデモ用シートとデータベースにしているので、先に `demo` を1回実行しておきます。
1つ目のターミナルでローカル SMTP サーバーを起動し、2つ目のターミナルでフォームの行を1件追加して、
内容を確認してから処理します。

**Windows（PowerShell）**

```powershell
# ターミナル1（Ctrl+C で停止）。メールは received\ に保存
.\.venv\Scripts\python.exe -m lead_intake smtp-sink --port 8025 --out received
```

```powershell
# ターミナル2
Add-Content -Path .demo\leads_sheet.csv -Value '2026-11-27 10:00:00,Nora Quinn,nora.quinn@example.com,312-555-0190,,Roof repair,"$12,000",Our garage roof is leaking.'
.\.venv\Scripts\python.exe -m lead_intake run --config config.yaml --dry-run
.\.venv\Scripts\python.exe -m lead_intake run --config config.yaml
.\.venv\Scripts\python.exe -m lead_intake run --config config.yaml
```

**macOS / Linux**

```bash
# ターミナル1（Ctrl+C で停止）。メールは received/ に保存
.venv/bin/python -m lead_intake smtp-sink --port 8025 --out received
```

```bash
# ターミナル2
echo '2026-11-27 10:00:00,Nora Quinn,nora.quinn@example.com,312-555-0190,,Roof repair,"$12,000",Our garage roof is leaking.' >> .demo/leads_sheet.csv
.venv/bin/python -m lead_intake run --config config.yaml --dry-run
.venv/bin/python -m lead_intake run --config config.yaml
.venv/bin/python -m lead_intake run --config config.yaml
```

dry run は送る予定のメール1通を表示するだけで、何も変更しません。
1回目の `run` はメールを1通（`exteriors@example.com` 宛ての `[Leads] 1 new lead (1 high priority)`）送り、
追加した行に `Notified (high)` を書き戻します。2回目の `run` は新しい行を見つけず、送信は0通です。
`python -m lead_intake demo --simulate-new-lead` は、同じことを1コマンドで行います
（`smtp-sink` の代わりにデモ自身の SMTP サーバーを使います）。

## Sample input → output（入力と出力の例）

実際の実行結果の抜粋です。全文は [`sample_output/`](sample_output/) にあります。

**入力**（`data/sample_leads.csv`、40行のうち4行）:

```csv
Timestamp,Full Name,Email,Phone,Company,Service,Budget,Message
2026-11-02 09:40:05,  marcus   reyes ,MARCUS.REYES@EXAMPLE.COM,312-555-0102,,Painting,2500,Exterior trim and front door painting.
11/02/2026 13:05:47,HANNAH O'CONNOR,hannah.oconnor@example.com,312.555.0103,,Bathroom remodel,5k-8k,Small guest bathroom: new tile and vanity.
2026-11-03 07:55:10,Daniel Kim,daniel.kim@example,555-0104,,Roof repair,,Some shingles came off in last week's storm.
2026-11-04 08:03:59,Aisha Rahman,aisha.rahman@example.com,7735550107,,Roof repair,not sure,Water is leaking through the ceiling in the upstairs bedroom when it rains.
```

サンプルの人名と会社名（Marquez Bistro、Clarke Dental など）も架空です。

**1回目**（`sample_output/python/run1-console.txt`）:

```text
Run #1: 40 rows read, 0 already processed, 40 new -> 30 leads, 6 need review, 4 duplicates | sent 3 email(s) covering 40 lead(s), 0 failed | sheet rows updated: 40 | status: ok

Emails received by the local SMTP server: 3
  To: exteriors@example.com
    Subject: [Leads] 12 new leads (4 high priority) | 2 repeat inquiries
  To: kitchens@example.com
    Subject: [Leads] 12 new leads (6 high priority) | 2 repeat inquiries
  To: office@example.com
    Subject: [Leads] 6 new leads (1 high priority) | 6 need review

SQLite (leads.db): 40 leads stored
  status=duplicate     notify=sent     4
  status=needs_review  notify=sent     6
  status=new           notify=sent     30
```

**2回目（同じシート）**（`sample_output/python/run2-console.txt`）:

```text
Run #2: 40 rows read, 40 already processed, 0 new -> 0 leads, 0 need review, 0 duplicates | sent 0 email(s) covering 0 lead(s), 0 failed | sheet rows updated: 0 | status: ok

Emails received by the local SMTP server: 0

SQLite (leads.db): 40 leads stored
```

**メール**（exteriors 宛てまとめメールのテキスト部分。HTML 版は
`sample_output/python/run1/email-01-exteriors-example-com.html`）:

```text
[HIGH] Benjamin Ortiz - Roof repair - budget 22,000 ($22,000)
  benjamin.ortiz@example.com | +1 (646) 555-0116 | no company
  Submitted 2026-11-07 09:14 | L-D301B701F5 | row 18: leads_sheet.csv#row=18
  Why: high: large job (budget 22,000 >= 10,000); medium: mid-size job (budget 22,000 >= 3,000)
  Full roof replacement quote for a two-story house.

[HIGH] Aisha Rahman - Roof repair - budget not sure
  aisha.rahman@example.com | +1 (773) 555-0107 | no company
  Submitted 2026-11-04 08:03 | L-DA505FBF27 | row 9: leads_sheet.csv#row=9
  Why: high: urgent wording (keyword 'leaking')
  Water is leaking through the ceiling in the upstairs bedroom when it rains.
```

**実行後のシート**（`sample_output/python/run1/sheet_after_run.csv`、末尾に列が追加されます）:

```csv
...,Message,Status,Lead ID,Processed At
...,Exterior trim and front door painting.,Notified (low),L-C04B501775,2026-11-27 17:33
...,Some shingles came off in last week's storm.,Needs review: invalid email 'daniel.kim@example',L-8EBE6DC06D,2026-11-27 17:33
```

サンプル40行には、整った行、表記の乱れた行、要確認の6行（メール不正・欠落、名前なし、読めない日付）、
再問い合わせ4件、45日後に再度問い合わせた顧客（新規扱い）、高額案件が含まれます。

## Project structure（構成）

```text
lead_intake/
  cli.py              run / demo / smtp-sink コマンド
  config.py           YAML 設定、${ENV_VAR} の展開、.env の読み込み
  normalize.py        整形と検証（名前、メール、電話、予算、日付）
  rules.py            優先度ルール、再問い合わせ判定、担当者の振り分け
  pipeline.py         1回の実行: 検出 -> 整形 -> 重複判定 -> 保存 -> 通知 -> 書き戻し
  store.py            SQLite（leads, runs）
  notify.py           まとめメールの件名・本文・HTML、SMTP 送信
  lock.py             実行が重ならないためのロックファイル
  smtp_sink.py        受信メールをファイルに保存するローカル SMTP サーバー（デモとテスト用）
  demo.py             1コマンドのデモ
  sources/
    csv_source.py     CSV ファイルを「シート」として使う
    gsheet_source.py  gspread とサービスアカウントで Google スプレッドシートを使う
tests/                pytest（偽の Google Sheets クライアント、ローカル SMTP）
data/sample_leads.csv 架空のフォーム行 40 件
config.yaml           デモ用設定（CSV + ローカル SMTP）
config.gsheet.example.yaml  実際の Google シート + SMTP 事業者向けのひな形
.env.example          Google シート用ひな形で使う環境変数
n8n/                  同じ流れの n8n 版（後述）
sample_output/        この README で引用した実行結果
```

## Configuration（設定）

事業ごとに違う部分はすべて `config.yaml` にあります。

| セクション | 内容 |
| --- | --- |
| `source` | `csv`（パス）または `gsheet`（スプレッドシート ID、タブ名、サービスアカウントのファイル） |
| `columns` | 各項目に対応するシートの見出し。`Status`・`Lead ID`・`Processed At` はなければ追加 |
| `services` | 既知のサービス名。入力値は大文字小文字を無視して照合 |
| `timestamp_formats` | 試す日付形式（Google フォームの米国形式を含む） |
| `dedupe.window_days` | 再問い合わせとみなす日数（既定 30） |
| `phone.default_country_code` | `+` なしで入力された番号に使う国番号 |
| `priority.rules` | `budget_gte`・`keywords_any`・`services_any` を持つルール。一致した中で最も高い優先度を採用 |
| `routing` | サービスごとの担当者メールと `default_owner` |
| `notify` | 差出人、件名の接頭辞、SMTP のホスト・ポート・ログイン・STARTTLS・SSL |
| `database.path` | SQLite ファイル |

値は環境変数から読めます（`${SMTP_PASSWORD}`、`${SMTP_PORT:-587}`）。
設定ファイルと同じフォルダの `.env` は自動で読み込まれます。`.env` はコミットしないでください（`.gitignore` 済み）。

`notify.smtp.username` を設定した場合は、`starttls` か `use_ssl` を `true` にする必要があります。
SMTP サーバーが同じマシン上（`127.0.0.1`、`::1`、`localhost`）でない限り、暗号化なしの接続でログイン情報を送ることはせず、エラーで止まります。

スケジューラー向けの終了コード:

| コード | 意味 |
| --- | --- |
| `0` | 正常 |
| `1` | エラーありで終了、または途中で処理できなかった（例: SMTP 停止中、シートやデータベースに接続できない）。`error:` で始まる1行のメッセージを表示し、終わらなかった処理は次回に再試行します |
| `2` | 設定エラー（シートのファイルがない、暗号化なしの SMTP ログインを含む） |
| `3` | 別の実行がロックを保持中 |

## Tests（テスト）

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

テストは87件で、ネットワークを使わず、毎回同じ結果になります。対象は次のとおりです。

- 整形ルール（名前、メール、電話、予算、日付）
- 優先度ルール、振り分け、再問い合わせの期間判定
- 2回目の実行で再通知・再登録しないこと（処理後に編集された行も含む）
- メール送信失敗・シート書き戻し失敗が、重複なしで再試行されること
- dry run、ロックファイル（クラッシュで残ったロックを含む）
- ローカル aiosmtpd サーバーへの実際の配信、SMTP 停止からの復旧
- Google シートの読み込みと書き戻し（**偽の gspread クライアント**を使用）
- `demo` コマンドの2回連続実行
- `run` コマンドの終了コードと1行のエラーメッセージ、暗号化なしでリモートの SMTP サーバーにログインしないこと

CI（`.github/workflows/ci.yml`）は Ubuntu 上の Python 3.10・3.11・3.12・3.13 でテストを実行します。

## n8n 版

`n8n/` には同じ流れを n8n のワークフローにしたものがあります。簡略化した移植版で、基準となる実装は Python 版です。

| ファイル | 状態 |
| --- | --- |
| `n8n/lead-intake-local.json` | 認証情報は不要。n8n 2.49.7（Node.js 24）で、インポートと2回の実行まで確認済み |
| `n8n/lead-intake-google-sheets.json` | **認証情報（Google Sheets と SMTP）が必要です。** インポートまで確認済みで、実行は確認していません |
| `n8n/local_inbox.py` | ローカル版ワークフローが使う小さなローカル HTTP サーバー（標準ライブラリのみ） |

ローカル版の流れ: Manual Trigger → HTTP Request（`local_inbox.py` からサンプル行を取得）
→ Code（整形、検証、優先度、再問い合わせ判定）→ Remove Duplicates（過去の実行で処理済みの項目を除外）
→ IF（有効な行か）→ Code（担当者ごとのまとめ / 要確認リスト）
→ HTTP Request（`local_inbox.py` へ POST。通知を1件ずつファイルに保存）。

実行方法（n8n 2.x には Node.js 24 以上が必要です）。n8n のデータフォルダはプロジェクト内の
`.n8n-local/` に置きます（`.gitignore` 済み）。

```powershell
# Windows PowerShell
$env:N8N_USER_FOLDER = "$PWD\.n8n-local"
npx --yes n8n@2.49.7 import:workflow --input=n8n/lead-intake-local.json
# ターミナル1（Ctrl+C で停止）
.\.venv\Scripts\python.exe n8n\local_inbox.py --csv data\sample_leads.csv --out .n8n-local\inbox
# ターミナル2（同じ N8N_USER_FOLDER を設定）
npx --yes n8n@2.49.7 execute --id=leadIntakeLocal1
```

```bash
# macOS / Linux
export N8N_USER_FOLDER="$PWD/.n8n-local"
npx --yes n8n@2.49.7 import:workflow --input=n8n/lead-intake-local.json
.venv/bin/python n8n/local_inbox.py --csv data/sample_leads.csv --out .n8n-local/inbox &   # 後で kill %1 で停止
npx --yes n8n@2.49.7 execute --id=leadIntakeLocal1
```

2回の実行結果（`sample_output/n8n/`）: 1回目は通知4件
（`exteriors` 新規12 / 高4 / 再問い合わせ2、`kitchens` 12 / 6 / 2、`office` 6 / 1、要確認6行のリスト）。
2回目は "Remove Duplicates" が40行中0行しか通さず、何も送信されませんでした
（`run1-node-summary.txt` と `run2-node-summary.txt` の要約）:

```text
run 1:  Skip rows seen before  items out=[[40, 0]]   Valid row?  items out=[[34, 6]]
run 2:  Skip rows seen before  items out=[[0, 40]]   (no further nodes ran)
```

重複除外の履歴は `.n8n-local/` に残ります。最初からやり直すときはこのフォルダを削除してください。

動作確認は Windows 11 と Node.js 24.22.3 で、空の `.n8n-local/` から行っています。
最初の `npx` 実行では n8n をダウンロードするため、数分かかることがあります。

## Limitations（制限事項）

- **Google シートと実際のメール事業者を使うには、ご自身の認証情報が必要です。** Google シートの読み書きは、
  このコードが使う API の部分（`get_all_values`、`add_cols`、`batch_update`）を再現した偽の gspread クライアントでテストしており、
  実際のシートでのテストではありません。実際のシートには Google Cloud のサービスアカウント（手順は後述）、
  実際のメール事業者にはその SMTP 設定が必要です。テストとデモがメールを届けるのはローカルの SMTP サーバーだけです。
- 配信は「少なくとも1回（at least once）」です。SMTP サーバーがまとめメールを受け付けた後、
  データベースに記録する前にプロセスが強制終了されると、次回そのメールがもう一度送られます。それ以外の失敗では重複しません。
- 再問い合わせはメールアドレスだけで判定します（電話番号や名前は使いません）。
- 電話番号の整形は北米の番号向けです。`+` で始まるその他の番号は `+数字` の形で残し、
  それ以外は入力のまま残して警告を付けます。
- 日時は入力されたまま使います（タイムゾーン変換はしません）。
- スケジュール実行で新しい行を確認する方式（ポーリング）で、フォーム送信のたびに即時処理するものではありません。
  毎回シート全体を読みます。大きなシートでの性能は測定していません。
- 1つの定期実行プロセスとローカルの SQLite ファイルを前提にしています。複数台で1つのデータベースを共有する構成は想定していません。
- CSV ファイルに書き込めない場合（別のプログラムがロックしているなど）、実行は `partial` で終わり、
  書き戻しは次回に再試行されます。これは疑似的なエラーで確認したもので、Excel そのものでは試していません。
- n8n のローカル版は、再問い合わせの判定を1回の実行の中でしか行いません。データベースも持ちません
  （Python 版は SQLite に履歴を保持します）。Google シート版のワークフローは認証情報が必要で、インポートまでの確認です。

## Adapting this to your workflow（自分の業務に合わせる）

**列・ルール・担当者を変える**: `config.yaml` の `columns`、`services`、`priority.rules`、`routing` を編集します。
`--dry-run` を付けると、何も送らずにメール内容を確認できます。

**実際の Google シートにつなぐ**（Google Cloud のサービスアカウントが必要です）:

1. Google Cloud Console でプロジェクトを作り、**Google Sheets API** を有効にします。
2. **サービスアカウント**を作成し、JSON キーをダウンロードします。キーはリポジトリの外に置いてください。
3. 対象のシートを、サービスアカウントのメールアドレスに**編集者**として共有します
   （Status / Lead ID / Processed At 列を書き込むため）。
4. `cp config.gsheet.example.yaml config.gsheet.yaml` と `cp .env.example .env` を実行し、`.env` に
   スプレッドシート ID（シート URL 内の長い ID）、タブ名、キーファイルのパス、SMTP 設定を書きます。
   どちらのファイルも `.gitignore` 済みです。
5. `python -m lead_intake run --config config.gsheet.yaml --dry-run` で確認してから、`--dry-run` を外して実行します。

**定期実行する**（コマンドの例です。パスはご自身の環境に置き換えてください）:

```bash
# cron（Linux/macOS）: 10分ごと
*/10 * * * * cd /path/to/lead-intake-automation && .venv/bin/python -m lead_intake run --config config.gsheet.yaml >> lead-intake.log 2>&1
```

```powershell
# Windows タスク スケジューラ: 10分ごと
schtasks /Create /SC MINUTE /MO 10 /TN "Lead intake" /TR "cmd /c cd /d C:\path\to\lead-intake-automation && .venv\Scripts\python.exe -m lead_intake run --config config.gsheet.yaml >> lead-intake.log 2>&1"
```

タスク スケジューラの画面で設定する場合は、**プログラム**に `.venv\Scripts\python.exe`（フルパス）、
**引数**に `-m lead_intake run --config config.gsheet.yaml`、**開始（作業フォルダー）**にプロジェクトのフォルダを指定します。
ロックファイルがあるので実行が重なっても安全です（後から始まった実行は終了コード 3 で終わります）。

**拡張のアイデア**（このリポジトリには含まれていません）: メールの代わりに Slack や Teams へ通知、
SQLite の代わりに CRM の API に登録、電話番号による再問い合わせ判定、ポーリングの代わりに Google フォームのプッシュ通知。

## License（ライセンス）

MIT。[LICENSE](LICENSE) を参照してください。
