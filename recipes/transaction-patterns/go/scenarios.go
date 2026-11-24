package oncall

// The races the demo prints and the tests check, the same in every language of this project.

import (
	"context"
	"math/rand/v2"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	Abe        = 1
	Betty      = 2
	defaultURL = "postgresql://root@localhost:26257/txn_patterns?sslmode=disable"
)

// Setup is one way of running the request: isolation, FOR UPDATE, retry on 40001.
type Setup struct {
	Name      string
	Isolation pgx.TxIsoLevel
	Lock      bool
	Retry     bool
}

var Setups = []Setup{
	{"read-committed", pgx.ReadCommitted, false, false},
	{"serializable", pgx.Serializable, false, false},
	{"serializable-retry", pgx.Serializable, false, true},
	{"read-committed-for-update", pgx.ReadCommitted, true, false},
}

func SetupNamed(name string) Setup {
	for _, s := range Setups {
		if s.Name == name {
			return s
		}
	}
	panic("no setup " + name)
}

// Outcome is "granted", "declined" or "40001", and the number of attempts.
type Outcome struct {
	Result   string
	Attempts int
}

func Connect(ctx context.Context) (*pgx.Conn, error) {
	url := os.Getenv("DATABASE_URL")
	if url == "" {
		url = defaultURL
	}
	return pgx.Connect(ctx, url)
}

func ApplySchema(ctx context.Context, conn *pgx.Conn) error {
	_, here, _, _ := runtime.Caller(0)
	sql, err := os.ReadFile(filepath.Join(filepath.Dir(here), "..", "schema.sql"))
	if err != nil {
		return err
	}
	_, err = conn.Exec(ctx, string(sql))
	return err
}

// newDay returns a day no other run uses, with every one of doctors on call.
func newDay(ctx context.Context, conn *pgx.Conn, doctors []int) (time.Time, error) {
	day := time.Date(2100, 1, 1, 0, 0, 0, 0, time.UTC).AddDate(0, 0, rand.IntN(2_500_000))
	for _, d := range doctors {
		if _, err := conn.Exec(ctx, "INSERT INTO schedules (day, doctor_id, on_call) VALUES ($1, $2, true)", day, d); err != nil {
			return day, err
		}
	}
	return day, nil
}

func onCall(ctx context.Context, conn *pgx.Conn, day time.Time) (int, error) {
	var n int
	err := conn.QueryRow(ctx, "SELECT count(*) FROM schedules WHERE day = $1 AND on_call", day).Scan(&n)
	return n, err
}

// Leave is one doctor's request.
func Leave(ctx context.Context, conn *pgx.Conn, day time.Time, doctor int, s Setup, afterRead func()) (Outcome, error) {
	opts := Options{Isolation: s.Isolation, BaseDelay: 10 * time.Millisecond, MaxDelay: 3 * time.Second}
	if s.Retry {
		opts.MaxRetries = 10
	}
	attempts := 0
	granted, err := RunTransaction(ctx, conn, opts, func(tx pgx.Tx, attempt int) (bool, error) {
		attempts = attempt
		hook := afterRead
		if attempt > 1 {
			hook = nil
		}
		return RequestLeave(ctx, tx, day, doctor, s.Lock, hook)
	})
	switch {
	case IsRetryable(err):
		return Outcome{"40001", attempts}, nil
	case err != nil:
		return Outcome{}, err
	case granted:
		return Outcome{"granted", attempts}, nil
	default:
		return Outcome{"declined", attempts}, nil
	}
}

// TwoDoctorsResult is who got leave, and how many doctors are still on call.
type TwoDoctorsResult struct {
	Abe, Betty Outcome
	OnCall     int
}

// TwoDoctors: Betty reads the schedule, then Abe's whole request runs, then Betty decides and writes.
// Abe runs in a goroutine so that, when Betty holds FOR UPDATE locks, he can wait for her.
func TwoDoctors(ctx context.Context, s Setup) (TwoDoctorsResult, error) {
	var r TwoDoctorsResult
	conns := make([]*pgx.Conn, 3)
	for i := range conns {
		c, err := Connect(ctx)
		if err != nil {
			return r, err
		}
		defer c.Close(ctx)
		conns[i] = c
	}
	admin, betty, abe := conns[0], conns[1], conns[2]
	day, err := newDay(ctx, admin, []int{Abe, Betty})
	if err != nil {
		return r, err
	}
	done := make(chan struct{})
	var abeErr error
	abeRequests := func() {
		go func() {
			defer close(done)
			r.Abe, abeErr = Leave(ctx, abe, day, Abe, s, nil)
		}()
		select { // returns at once, unless Abe is waiting for Betty's locks
		case <-done:
		case <-time.After(time.Second):
		}
	}
	if r.Betty, err = Leave(ctx, betty, day, Betty, s, abeRequests); err != nil {
		return r, err
	}
	<-done
	if abeErr != nil {
		return r, abeErr
	}
	r.OnCall, err = onCall(ctx, admin, day)
	return r, err
}

// Crowd: every doctor asks for the same day off at once. Returns granted, still on call.
func Crowd(ctx context.Context, s Setup, doctors int) (int, int, error) {
	admin, err := Connect(ctx)
	if err != nil {
		return 0, 0, err
	}
	defer admin.Close(ctx)
	ids := make([]int, doctors)
	for i := range ids {
		ids[i] = i + 1
	}
	day, err := newDay(ctx, admin, ids)
	if err != nil {
		return 0, 0, err
	}
	var wg sync.WaitGroup
	outcomes := make([]Outcome, doctors)
	errs := make([]error, doctors)
	for i, doctor := range ids {
		wg.Add(1)
		go func() {
			defer wg.Done()
			conn, err := Connect(ctx)
			if err != nil {
				errs[i] = err
				return
			}
			defer conn.Close(ctx)
			outcomes[i], errs[i] = Leave(ctx, conn, day, doctor, s, nil)
		}()
	}
	wg.Wait()
	granted := 0
	for i, o := range outcomes {
		if errs[i] != nil {
			return 0, 0, errs[i]
		}
		if o.Result == "granted" {
			granted++
		}
	}
	left, err := onCall(ctx, admin, day)
	return granted, left, err
}
