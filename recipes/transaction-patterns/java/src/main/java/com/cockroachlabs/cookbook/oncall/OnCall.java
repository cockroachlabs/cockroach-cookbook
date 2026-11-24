package com.cockroachlabs.cookbook.oncall;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ThreadLocalRandom;

/** Request leave on CockroachDB without breaking the on-call rule. */
public final class OnCall {
  private OnCall() {}

  /** isolation is a java.sql.Connection TRANSACTION_ constant. maxRetries 0 runs fn once. */
  public record Options(int isolation, int maxRetries, long baseDelayMillis, long maxDelayMillis) {
    public static final Options RETRY =
        new Options(Connection.TRANSACTION_SERIALIZABLE, 10, 100, 3000);
  }

  @FunctionalInterface
  public interface TxFunction<T> {
    T apply(Connection conn, int attempt) throws SQLException;
  }

  /**
   * Run fn(conn, attempt) in one transaction; on SQLSTATE 40001, run it again from the start. fn
   * may only change the database, because it can run more than once. Any other error, including
   * 40003 (the commit's result is unknown), is thrown at once.
   */
  public static <T> T runTransaction(Connection conn, Options opts, TxFunction<T> fn)
      throws SQLException {
    conn.setAutoCommit(false);
    conn.setTransactionIsolation(opts.isolation());
    for (int attempt = 1; ; attempt++) {
      try {
        T result = fn.apply(conn, attempt);
        conn.commit();
        return result;
      } catch (SQLException e) {
        conn.rollback();
        if (!"40001".equals(e.getSQLState()) || attempt > opts.maxRetries()) {
          throw e;
        }
        long delay = Math.min(opts.maxDelayMillis(), opts.baseDelayMillis() << (attempt - 1));
        long jitter = ThreadLocalRandom.current().nextLong(opts.baseDelayMillis() + 1);
        try {
          Thread.sleep(delay + jitter);
        } catch (InterruptedException interrupted) {
          Thread.currentThread().interrupt();
          throw e;
        }
      }
    }
  }

  /**
   * Take doctorId off call on day if another doctor stays on call. Returns true if granted. lock
   * reads the day's rows with FOR UPDATE, which READ COMMITTED needs to keep the rule. afterRead,
   * if not null, runs between the read and the write: the demo and tests use it to start the other
   * doctor's request at exactly that moment.
   */
  public static boolean requestLeave(
      Connection conn, LocalDate day, int doctorId, boolean lock, Runnable afterRead)
      throws SQLException {
    String sql = "SELECT doctor_id, on_call FROM schedules WHERE day = ? ORDER BY doctor_id";
    if (lock) {
      sql += " FOR UPDATE";
    }
    Set<Integer> onCall = new HashSet<>();
    try (PreparedStatement read = conn.prepareStatement(sql)) {
      read.setObject(1, day);
      try (ResultSet rows = read.executeQuery()) {
        while (rows.next()) {
          if (rows.getBoolean("on_call")) {
            onCall.add(rows.getInt("doctor_id"));
          }
        }
      }
    }
    if (afterRead != null) {
      afterRead.run();
    }
    if (!onCall.contains(doctorId) || onCall.size() < 2) {
      return false;
    }
    try (PreparedStatement write =
        conn.prepareStatement(
            "UPDATE schedules SET on_call = false WHERE day = ? AND doctor_id = ?")) {
      write.setObject(1, day);
      write.setInt(2, doctorId);
      write.executeUpdate();
    }
    return true;
  }
}
