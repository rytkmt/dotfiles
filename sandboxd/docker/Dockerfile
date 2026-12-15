FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG TARGETARCH
# 版は、ここで固定する。変えるとイメージのハッシュが変わり、次の起動で再ビルドされる。
ARG KIRO_CLI_VERSION=2.33.1
ARG NODE_VERSION=26.12.1
ARG S3RVER_VERSION=3.7.1
ARG NVIM_VERSION=0.12.7
ARG GLAB_VERSION=1.135.0
ARG FZF_VERSION=0.75.0

# rbenv と Ruby のビルドに要るもの。Ruby 本体は入れない（~/.cache/sbxd から読み取り専用で見せる）。
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git unzip xz-utils less locales \
      build-essential autoconf bison patch \
      libssl-dev libyaml-dev libreadline-dev zlib1g-dev libffi-dev libgdbm-dev \
      libpq-dev libxml2-dev libxslt1-dev libcurl4-openssl-dev \
      shared-mime-info tmux zsh jq ripgrep postgresql-client python3 \
    && rm -rf /var/lib/apt/lists/*

ENV RBENV_ROOT=/opt/rbenv-src
RUN git clone --depth 1 https://github.com/rbenv/rbenv.git ${RBENV_ROOT} \
    && git clone --depth 1 https://github.com/rbenv/ruby-build.git ${RBENV_ROOT}/plugins/ruby-build

# Node（公式のバイナリ）
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in amd64) a=x64 ;; arm64) a=arm64 ;; *) echo "unsupported arch: ${TARGETARCH}" >&2; exit 1 ;; esac; \
    curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${a}.tar.xz" \
      | tar -xJ -C /usr/local --strip-components=1 --exclude='*/CHANGELOG.md' --exclude='*/LICENSE' --exclude='*/README.md'

# s3rver（rx_1_batch の spec/support/s3rver.rb が起動する S3 のモック）
# プロジェクト依存: rx_1_batch の spec を検証するために入れている。
# 他のプロジェクトでは使わない。rx_1_batch の spec が s3rver を使わなくなったら削除する。
RUN npm install -g "s3rver@${S3RVER_VERSION}" && npm cache clean --force

# nvim
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in amd64) a=x86_64 ;; arm64) a=arm64 ;; esac; \
    curl -fsSL "https://github.com/neovim/neovim/releases/download/v${NVIM_VERSION}/nvim-linux-${a}.tar.gz" \
      | tar -xz -C /usr/local --strip-components=1

# glab
RUN set -eu; \
    curl -fsSL "https://gitlab.com/api/v4/projects/gitlab-org%2Fcli/packages/generic/glab/${GLAB_VERSION}/glab_${GLAB_VERSION}_linux_${TARGETARCH:-amd64}.tar.gz" \
      | tar -xz -C /usr/local bin/glab

# fzf
RUN set -eu; \
    curl -fsSL "https://github.com/junegunn/fzf/releases/download/v${FZF_VERSION}/fzf-${FZF_VERSION}-linux_${TARGETARCH:-amd64}.tar.gz" \
      | tar -xz -C /usr/local/bin fzf

# kiro-cli（公式のインストーラ。チェックサムを検証する。/usr/local/bin に入れる）
RUN curl -fsSL https://cli.kiro.dev/install \
      | Q_INSTALL_GLOBAL=1 bash -s -- --version "${KIRO_CLI_VERSION}" --force --no-modify-path

# 実行時の UID/GID は、--user で上書きする（ホストの UID/GID）。
ENV PATH=${RBENV_ROOT}/bin:${PATH}
