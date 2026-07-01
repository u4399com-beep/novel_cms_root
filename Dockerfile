# Novel CMS — Go API Server Production Image
FROM golang:1.22-alpine AS builder
RUN apk add --no-cache git ca-certificates
WORKDIR /build
COPY go.mod go.sum* ./
RUN go mod download 2>/dev/null || go mod tidy
COPY . .
RUN CGO_ENABLED=0 GOOS=linux go build -ldflags="-s -w" -o /novel-cms ./cmd/go_main/

FROM alpine:3.20
RUN apk add --no-cache ca-certificates tzdata curl && \
    adduser -D -u 1000 novel && \
    mkdir -p /data/chapter_file /data/log && \
    chown -R novel:novel /data

USER novel
WORKDIR /app
COPY --from=builder /novel-cms .
COPY config/ ./config/

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1
ENTRYPOINT ["./novel-cms"]
