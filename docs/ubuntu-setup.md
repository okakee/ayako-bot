# あやこをUbuntuサーバーに置く

約 40 分 · 中級 · sudo が使える Ubuntu

24 時間動いている Ubuntu に、GitHub のあやこを入れて systemd で常駐させる手順だよ。コマンドはそのまま貼って使えるよ。トークンや API キーはコマンドに書かず、チャットにも貼らないでね。

## 用意するもの

- sudo が使える Ubuntu。Python は 3.11 以上（3.12 か 3.13 が無難）
- サーバーに SSH で入れること
- GitHub の okakee/ayako-bot を取得できること。公開リポジトリなら HTTPS でクローンできる。非公開のときは、読み取り専用の配置キーか、自分の GitHub ログインが要る
- Discord Developer Portal と xAI コンソールで、今使っているキーを自分で見られること

> **同じトークンで 2 台動かさない。** 同じ Discord トークンで 2 つ同時に動かすと、両方がオンラインに見えて、返事が二重になる。サーバーで常駐させる前に、もう一方は止めておく。

## 1. サーバーを用意してコードを取る

1. **Python のバージョンを確かめる。** 3.11 以上が必要。Ubuntu 24.04 ならまず大丈夫。22.04 の python3 は 3.10 のことが多いので、下のコマンドで 3.12 を入れる。
2. **専用ユーザー ayako を作る。** プロセスはこのユーザーで動かす。コードの場所は `/opt/ayako-bot` にする。
3. **コードをクローンする。** 公開リポジトリなら HTTPS。非公開なら、読み取り専用の配置キーを GitHub の Deploy keys に登録し、Allow write access は外す。

まずパッケージと Python の確認だよ。

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip git
python3 --version
```

3.10 以下なら、次で 3.12 を入れて、以降の python3 を python3.12 に置き換えてね。

```bash
sudo apt-get install -y software-properties-common
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt-get update
sudo apt-get install -y python3.12 python3.12-venv
python3.12 --version
```

専用ユーザーとディレクトリを作るよ。

```bash
sudo useradd --system --create-home --shell /bin/bash ayako
sudo mkdir -p /opt/ayako-bot
sudo chown ayako:ayako /opt/ayako-bot
```

公開リポジトリなら、この HTTPS のクローンで足りる。あとの `git pull` も同じ origin を使う。先に作った `/opt/ayako-bot` が空でないと clone に失敗することがあるよ。そのときは中身を消してからやり直すか、別の空ディレクトリへ clone してね。

```bash
sudo -u ayako -H git clone https://github.com/okakee/ayako-bot.git /opt/ayako-bot
```

非公開リポジトリのときだけ、配置キーをユーザー ayako のホームに作る。外側のシェルが `~` を展開しないよう、鍵のコマンドは ayako のシェルで実行する。

```bash
sudo -u ayako -H bash -lc 'mkdir -p ~/.ssh && chmod 700 ~/.ssh'
sudo -u ayako -H bash -lc 'ssh-keygen -t ed25519 -C "ayako-bot deploy key" -f ~/.ssh/ayako_deploy -N ""'
sudo -u ayako -H bash -lc 'cat ~/.ssh/ayako_deploy.pub'
```

出た一行を [Deploy keys](https://github.com/okakee/ayako-bot/settings/keys) に貼る。**Allow write access** はオフのままにする。

登録したら、ayako の `~/.ssh/config` に読み取り専用の接続先 `github-ayako` を書く。

```bash
sudo -u ayako -H tee /home/ayako/.ssh/config >/dev/null <<'EOF'
Host github-ayako
  HostName github.com
  User git
  IdentityFile ~/.ssh/ayako_deploy
  IdentitiesOnly yes
