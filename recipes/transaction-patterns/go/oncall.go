// Package oncall requests leave on CockroachDB without breaking the on-call rule.
package oncall

import (
	"context"
	"errors"
	"math/rand/v2"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// TxBeginner is a *pgx.Conn or a *pgxpool.Pool.
type TxBeginner interface {
	BeginTx(ctx context.Context, opts pgx.TxOptions) (pgx.Tx, error)
}

// Options control RunTransaction. MaxRetries 0 runs fn once and never retries.
type Options struct {
	Isolation  pgx.TxIsoLevel
	MaxRetries int
	BaseDelay  time.Duration
	MaxDelay   time.Duration
}

// Retry is the default: SERIALIZABLE, up to 10 retries, backoff from 100 ms to 3 s.
var Retry = Options{Isolation: pgx.Serializable, MaxRetries: 10, BaseDelay: 100 * time.Millisecond, MaxDelay: 3 * time.Second}

// IsRetryable reports whether err carries SQLSTATE 40001.
func IsRetryable(err error) bool {
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == "40001"
}

// RunTransaction runs fn(tx, attempt) in one transaction; on SQLSTATE 40001, it runs it again
// from the start. fn may only change the database, because it can run more than once. Any other
// error, including 40003 (the commit's result is unknown), is returned at once.
func RunTransaction[T any](ctx context.Context, db TxBeginner, opts Options, fn func(tx pgx.Tx, attempt int) (T, error)) (T, error) {
	for attempt := 1; ; attempt++ {
		result, err := runOnce(ctx, db, opts.Isolation, attempt, fn)
		if err == nil || !IsRetryable(err) || attempt > opts.MaxRetries {
			return result, err
		}
		delay := min(opts.MaxDelay, opts.BaseDelay<<(attempt-1))
		jitter := time.Duration(rand.Int64N(int64(opts.BaseDelay) + 1))
		select {
		case <-time.After(delay + jitter):
		case <-ctx.Done():
			return result, ctx.Err()
		}
	}
}

func runOnce[T any](ctx context.Context, db TxBeginner, iso pgx.TxIsoLevel, attempt int, fn func(pgx.Tx, int) (T, error)) (T, error) {
	var zero T
	tx, err := db.BeginTx(ctx, pgx.TxOptions{IsoLevel: iso})
	if err != nil {
		return zero, err
	}
	defer tx.Rollback(ctx) // no-op after a successful Commit
	result, err := fn(tx, attempt)
	if err != nil {
		return zero, err
	}
	return result, tx.Commit(ctx)
}

// RequestLeave takes doctorID off call on day if another doctor stays on call, and reports
// whether it did. lock reads the day's rows with FOR UPDATE, which READ COMMITTED needs to keep
// the rule. afterRead, if not nil, runs between the read and the write: the demo and tests use it
// to start the other doctor's request at exactly that moment.
func RequestLeave(ctx context.Context, tx pgx.Tx, day time.Time, doctorID int, lock bool, afterRead func()) (bool, error) {
	sql := "SELECT doctor_id, on_call FROM schedules WHERE day = $1 ORDER BY doctor_id"
	if lock {
		sql += " FOR UPDATE"
	}
	rows, err := tx.Query(ctx, sql, day)
	if err != nil {
		return false, err
	}
	onCall := map[int]bool{}
	var doctor int
	var on bool
	if _, err := pgx.ForEachRow(rows, []any{&doctor, &on}, func() error {
		if on {
			onCall[doctor] = true
		}
		return nil
	}); err != nil {
		return false, err
	}
	if afterRead != nil {
		afterRead()
	}
	if !onCall[doctorID] || len(onCall) < 2 {
		return false, nil
	}
	_, err = tx.Exec(ctx, "UPDATE schedules SET on_call = false WHERE day = $1 AND doctor_id = $2", day, doctorID)
	return err == nil, err
}
