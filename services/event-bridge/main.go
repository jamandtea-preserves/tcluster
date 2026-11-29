// Copyright 2026 Jam & Tea Studios, Inc.
// SPDX-License-Identifier: Apache-2.0

// event-bridge accepts JSON events over HTTP and appends them to a Redis stream.
// See docs/guides/14-event-pipeline.md.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/redis/go-redis/v9"
)

const (
	streamKey    = "events:ingest"
	streamMaxLen = 100000
	maxBodyBytes = 1 << 20 // 1MB
)

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))

	redisAddr := fmt.Sprintf("%s:%s",
		envOr("REDIS_ENDPOINT", "localhost"),
		envOr("REDIS_PORT", "6379"))

	rdb := redis.NewClient(&redis.Options{Addr: redisAddr})
	if err := rdb.Ping(context.Background()).Err(); err != nil {
		log.Error("redis connection failed", "addr", redisAddr, "error", err)
		os.Exit(1)
	}
	log.Info("redis connected", "addr", redisAddr, "stream", streamKey)

	mux := http.NewServeMux()
	mux.HandleFunc("POST /v1/events", ingestHandler(rdb, log))
	mux.HandleFunc("GET /healthz", healthHandler(rdb))

	addr := ":" + envOr("PORT", "8080")
	srv := &http.Server{
		Addr:         addr,
		Handler:      mux,
		ReadTimeout:  5 * time.Second,
		WriteTimeout: 5 * time.Second,
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()

	go func() {
		log.Info("listening", "addr", addr)
		if err := srv.ListenAndServe(); err != http.ErrServerClosed {
			log.Error("server error", "error", err)
			os.Exit(1)
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	srv.Shutdown(shutdownCtx)
	rdb.Close()
	log.Info("shutdown complete")
}

func ingestHandler(rdb *redis.Client, log *slog.Logger) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(io.LimitReader(r.Body, maxBodyBytes))
		if err != nil {
			http.Error(w, "read error", http.StatusBadRequest)
			return
		}

		if !json.Valid(body) {
			http.Error(w, "invalid JSON", http.StatusBadRequest)
			return
		}

		var envelope struct {
			Source string `json:"source"`
		}
		json.Unmarshal(body, &envelope)
		if envelope.Source == "" {
			http.Error(w, `missing "source" field`, http.StatusBadRequest)
			return
		}

		err = rdb.XAdd(r.Context(), &redis.XAddArgs{
			Stream: streamKey,
			MaxLen: streamMaxLen,
			Approx: true,
			Values: map[string]any{
				"source": envelope.Source,
				"data":   string(body),
			},
		}).Err()
		if err != nil {
			log.Warn("XADD failed", "error", err)
			http.Error(w, "internal error", http.StatusInternalServerError)
			return
		}

		w.WriteHeader(http.StatusAccepted)
	}
}

func healthHandler(rdb *redis.Client) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if err := rdb.Ping(r.Context()).Err(); err != nil {
			w.WriteHeader(http.StatusServiceUnavailable)
			fmt.Fprintf(w, `{"status":"degraded","redis":"unavailable"}`)
			return
		}
		fmt.Fprintf(w, `{"status":"ok","redis":"ok"}`)
	}
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}
