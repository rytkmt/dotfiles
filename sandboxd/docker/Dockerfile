FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
# 版は、ここで固定する。変えるとイメージのハッシュが変わり、次の起動で再ビルドされる。
ARG KIRO_CLI_VERSION=2.33.1

# sbxd の基盤が前提にするものだけを入れる。nvim、Node、glab、fzf、jq、ripgrep、Rails の gem のビルド依存などの
# 道具は、拡張の層に書く（sandboxd/examples/image/Dockerfile。設定の [image] extra）。
# - rbenv と Ruby のビルドに要るもの（sbxd prepare）。Ruby 本体は入れない（~/.cache/sbxd から読み取り専用で見せる）。
# - tmux（セッション）、git、direnv（shims/bd）、python3（プロキシと DB の中継）、kiro-cli のインストーラ（curl、unzip）。
# - zsh と postgresql-client は、煙テスト（smoke_tmux.sh、smoke_db.sh）が前提にするため、基盤に残している。
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git unzip xz-utils less locales \
      build-essential autoconf bison patch \
      libssl-dev libyaml-dev libreadline-dev zlib1g-dev libffi-dev libgdbm-dev \
      tmux zsh postgresql-client python3 direnv \
    && rm -rf /var/lib/apt/lists/*

ENV RBENV_ROOT=/opt/rbenv-src
RUN git clone --depth 1 https://github.com/rbenv/rbenv.git ${RBENV_ROOT} \
    && git clone --depth 1 https://github.com/rbenv/ruby-build.git ${RBENV_ROOT}/plugins/ruby-build

# kiro-cli（公式のインストーラ。チェックサムを検証する。/usr/local/bin に入れる）
RUN curl -fsSL https://cli.kiro.dev/install \
      | Q_INSTALL_GLOBAL=1 bash -s -- --version "${KIRO_CLI_VERSION}" --force --no-modify-path

# 実行時の UID/GID は、--user で上書きする（ホストの UID/GID）。
ENV PATH=${RBENV_ROOT}/bin:${PATH}
