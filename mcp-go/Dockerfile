# AIGC Radar MCP Go 镜像：构建期拉取依赖、产出静态二进制。
# 构建上下文为仓库根（docker compose 的 mcp-api-go 服务即如此声明）。

FROM golang:1.26-alpine@sha256:ce864e7223ac17b1775e6fd0b4c0db580c2eb50e7953a427916379e4b92a1628 AS build
WORKDIR /src
# 先拷清单再拷源码：依赖层缓存命中后源码变更不重拉模块。
COPY mcp-go/go.mod mcp-go/go.sum ./
# 构建机若在无法直连 proxy.golang.org 的网络，经 build-arg 换镜像源：
#   docker build --build-arg GOPROXY=https://goproxy.cn,direct ...
ARG GOPROXY=https://proxy.golang.org,direct
RUN --mount=type=cache,id=aigcnews-go-mod,target=/go/pkg/mod,sharing=locked \
    go mod download && go mod verify
COPY mcp-go/ ./
# The production UI catalog embeds more than a gigabyte of reviewed assets.
# Bound compiler concurrency so a cold BuildKit worker cannot exhaust memory
# while compiling the catalog and the rest of the server in parallel.
RUN --mount=type=cache,id=aigcnews-go-mod,target=/go/pkg/mod,sharing=locked \
    --mount=type=cache,id=aigcnews-go-build,target=/root/.cache/go-build,sharing=locked \
    CGO_ENABLED=0 GOOS=linux GOMAXPROCS=4 go build -p 2 -trimpath -ldflags="-s -w" \
      -o /out/mcp-server ./cmd/mcp-server

FROM alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc
# Phase 2 的 embedding/rerank/GitHub fallback 都走 HTTPS；运行镜像预装根证书。
# The pinned Alpine image already contains the trusted CA bundle. Fail closed
# if a future base image changes that; no package mirror is needed at runtime.
RUN apk info -e ca-certificates-bundle \
    && test -s /etc/ssl/certs/ca-certificates.crt \
    && test -s /etc/ssl/cert.pem \
    && adduser -D -u 1000 appuser
COPY --from=build /out/mcp-server /usr/local/bin/mcp-server
USER 1000
EXPOSE 8000
# 就绪探针与 Python mcp-api 同口径（/api/ready，未就绪 503）。
# 容器注入了 socks5h 出站代理变量；busybox wget 不支持 socks5h 且不读
# NO_PROXY，探针进程内清空代理变量防误判 unhealthy。
HEALTHCHECK --interval=10s --timeout=7s --retries=18 --start-period=30s \
  CMD http_proxy= https_proxy= HTTP_PROXY= HTTPS_PROXY= all_proxy= ALL_PROXY= \
      wget -q -T 5 -O /dev/null http://127.0.0.1:8000/api/ready || exit 1
ENTRYPOINT ["/usr/local/bin/mcp-server"]
