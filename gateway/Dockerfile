# TatkalRush waiting-room gateway — Go standard library only, so no module downloads.
FROM golang:1.22-alpine AS build
WORKDIR /src
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/gateway ./cmd/gateway \
 && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/rushgen ./cmd/rushgen

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/gateway /out/rushgen /
EXPOSE 8080
ENTRYPOINT ["/gateway"]
