# What the Linux jobs in .github/workflows/ci.yml install, without tree-sitter.
FROM docker.io/library/debian:trixie
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    g++ gcc cmake make python3 python3-yaml git ca-certificates curl vim-nox pkg-config procps \
    libsox-dev libsoxr-dev libasound2-dev >/dev/null
RUN useradd -m tester
