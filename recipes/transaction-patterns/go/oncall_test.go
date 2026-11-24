package oncall

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/cockroachdb/cockroach-go/v2/crdb/crdbpgxv5"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

func TestMain(m *testing.M) {
	ctx := context.Background()
	conn, err := Connect(ctx)
	if err != nil {
		panic(err)
	}
	if err := ApplySchema(ctx, conn); err != nil {
		panic(err)
	}
	conn.Close(ctx)
	os.Exit(m.Run())
}

func twoDoctors(t *testing.T, setup string) TwoDoctorsResult {
	t.Helper()
	r, err := TwoDoctors(context.Background(), SetupNamed(setup))
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestReadCommittedAllowsWriteSkew(t *testing.T) {
	r := twoDoctors(t, "read-committed")
	if r.Abe.Result != "granted" || r.Betty.Result != "granted" || r.OnCall != 0 {
		t.Fatalf("got %+v", r)
	}
}

func TestSerializableRejectsTheSecondWriter(t *testing.T) {
	r := twoDoctors(t, "serializable")
	if r.Abe.Result != "granted" || r.Betty != (Outcome{"40001", 1}) || r.OnCall != 1 {
		t.Fatalf("got %+v", r)
	}
}

func TestRetryRereadsAndDeclines(t *testing.T) {
	r := twoDoctors(t, "serializable-retry")
	if r.Abe.Result != "granted" || r.Betty != (Outcome{"declined", 2}) || r.OnCall != 1 {
		t.Fatalf("got %+v", r)
	}
}

func TestForUpdateKeepsTheRuleAtReadCommitted(t *testing.T) {
	r := twoDoctors(t, "read-committed-for-update")
	if r.Betty != (Outcome{"granted", 1}) || r.Abe != (Outcome{"declined", 1}) || r.OnCall != 1 {
		t.Fatalf("got %+v", r)
	}
}

func TestFiveDoctorsAtOnceLeaveOneOnCall(t *testing.T) {
	for _, setup := range []string{"serializable-retry", "read-committed-for-update"} {
		t.Run(setup, func(t *testing.T) {
			granted, left, err := Crowd(context.Background(), SetupNamed(setup), 5)
			if err != nil {
				t.Fatal(err)
			}
			if granted != 4 || left != 1 {
				t.Fatalf("granted %d, on call %d", granted, left)
			}
		})
	}
}

func TestOtherErrorsAreNotRetried(t *testing.T) {
	ctx := context.Background()
	conn, err := Connect(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close(ctx)
	attempts := 0
	_, err = RunTransaction(ctx, conn, Retry, func(tx pgx.Tx, attempt int) (any, error) {
		attempts = attempt
		_, err := tx.Exec(ctx, "SELECT 1 / 0")
		return nil, err
	})
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.Code != "22012" || attempts != 1 {
		t.Fatalf("err %v after %d attempts", err, attempts)
	}
}

func TestGivesUpAfterMaxRetries(t *testing.T) {
	ctx := context.Background()
	conn, err := Connect(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close(ctx)
	if _, err := conn.Exec(ctx, "SET inject_retry_errors_enabled = true"); err != nil {
		t.Fatal(err)
	}
	attempts := 0
	opts := Options{Isolation: pgx.Serializable, MaxRetries: 3, BaseDelay: time.Millisecond, MaxDelay: time.Millisecond}
	_, err = RunTransaction(ctx, conn, opts, func(tx pgx.Tx, attempt int) (any, error) {
		attempts = attempt
		_, err := tx.Exec(ctx, "SELECT 1")
		return nil, err
	})
	if !IsRetryable(err) || attempts != 4 {
		t.Fatalf("err %v after %d attempts", err, attempts)
	}
}

// crdbpgx.ExecuteTx, from cockroach-go, is the retry helper the CockroachDB docs use for pgx.
// With its default policy it retries inside the transaction, from SAVEPOINT cockroach_restart.
func TestCockroachGoExecuteTxRetriesTheWriteSkew(t *testing.T) {
	ctx := context.Background()
	conns := make([]*pgx.Conn, 3)
	for i := range conns {
		c, err := Connect(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer c.Close(ctx)
		conns[i] = c
	}
	admin, betty, abe := conns[0], conns[1], conns[2]
	day, err := newDay(ctx, admin, []int{Abe, Betty})
	if err != nil {
		t.Fatal(err)
	}
	attempts, granted := 0, false
	err = crdbpgx.ExecuteTx(ctx, betty, pgx.TxOptions{IsoLevel: pgx.Serializable}, func(tx pgx.Tx) error {
		attempts++
		var hook func()
		if attempts == 1 {
			hook = func() {
				if _, err := Leave(ctx, abe, day, Abe, SetupNamed("serializable"), nil); err != nil {
					t.Error(err)
				}
			}
		}
		var err error
		granted, err = RequestLeave(ctx, tx, day, Betty, false, hook)
		return err
	})
	left, _ := onCall(ctx, admin, day)
	if err != nil || granted || attempts != 2 || left != 1 {
		t.Fatalf("err %v, granted %v, attempts %d, on call %d", err, granted, attempts, left)
	}
}