EOF
sudo chmod 600 /home/ayako/.ssh/config /home/ayako/.ssh/ayako_deploy
```

接続を確かめてから、インストール先 `/opt/ayako-bot` へクローンする。初回は GitHub のホスト鍵を `yes` で許可してね。認証できれば成功で、シェルは使えない、という文が出る。

```bash
sudo -u ayako -H ssh -T github-ayako
sudo -u ayako -H git clone github-ayako:okakee/ayako-bot.git /opt/ayako-bot
```

非公開で `gh` を使うなら、`sudo apt-get install -y gh` のあと、`sudo -u ayako -H gh auth login` から `sudo -u ayako gh repo clone okakee/ayako-bot /opt/ayako-bot` でもいいよ。配置キーでクローンした origin は `github-ayako:okakee/ayako-bot.git` なので、あとの `git pull` もその鍵を使う。公開リポジトリを HTTPS でクローンしたときは、`git pull` も HTTPS のまま。

## 2. 依存関係と設定ファイル

仮想環境を作って、必要なパッケージだけ入れるよ。

```bash
sudo -u ayako python3 -m venv /opt/ayako-bot/.venv
sudo -u ayako /opt/ayako-bot/.venv/bin/pip install -U pip
sudo -u ayako /opt/ayako-bot/.venv/bin/pip install -r /opt/ayako-bot/requirements.txt
sudo -u ayako mkdir -p /opt/ayako-bot/data
```

`.env` はリポジトリに入らないよ。必須は `DISCORD_TOKEN`、`XAI_API_KEY`、`ALLOWED_GUILD_IDS` の 3 つ。値は自分で入れて、チャットに貼らないでね。サーバー ID は Discord の開発者モードでサーバー名を右クリックしてコピーする。

### DISCORD_TOKEN の取得

[Discord Developer Portal](https://discord.com/developers/applications) でアプリを開き、**Bot** → **Reset Token** → **Copy** だよ。Reset すると、それまで使っていたトークンは無効になる。

```bash
sudo -u ayako cp /opt/ayako-bot/.env.example /opt/ayako-bot/.env
sudo -u ayako vim /opt/ayako-bot/.env
sudo chmod 600 /opt/ayako-bot/.env
sudo chown ayako:ayako /opt/ayako-bot/.env
```

`vim` では `i` で編集して、Esc のあと `:wq` で保存して終了する。

`.env.example` の `SYSTEM_PROMPT_FILE` は空だよ。コピーしただけでは人格ファイルは読まれず、内蔵の口調になる。`SYSTEM_PROMPT` は空のままにして、`SYSTEM_PROMPT_FILE=persona.txt` を入れる。`SYSTEM_PROMPT` に文章があると、ファイルよりそちらが優先される。

編集するとき、必須と今の運用に合わせた値は次の形にするよ。`DISCORD_TOKEN` と `XAI_API_KEY` だけ、自分で見た値を入れてね。

```text
DISCORD_TOKEN=
XAI_API_KEY=
# 例。自分のサーバーIDに置き換える。
ALLOWED_GUILD_IDS=123456789012345678
SYSTEM_PROMPT=
SYSTEM_PROMPT_FILE=persona.txt
XAI_BASE_URL=https://api.x.ai/v1
XAI_MODEL=grok-4.7
XAI_REASONING_EFFORT=low
ENABLE_RECRUIT=false
ENABLE_SCHEDULE=false
TIMEZONE=Asia/Tokyo
DB_PATH=data/bot.db
GATEWAY_WATCHDOG_SECONDS=120
LOG_LEVEL=INFO
CONTEXT_MESSAGES=15
CONTEXT_MINUTES=30
CONTEXT_CHARS=4000
MEMORY_ENABLED=true
MEMORY_MAX_FACTS=30
MEMORY_MAX_CHARS=2000
DISCORD_MEMBERS_INTENT=false
DISCORD_PRESENCE_INTENT=false
ENABLE_REACTIONS=true
ENABLE_CUSTOM_EMOJI=true
ENABLE_WEB_SEARCH=true
ENABLE_X_SEARCH=true
XAI_MAX_TOOL_CALLS=5
ENABLE_IMAGE_GEN=true
XAI_IMAGE_MODEL=grok-imagine-image-2.0
IMAGE_GEN_DAILY_LIMIT=20
XAI_VISION_MODEL=
```

`persona.txt` はリポジトリに入っていない。`.env` の隣、リポジトリのルートに置く。この手順では `/opt/ayako-bot/persona.txt` で、`.env` の `SYSTEM_PROMPT_FILE=persona.txt` と組み合わせる。自分で書いていい。`SYSTEM_PROMPT` も書いてあると、こっちが優先されるよ。

```bash
sudo -u ayako vim /opt/ayako-bot/persona.txt
sudo chown ayako:ayako /opt/ayako-bot/persona.txt
```

長期の記憶は、起動時に `memories` 表が無ければ作ります。`.env` に足さなくても、`MEMORY_ENABLED` の初期値はオンです。`MEMORY_MODEL` を空のままにすると、会話と同じ `XAI_MODEL` を低い推論で使います。パスワードや電話番号のようなものは保存しません。`何を覚えてる？`、`〇〇は忘れて`、`全部忘れて` で本人が確認・削除できます。`!reset` は直近の会話だけで、長期の記憶は残ります。操作はメンションのあとの `!ask`、`!chat`、`!reset`、`!help`、`!image`、`!update` です。`!update` で `CHANGELOG.md` の新しい項目を見られます。

## 3. 動作確認して常駐させる

まず設定のチェック、つぎ前面で起動するよ。`設定は問題ありません。` の次に `人格: persona.txt (文字数)` が出れば、ファイルを読んでいる。`人格: 内蔵デフォルト` のときは `SYSTEM_PROMPT_FILE` が空だよ。`ログインしました` が出たら成功。止めるときは Ctrl+C。

描いた絵を投稿するには、ボットのロールに **Attach Files**（ファイルを添付）が要る。招待時に付けていなければ、サーバー設定のロールでオンにする。

「さっきの話」や、メンションしていない直前の写真を読むには **Read Message History**（メッセージ履歴を読む）が要る。権限が無いときは、その分は見ずに返事する。

ニックネームやロール、今のゲームを使うときは、Developer Portal の Bot で **Server Members Intent** と **Presence Intent** をオンにし、`.env` の `DISCORD_MEMBERS_INTENT` と `DISCORD_PRESENCE_INTENT` も `true` にする。初期値は両方 `false` なので、Portal を触らなくても接続できる。`特権インテントが拒否されました` と出たら、ログに書いたスイッチをオンにするか、`.env` を `false` に戻す。`vim` では `i` で編集して、Esc のあと `:wq` で保存して終了する。

リアクション、カスタム絵文字、スレッド内の返事には、ボットのロールへ **Add Reactions**、**Use External Emojis**、**Use External Stickers**、**Send Messages in Threads** を足す。すでに参加しているサーバーなら、サーバー設定のロールでオンにする。招待をやり直すときの権限の数字は `414464724032`、イベント作成も付けるときは `423054658624` です。権限が無いときは文章で返事する。非公開スレッドは、そのスレッドにボットを追加する。

```bash
cd /opt/ayako-bot
sudo -u ayako /opt/ayako-bot/.venv/bin/python -m bot --check
sudo -u ayako /opt/ayako-bot/.venv/bin/python -m bot
```

問題なければ systemd に任せるよ。

```bash
sudo tee /etc/systemd/system/ayako.service >/dev/null <<'EOF'
[Unit]
Description=Ayako Discord bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ayako
Group=ayako
WorkingDirectory=/opt/ayako-bot
EnvironmentFile=/opt/ayako-bot/.env
ExecStart=/opt/ayako-bot/.venv/bin/python -m bot
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now ayako
sudo systemctl status ayako
```

ログは journalctl で見るよ。`ログインしました` が出たら、Discord でメンションして試してね。

```bash
sudo journalctl -u ayako -f
```

## 4. 更新と生存確認

### アップデート手順

コードを引いて依存を入れ直し、サービスを再起動する。`git` と `pip` はユーザー ayako で実行する。ユニット名は `ayako`。`.env` や `persona.txt`、`data/` は git に入っていないのでそのまま残る。

```bash
sudo -u ayako git -C /opt/ayako-bot pull
sudo -u ayako /opt/ayako-bot/.venv/bin/pip install -r /opt/ayako-bot/requirements.txt
sudo systemctl restart ayako
sudo systemctl status ayako
```

プロセスが死んだら systemd が 5 秒後に起き直す。ただ、プロセスは残っているのに Discord だけ切れることがあるので、任意で生存確認を足してもいいよ。3 分より前にゲートウェイ切断の警告があって、その後にログインがなければ再起動する例だよ。

```bash
sudo tee /usr/local/bin/ayako-health.sh >/dev/null <<'EOF'
#!/bin/bash
set -euo pipefail
unit=ayako
if ! systemctl is-active --quiet "$unit"; then
  systemctl restart "$unit"
  exit 0
