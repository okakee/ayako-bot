# 日本語 Discord AI アシスタント

自分の Discord サーバーで動く、会話が本体のボットです。メンションや返信、`!ask` で [Grok](https://x.ai/) に聞き、答えをチャンネルに返します。口調はカジュアルな日本語のアシスタントで、設定かファイルで変えられます。

募集と日程調整は、最初はオフです。使いたくなったら `.env` のスイッチを `true` にして再起動します。募集・投票・リマインド・会話メモリは SQLite に保存するので、再起動しても消えません。

指定したサーバー以外では反応せず、知らないサーバーに招待されたら自分から抜けます。

## 必要なもの

- Python 3.11 以上（Docker で動かすなら、サーバー側に Python は不要です）
- Discord アカウント（自分のサーバーにボットを入れられる権限）
- xAI の API キー（従量課金です。無料枠があるかは [console.x.ai](https://console.x.ai/) で確認してください）

## 1. Discord でボットを作る

ブラウザは Discord の言語が日本語でも英語でも大丈夫です。下では英語のメニュー名のあとに、日本語の画面での意味を書いています。

1. [Discord Developer Portal](https://discord.com/developers/applications) を開く。
2. **New Application** を押し、名前（例: `アシスタント`）を付けて作る。
3. 左の **Bot** を開く。
4. **Reset Token**（または **View Token**）でトークンを表示し、コピーする。これが `.env` の `DISCORD_TOKEN` です。チャットや GitHub に貼らないでください。漏れたらすぐ Reset して新しいトークンに差し替えます。
5. 同じ Bot ページで **Privileged Gateway Intents** の **Message Content Intent** をオンにして、下の **Save Changes** を押す。これをオフのままだと、メンションも `!ask` も反応しません。自分のサーバーだけで使うボットなら、このスイッチをオンにするだけで使えます。
6. **Server Members Intent** と **Presence Intent** は、初期状態ではオフのままにします。`.env` の `DISCORD_MEMBERS_INTENT` と `DISCORD_PRESENCE_INTENT` も初期値は `false` です。ニックネームやロール、今プレイしているゲームを使いたいときだけ、Portal のスイッチと `.env` の両方を `true` にして再起動します。片方だけだと、接続が拒否されて起動しません。
7. 同じページに **Public Bot** があればオフにしておくと、知らない人のサーバーに入れられません。

### サーバーに招待する

左の **OAuth2** → **URL Generator** を開きます。

**SCOPES** で次の2つだけオンにします。

- `bot`
- `applications.commands`（スラッシュコマンド）

**BOT PERMISSIONS** は、次だけオンにします。Administrator（管理者）は不要です。

| チェックする権限 | 何のためか |
| --- | --- |
| View Channels（チャンネルを見る） | サーバーの中を見る |
| Send Messages（メッセージを送信） | 返事を書く |
| Embed Links（埋め込みリンク） | 募集や日程のカード |
| Attach Files（ファイルを添付） | 描いた絵を投稿する |
| Read Message History（メッセージ履歴を読む） | 「さっきの話」や、メンションしていない直前の写真を読む。無いと、その分は見ずに返事する |
| Send Messages in Threads（スレッドでメッセージを送信） | 公開・非公開スレッドの中で返事する |
| Add Reactions（リアクションの追加） | お礼など、短い返事の代わりに絵文字を付ける |
| Use External Emojis（外部の絵文字を使用） | サーバーのカスタム絵文字を本文に使う |
| Use External Stickers（外部のスタンプを使用） | 外部のスタンプを扱えるようにする |
| Use Slash Commands（スラッシュコマンドを使う） | 募集と日程のコマンド。会話の `!ask` には不要 |

日程調整で Discord のイベントも作りたいときは、加えて **Manage Events**（イベントを管理）をオンにします。募集と会話だけなら不要です。

下に招待 URL が出ます。それをブラウザで開き、自分のサーバーを選んで承認します。

URL を自分で組み立てる場合は、General Information の **Application ID** を入れます。権限の数字は上の最小セットです。

```
https://discord.com/api/oauth2/authorize?client_id=アプリケーションID&permissions=414464724032&scope=bot%20applications.commands
```

イベント作成も付ける場合は `permissions=423054658624` にします。

```
https://discord.com/api/oauth2/authorize?client_id=アプリケーションID&permissions=423054658624&scope=bot%20applications.commands
```

すでにサーバーに入っているボットは、招待をやり直さなくても権限を足せます。サーバー設定の **ロール** でボットのロールを開き、上の表の権限をオンにして保存します。非公開スレッドでは、そのスレッドにボットを追加しないと履歴も返事も届きません。リアクションやスレッド送信の権限が無いときは、文章の返事に戻します。

### サーバー ID をコピーする

1. Discord のユーザー設定 → 詳細設定 → **開発者モード** をオン。
2. サーバー名を右クリック → **サーバー ID をコピー**。
3. それが `.env` の `ALLOWED_GUILD_IDS` です。複数のサーバーで使うときは `111,222` のようにカンマで並べます。ここに無いサーバーでは、コマンドもメンションも無視します。

## 2. xAI の API キーを作る

1. [console.x.ai](https://console.x.ai/) にログインする。
2. **API Keys** でキーを作り、コピーする。これが `XAI_API_KEY` です。これも人に見せないでください。
3. このボットは OpenAI 互換の `https://api.x.ai/v1` を使います。モデルの初期値は `grok-4.7` です。変えたいときは `XAI_MODEL` を変えます。

Grok は考えるのにトークンを使います。初期設定の `XAI_REASONING_EFFORT=low` は、雑談向けに遅さと料金を抑えた値です。考えさせたいときは `medium` や `high` にします。`high` は遅く、料金も増えます。

最近の出来事や「調べて」と言われたことは、[Responses API](https://docs.x.ai/developers/tools/overview) のサーバー側ツール `web_search` と `x_search` で、その返事の中で調べます。モデルが必要だと判断したときだけ検索します。初期値は両方オンです。

```
ENABLE_WEB_SEARCH=true
ENABLE_X_SEARCH=true
XAI_MAX_TOOL_CALLS=5
```

`XAI_MAX_TOOL_CALLS` は 1 回の返事で使う検索の上限です。API の `max_tool_calls` と `max_turns` の両方に渡します。ウェブ検索は 1,000 回あたり $5、X 検索は取得した投稿 1,000 件あたり $5、プロフィール 1,000 件あたり $10 で、モデルのトークン代は別です。失敗した呼び出しは課金されません。検索中は入力中の表示を出し、約 90 秒（`XAI_TIMEOUT_SECONDS`）で切れたら短い謝罪を返します。出典は返事の末尾に最大 5 件付けます。

画像を付けてメンションするか、`!ask` と同じメッセージに画像を付けると、その画像も同じ Responses API の入力に入ります。png、jpg、webp、gif（先頭の1フレーム）で、一度に4枚、1枚8MBまでです。会話メモリには `[画像1枚]` のような文字だけを残し、画像そのものは保存しません。`grok-4.7` は画像を読めるので、通常 `XAI_VISION_MODEL` は空でよいです。画像の理解は入力トークンとして課金されます（200k トークン未満は入力 $2 / 100万トークン）。

`!image` のあとに描きたいもの、または「絵を描いて」というメンションで、`POST /v1/images/generations` を呼びます。初期モデルは `grok-imagine-image-2.0`、解像度 `1k`、品質 `low` です。この組み合わせは 1 枚 $0.04 です。`ENABLE_IMAGE_GEN=false` で止められます。`IMAGE_GEN_DAILY_LIMIT`（初期値 20）は、人ごとの1日の枚数です。モデレーションで止まった絵は、描かなかったと短く返します。描いた絵を投稿するには、ボットに **Attach Files** が必要です。

```
ENABLE_IMAGE_GEN=true
XAI_IMAGE_MODEL=grok-imagine-image-2.0
IMAGE_GEN_DAILY_LIMIT=20
XAI_VISION_MODEL=
```

返事が途中で切れるときは `XAI_MAX_TOKENS` を 2048 などに上げます。利用状況と料金は xAI のコンソールで確認できます。

## 3. 手元で動かす

プロジェクトのフォルダで実行します。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Windows の PowerShell なら、有効化は `.venv\Scripts\Activate.ps1` です。

`.env` を開き、少なくとも次の3つを埋めます。

```
DISCORD_TOKEN=コピーしたトークン
XAI_API_KEY=コピーしたキー
ALLOWED_GUILD_IDS=コピーしたサーバーID
```

設定だけ確認する（Discord には繋がない）:

```bash
python -m bot --check
```

`設定は問題ありません。` と出れば、トークンの有無とサーバー ID、モジュールのスイッチは読めています。キーそのものは表示しません。

起動:

```bash
python -m bot
```

ログに `ログインしました` と `コマンドを同期しました` が出れば成功です。スラッシュコマンドは、そのサーバーに同期するので、グローバル反映の待ち時間はありません。出てこないときは Discord を開き直してください。

止めたいときは Ctrl+C です。

### 人格を変える

初期状態は、丁寧すぎない友達口調の日本語アシスタントです。ゲーム専用ではありません。中身は `persona.example.txt` と同じです。

変えるときは、そのファイルを `persona.txt` にコピーして書き換え、`.env` に次を足します。

```
SYSTEM_PROMPT_FILE=persona.txt
```

短い一文でよければ `SYSTEM_PROMPT=...` でも足ります。両方差してあるときは `SYSTEM_PROMPT` が優先されます。変えたらボットを再起動します。

Docker で人格ファイルを使うときは、`docker-compose.yml` の `volumes` に次を足し、`SYSTEM_PROMPT_FILE=/app/persona.txt` にします。

```yaml
    volumes:
      - ./data:/app/data
      - ./persona.txt:/app/persona.txt:ro
```

## 4. 使い方

直近の会話は、チャンネル（スレッドも別チャンネル扱い）ごと、話しかけた人ごとです。隣の人の質問とは混ざりません。`!reset` はその直近の会話を消します。チャンネル全体は `!reset channel` で、メッセージを管理できる人だけです。

それとは別に、好みや呼び名のような長く残す事実を、サーバーと人の組で SQLite に覚えます。返事を送ったあと、別の短い呼び出しで抜き出すので、返事自体は待ちません。思い出すのは話しかけた本人の分だけで、他の人には渡しません。`何を覚えてる？` で一覧、`〇〇は忘れて` と `全部忘れて` で消せます。`!reset` ではこの長期の記憶は消えません。初期値のままでよく、変えたいときだけ次を足します。

```
MEMORY_ENABLED=true
MEMORY_MAX_FACTS=30
MEMORY_MAX_CHARS=2000
```

| 操作 | 何が起きるか |
| --- | --- |
| `@ボット 今日の夜ご飯` | 直前の会話を少し添えて Grok に聞き、返事する。候補からボットの管理ロールを選んでも同じ |
| `@ボット ありがとう` | 文章は返さず、ハートのリアクションだけ付ける。質問が混ざっているときは文章で答える |
| スレッド内でメンション | そのスレッドの履歴を読んで、同じスレッドに返事する |
| ボットのメッセージに返信 | メンションと同じく会話の続きとして扱う |
| `@ボット !ask 今日の天気` | 質問する。`!chat` も同じ。同じメッセージの画像も見る |
| `@ボット !image 夜の札幌` | 絵を1枚描く |
| `@ボット !reset` | 自分の直近の会話を消す。`!reset channel` は管理できる人だけ。長期の記憶は残る |
| `@ボット !help` | 今オンになっている機能の説明 |
| `@ボット !update` | 最近の更新を3件見る。`!update 5` で件数を指定する |
| `何を覚えてる？` | 自分の長期の記憶を番号付きで見る |
| `〇〇は忘れて` / `全部忘れて` | 近い記憶、または自分の長期の記憶を全部消す |

長い返事は 2000 文字を超えないように分割して投稿します。コードの囲み（` ``` `）が途中で割れても、次のメッセージで囲み直します。極端に長いときは途中で止め、「続き」と送れば記憶を元に続けられます。

同じ人が短時間に連打すると、料金が膨らまないよう日本語で待ってもらいます。初期値は1人あたり1分に6回、1チャンネルあたり1分に20回です。`.env` の `RATE_LIMIT_*` で変えられます。

### 募集（最初はオフ）

`.env` で `ENABLE_RECRUIT=true` にして再起動すると `/募集` が出ます。

例: 名前 `ボードゲーム`、人数 `4`、開始 `明日 21:00`、メモ `初心者歓迎`

人数は自分を含みます。4人と書き、自分が主催なら、あと3人で満員です。投稿には **参加 / 取り消し / 締め切り** のボタンが付きます。参加者一覧はその場で更新され、人数が揃うと自動で締め切ります。締め切りは主催者か、メッセージを管理できる人だけです。

開始の少し前（初期値は10分前）に、参加者をメンションします。ボットが止まっていて、開始から30分以上過ぎてから戻った場合は、その回の通知は送りません。

日時の例: `21:00`（今日のその時刻が過ぎていれば明日）、`明日 21:00`、`あさって 21時`、`12/1 20:30`、`2026-12-01 20:30`。解釈は `TIMEZONE`（初期値 `Asia/Tokyo`）です。

### 日程調整（最初はオフ）

`ENABLE_SCHEDULE=true` で次が出ます。

- `/日程調整` … タイトルと候補。例: 候補 `明日 20:00, あさって 21:00, 12/3 19:00`。区切りは `,` `、` 改行 `|`。候補は2〜8個。
- 各候補のボタンで投票。もう一度押すと取り消し。複数の候補に投票できます。
- **集計** ボタン、または `/日程集計` で票を見る。`/日程集計` は、そのチャンネルでいちばん新しい未確定の投票です。
- **確定** ボタンで候補を選ぶか、`/日程確定` に番号（1始まり）を渡す。確定できるのは作成者か、メッセージを管理できる人です。
- 確定すると結果を投稿し、参加者をメンションします。`イベントを作る` がオン（初期値）なら、Discord のイベントも作ります。権限が無いときは、結果の投稿はして、イベントだけ失敗した旨を書きます。
- 確定した時刻の少し前に、もう一度リマインドします。確定した時点ですでにその時間帯なら、確定メッセージだけで、二重には鳴らしません。

## 5. テスト

Discord にも xAI にも繋がないテストです。ロジック、保存、設定、コマンド定義を見ます。

```bash
pip install -r requirements-dev.txt
pytest
```

## 6. 24時間動かす

リマインドは、ボットが起動しているときだけ届きます。自分のパソコンを閉じると止まります。常時起動するなら、無料枠のあるクラウド VM か、安い VPS に置きます。受信ポートは不要です。ボットの方から Discord と xAI へ出ていくだけです。

Ubuntu に専用ユーザーで入れて systemd で常駐させる詳しい手順は [Ubuntuサーバーへの設置手順](docs/ubuntu-setup.md) です。

どのサービスでも流れは同じです。

1. Ubuntu のサーバーを作る。
2. SSH で入る。
3. このフォルダをサーバーの `/opt/discord-bot` に置く。
4. `.env` を作る。
5. Docker か systemd で起動し、落ちたら自動で上がるようにする。

フォルダのコピー例（自分のパソコンから）:

```bash
scp -r . ユーザー名@サーバーのIP:/opt/discord-bot
```

Git に置いてあるなら、サーバーで `git clone` しても同じです。`.env` はコピーしないで、サーバー上で作ります。

### Docker（おすすめ）

Ubuntu でのインストール例:

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2
sudo usermod -aG docker "$USER"
```

一度ログアウトして入り直し、`/opt/discord-bot` で:

```bash
cp .env.example .env
vim .env
docker compose up -d --build
docker compose logs -f
```

`vim` では `i` で編集して、Esc のあと `:wq` で保存して終了する。

`restart: unless-stopped` なので、サーバーが再起動してもボットは戻ります。SQLite は `./data` にあり、コンテナを作り直しても残ります。Discord との接続が約2分戻らないときも、ボット自身が終了し、この設定で起動し直します。

止めるときは `docker compose stop`、設定を変えて入れ直すときは `docker compose up -d --build` です。

`docker-compose-v2` が無い古い Ubuntu では、`docker-compose-plugin` を入れるか、`docker-compose up -d --build` とハイフン付きのコマンドを使います。

### systemd（Docker を使わない場合）

```bash
sudo apt-get update
sudo apt-get install -y python3-venv
cd /opt/discord-bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
vim .env
```

`deploy/discord-bot.service` を `/etc/systemd/system/discord-bot.service` にコピーし、パスが `/opt/discord-bot` でなければ書き換えます。

```bash
sudo cp deploy/discord-bot.service /etc/systemd/system/discord-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now discord-bot
sudo systemctl status discord-bot
journalctl -u discord-bot -f
```

`Restart=always` なので、異常終了しても数秒後に起動し直します。

### Oracle Cloud の無料 VM を使う場合

Always Free の Ampere（ARM）Ubuntu インスタンスがよく使われます。作り方の画面は変わるので、公式の「Always Free」の手順で Ubuntu の VM を1台作り、上の Docker か systemd の手順に進んでください。

このボットは外から繋ぎに来ないので、セキュリティリストで新しいポートを開ける必要はありません。SSH 用の 22 番だけ、自分の IP から入れるようになっていれば十分です。Oracle の Ubuntu イメージは、最初から iptables で受信を絞っていることがあります。SSH は通っている前提で、ボット用の受信ルールは足さなくて大丈夫です。

## モジュールを足すとき

会話は `bot/cogs/chat.py`、募集は `bot/cogs/recruit.py`、日程は `bot/cogs/schedule.py` です。Discord に依存しないルールは `bot/logic/` にあり、テストはそちらを直接呼びます。

新しい機能は Cog を1つ足し、`bot/config.py` にオンオフの環境変数を足し、`bot/modules.py` の `enabled_cogs` と `bot/app.py` の `setup_hook` で読み込みます。オフのモジュールのコマンドは登録されません。

## うまくいかないとき

| 症状 | 見るところ |
| --- | --- |
| `設定エラー: DISCORD_TOKEN が空です` | `.env` が起動したフォルダにあるか。`python -m bot` はそのフォルダで実行する |
| `設定エラー: ALLOWED_GUILD_IDS` | サーバー ID が数字だけか。カンマの前後の空白は無視される |
| ログインできない | トークンを Reset して `.env` を更新。前後に空白や引用符が残っていないか |
| `特権インテントが拒否されました` と出て終了する | Developer Portal の Bot で、ログに出た Intent をオンにして保存する。Members と Presence を使わないなら `.env` の `DISCORD_MEMBERS_INTENT` と `DISCORD_PRESENCE_INTENT` を `false` に戻す |
| メンションも `!ask` も反応しない | Message Content Intent がオフ。オンにして保存し、再起動する |
| スラッシュコマンドが無い | ログに「コマンドを同期しました」があるか。招待 URL に `applications.commands` があるか。サーバー ID が許可リストと一致しているか。Discord を開き直す |
| 許可リストのサーバーに参加していません | 招待 URL を開き、そのサーバーにボットを入れる |
| 知らないサーバーに入った | 許可リストに無ければ、起動時と参加時に自分から抜けます |
| AI サービスでエラー | `XAI_API_KEY`、課金、モデル名。`XAI_MODEL=grok-4.7` に戻して試す |
| 返事が空、またはすぐ切れる | `XAI_MAX_TOKENS` を上げる。reasoning を `low` のままにする |
| 募集や日程のコマンドが無い | `ENABLE_RECRUIT` / `ENABLE_SCHEDULE` が `true` か。変えたら再起動 |
| イベントが作れない | 招待時に Manage Events を付けたか。ボットのロールがそのチャンネルで拒否されていないか。結果の投稿は権限が無くても行われます |
| リマインドが来ない | その時刻にボットが起動していたか。開始から `REMINDER_GRACE_MINUTES`（初期値30分）を過ぎると、遅れた通知は送りません |
| 返事のあとボットだけオフラインで、プロセスは残っている | ゲートウェイが約2分（`GATEWAY_WATCHDOG_SECONDS`）戻らないと、プロセスは終了コード 1 で終わります。Docker の `restart` や systemd の `Restart=always` が起動し直します。ログに「ゲートウェイから切断」または「終了します」が出ます |
| 時刻がずれる | `TIMEZONE=Asia/Tokyo` か |

ログの場所は、手元ならターミナル、Docker なら `docker compose logs -f`、systemd なら `journalctl -u discord-bot -f` です。

## ファイル

| ファイル | 役割 |
| --- | --- |
| `bot/` | ボット本体 |
| `persona.example.txt` | 初期人格と同じ文面。コピーして編集する |
| `.env.example` | 設定の見本。本物の秘密は `.env` にだけ書く |
| `data/bot.db` | 起動するとできる SQLite。消すとメモリも募集も投票も消える |
| `Dockerfile`, `docker-compose.yml` | コンテナでの常時起動 |
| `deploy/discord-bot.service` | systemd の見本 |
