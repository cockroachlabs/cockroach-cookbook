package com.cockroachlabs.cookbook.oncall;

import java.sql.Connection;

/** Runs the two-doctor race in each setup and prints who got leave. Uses DATABASE_URL. */
public final class Demo {
  private Demo() {}

  public static void main(String[] args) throws Exception {
    try (Connection conn = Scenarios.connect()) {
      Scenarios.applySchema(conn);
    }
    for (String setup : Scenarios.ORDER) {
      Scenarios.TwoDoctors r = Scenarios.twoDoctors(setup);
      System.out.printf(
          "%-26s Abe %-8s Betty %-8s (attempts %d)  on call: %d%n",
          setup, r.abe().result(), r.betty().result(), r.betty().attempts(), r.onCall());
    }
  }
}