fi
logs=$(journalctl -u "$unit" --since "3 min ago" --no-pager -o cat || true)
if echo "$logs" | grep -q "Discordゲートウェイから切断されました" && ! echo "$logs" | grep -q "ログインしました"; then
  systemctl restart "$unit"
fi
EOF
sudo chmod 755 /usr/local/bin/ayako-health.sh
sudo tee /etc/systemd/system/ayako-health.service >/dev/null <<'EOF'
[Unit]
Description=Restart ayako if the Discord gateway stays down

[Service]
Type=oneshot
ExecStart=/usr/local/bin/ayako-health.sh
EOF
sudo tee /etc/systemd/system/ayako-health.timer >/dev/null <<'EOF'
[Unit]
Description=Check ayako every 2 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=2min

[Install]
WantedBy=timers.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now ayako-health.timer
```

## 詰まったとき

### ペルソナが反映されない

`.env.example` は `SYSTEM_PROMPT_FILE` が空だよ。コピーしただけだと内蔵の口調になる。`SYSTEM_PROMPT` に文章があると、ファイルよりそちらが優先される。

```bash
sudo grep -E '^SYSTEM_PROMPT' /opt/ayako-bot/.env
sudo ls -l /opt/ayako-bot/persona.txt
```

`SYSTEM_PROMPT` は空、`SYSTEM_PROMPT_FILE=persona.txt` にして、`persona.txt` が `/opt/ayako-bot/persona.txt` にあることを確かめる。直したら再起動する。

```bash
sudo systemctl restart ayako
```

起動ログと `python -m bot --check` は、中身を出さずに読み込み元だけを書く。`人格: persona.txt (文字数)` ならファイル、`人格: 内蔵デフォルト` ならファイルは使っていない。

```bash
sudo journalctl -u ayako -n 50 --no-pager
```

Ubuntu 26 の `sudo` は sudo-rs だよ。`/etc/sudoers.d/100-oracle-cloud-agent-users` について、ワイルドカードや `requiretty` の警告が出ても害はない。従来の sudo に戻すときは、次で `sudo.ws` を選ぶ。

```bash
sudo update-alternatives --config sudo
```

SSH がソケット起動になっているときは、サービスだけでなくソケットも再起動する。

```bash
sudo systemctl restart ssh.socket ssh
```

## 関連リンク

- [okakee/ayako-bot](https://github.com/okakee/ayako-bot)（GitHub）
- [Deploy keys](https://github.com/okakee/ayako-bot/settings/keys)（GitHub）
- [Discord Developer Portal](https://discord.com/developers/applications)（Discord）
- [xAI Console](https://console.x.ai/)（xAI）

コマンドは最近の Ubuntu LTS を想定している。リリースによってパッケージ名が違うことがある。
