# check=skip=InvalidDefaultArgInFrom
# 拡張の層の例。基盤（sandboxd/docker/Dockerfile）に重ねて、開発の道具を足す。
# 使うときは、このディレクトリを写して、設定の [image] extra に書く（BASE には、下の層のタグが渡る）。
ARG BASE
FROM ${BASE}

ARG DEBIAN_FRONTEND=noninteractive
ARG TARGETARCH
# 版は、ここで固定する。変えると、次の起動でこの層だけが作り直される。
ARG NODE_VERSION=26.12.1
ARG NVIM_VERSION=0.12.7
ARG GLAB_VERSION=1.135.0
ARG FZF_VERSION=0.75.0

# Rails の gem のネイティブ拡張のビルドに要るもの（pg、nokogiri、curb、mimemagic など）と、日常の道具。
RUN apt-get update && apt-get install -y --no-install-recommends \
      libpq-dev libxml2-dev libxslt1-dev libcurl4-openssl-dev \
      shared-mime-info jq ripgrep \
    && rm -rf /var/lib/apt/lists/*

# Node（公式のバイナリ）
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in amd64) a=x64 ;; arm64) a=arm64 ;; *) echo "unsupported arch: ${TARGETARCH}" >&2; exit 1 ;; esac; \
    curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${a}.tar.xz" \
      | tar -xJ -C /usr/local --strip-components=1 --exclude='*/CHANGELOG.md' --exclude='*/LICENSE' --exclude='*/README.md'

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
