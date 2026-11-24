// Command demo runs the two-doctor race in each setup and prints who got leave. Uses DATABASE_URL.
package main

import (
	"context"
	"fmt"
	"log"

	oncall "github.com/cockroachlabs/cockroach-cookbook/recipes/transaction-patterns/go"
)

func main() {
	ctx := context.Background()
	conn, err := oncall.Connect(ctx)
	if err != nil {
		log.Fatal(err)
	}
	if err := oncall.ApplySchema(ctx, conn); err != nil {
		log.Fatal(err)
	}
	conn.Close(ctx)
	for _, s := range oncall.Setups {
		r, err := oncall.TwoDoctors(ctx, s)
		if err != nil {
			log.Fatal(err)
		}
		fmt.Printf("%-26s Abe %-8s Betty %-8s (attempts %d)  on call: %d\n", s.Name, r.Abe.Result, r.Betty.Result, r.Betty.Attempts, r.OnCall)
	}
}
