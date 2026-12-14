ARG TAILSCALE_VERSION=v1.106.5

FROM --platform=$BUILDPLATFORM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS build
ARG TAILSCALE_VERSION
ENV CGO_ENABLED=0 GOTOOLCHAIN=auto
RUN go mod download tailscale.com@${TAILSCALE_VERSION}
WORKDIR /go/pkg/mod/tailscale.com@${TAILSCALE_VERSION}
ARG TARGETARCH
# Link the CLI into tailscaled. Its argv[0] selects the appropriate command.
RUN --mount=type=cache,target=/root/.cache/go-build \
    --mount=type=cache,target=/go/pkg/mod/cache \
    GOARCH=$TARGETARCH go build -mod=readonly -trimpath -tags ts_include_cli \
    -ldflags="-s -w -X tailscale.com/version.shortStamp=${TAILSCALE_VERSION#v} -X tailscale.com/version.longStamp=${TAILSCALE_VERSION#v}" \
    -o /out/ ./cmd/derper ./cmd/tailscaled && ln -s tailscaled /out/tailscale

FROM build AS test-build
COPY tests/control.go /control.go
RUN --mount=type=cache,target=/root/.cache/go-build \
    --mount=type=cache,target=/go/pkg/mod/cache \
    GOARCH=$TARGETARCH go build -mod=readonly -trimpath -o /control /control.go

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS base

FROM base AS test-control
COPY --from=test-build /control /control
ENTRYPOINT ["/control"]

FROM base AS production
ARG TAILSCALE_VERSION
LABEL org.opencontainers.image.version=$TAILSCALE_VERSION
COPY --from=build /go/pkg/mod/tailscale.com@${TAILSCALE_VERSION}/LICENSE /usr/share/licenses/tailscale/LICENSE
COPY LICENSE /usr/share/licenses/tailscale-derper_docker/LICENSE
COPY --from=build /out/ /usr/local/bin/
COPY --chmod=755 entrypoint.sh /usr/local/bin/
ENV DERP_HTTPS_PORT=443 DERP_HTTP_PORT=80 DERP_STUN_PORT=3478 DERP_ENABLE_ACME=true
VOLUME ["/var/lib/derper", "/var/lib/tailscale", "/certs"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s CMD ["entrypoint.sh", "healthcheck"]
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
