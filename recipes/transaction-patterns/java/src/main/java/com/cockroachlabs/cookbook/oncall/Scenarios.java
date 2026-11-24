package com.cockroachlabs.cookbook.oncall;

import java.io.IOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** The races the demo prints and the tests check, the same in every language of this project. */
public final class Scenarios {
  private Scenarios() {}

  public static final int ABE = 1;
  public static final int BETTY = 2;
  private static final String DEFAULT_URL =
      "postgresql://root@localhost:26257/txn_patterns?sslmode=disable";

  /** One way of running the request: isolation, FOR UPDATE, retry on 40001. */
  public record Setup(int isolation, boolean lock, boolean retry) {}

  public static final Map<String, Setup> SETUPS =
      Map.of(
          "read-committed", new Setup(Connection.TRANSACTION_READ_COMMITTED, false, false),
          "serializable", new Setup(Connection.TRANSACTION_SERIALIZABLE, false, false),
          "serializable-retry", new Setup(Connection.TRANSACTION_SERIALIZABLE, false, true),
          "read-committed-for-update", new Setup(Connection.TRANSACTION_READ_COMMITTED, true, false));

  public static final List<String> ORDER =
      List.of("read-committed", "serializable", "serializable-retry", "read-committed-for-update");

  /** result is "granted", "declined" or "40001". */
  public record Outcome(String result, int attempts) {}

  public record TwoDoctors(Outcome abe, Outcome betty, int onCall) {}

  /** Opens DATABASE_URL, a postgresql:// URL, with the PostgreSQL JDBC driver. */
  public static Connection connect() throws SQLException {
    String env = System.getenv("DATABASE_URL");
    URI url = URI.create(env == null || env.isEmpty() ? DEFAULT_URL : env);
    Properties props = new Properties();
    if (url.getUserInfo() != null) {
      String[] user = url.getUserInfo().split(":", 2);
      props.setProperty("user", user[0]);
      if (user.length == 2) {
        props.setProperty("password", user[1]);
      }
    }
    String jdbc = "jdbc:postgresql://" + url.getHost() + ":" + url.getPort() + url.getPath();
    if (url.getQuery() != null) {
      jdbc += "?" + url.getQuery();
    }
    return DriverManager.getConnection(jdbc, props);
  }

  public static void applySchema(Connection conn) throws SQLException, IOException {
    try (Statement st = conn.createStatement()) {
      st.execute(Files.readString(Path.of("..", "schema.sql")));
    }
  }

  /** A day no other run uses, with every one of doctors on call. */
  static LocalDate newDay(Connection conn, List<Integer> doctors) throws SQLException {
    LocalDate day = LocalDate.of(2100, 1, 1).plusDays(ThreadLocalRandom.current().nextInt(2_500_000));
    try (PreparedStatement ps =
        conn.prepareStatement("INSERT INTO schedules (day, doctor_id, on_call) VALUES (?, ?, true)")) {
      for (int doctor : doctors) {
        ps.setObject(1, day);
        ps.setInt(2, doctor);
        ps.executeUpdate();
      }
    }
    return day;
  }

  static int onCall(Connection conn, LocalDate day) throws SQLException {
    try (PreparedStatement ps =
        conn.prepareStatement("SELECT count(*) FROM schedules WHERE day = ? AND on_call")) {
      ps.setObject(1, day);
      try (ResultSet rs = ps.executeQuery()) {
        rs.next();
        return rs.getInt(1);
      }
    }
  }

  /** One doctor's request. */
  public static Outcome leave(
      Connection conn, LocalDate day, int doctor, String setup, Runnable afterRead)
      throws SQLException {
    Setup s = SETUPS.get(setup);
    OnCall.Options opts = new OnCall.Options(s.isolation(), s.retry() ? 10 : 0, 10, 3000);
    int[] attempts = {0};
    try {
      boolean granted =
          OnCall.runTransaction(
              conn,
              opts,
              (c, attempt) -> {
                attempts[0] = attempt;
                return OnCall.requestLeave(c, day, doctor, s.lock(), attempt == 1 ? afterRead : null);
              });
      return new Outcome(granted ? "granted" : "declined", attempts[0]);
    } catch (SQLException e) {
      if ("40001".equals(e.getSQLState())) {
        return new Outcome("40001", attempts[0]);
      }
      throw e;
    }
  }

  /**
   * Betty reads the schedule, then Abe's whole request runs, then Betty decides and writes. Abe
   * runs in another thread so that, when Betty holds FOR UPDATE locks, he can wait for her.
   */
  public static TwoDoctors twoDoctors(String setup) throws Exception {
    ExecutorService abeThread = Executors.newSingleThreadExecutor();
    try (Connection admin = connect();
        Connection betty = connect();
        Connection abe = connect()) {
      LocalDate day = newDay(admin, List.of(ABE, BETTY));
      List<Future<Outcome>> abeRequest = new ArrayList<>();
      Runnable abeRequests =
          () -> {
            abeRequest.add(abeThread.submit(() -> leave(abe, day, ABE, setup, null)));
            try { // returns at once, unless Abe is waiting for Betty's locks
              abeRequest.get(0).get(1, TimeUnit.SECONDS);
            } catch (TimeoutException waiting) {
              // Abe is blocked; Betty goes on and commits
            } catch (Exception e) {
              throw new IllegalStateException(e);
            }
          };
      Outcome bettyOutcome = leave(betty, day, BETTY, setup, abeRequests);
      return new TwoDoctors(abeRequest.get(0).get(), bettyOutcome, onCall(admin, day));
    } finally {
      abeThread.shutdownNow();
    }
  }

  /** Every doctor asks for the same day off at once. Returns {granted, still on call}. */
  public static int[] crowd(String setup, int doctors) throws Exception {
    try (Connection admin = connect()) {
      List<Integer> ids = new ArrayList<>();
      for (int i = 1; i <= doctors; i++) {
        ids.add(i);
      }
      LocalDate day = newDay(admin, ids);
      ExecutorService pool = Executors.newFixedThreadPool(doctors);
      try {
        List<Future<Outcome>> outcomes = new ArrayList<>();
        for (int doctor : ids) {
          outcomes.add(
              pool.submit(
                  () -> {
                    try (Connection conn = connect()) {
                      return leave(conn, day, doctor, setup, null);
                    }
                  }));
        }
        int granted = 0;
        for (Future<Outcome> o : outcomes) {
          if (o.get().result().equals("granted")) {
            granted++;
          }
        }
        return new int[] {granted, onCall(admin, day)};
      } finally {
        pool.shutdownNow();
      }
    }
  }
}
