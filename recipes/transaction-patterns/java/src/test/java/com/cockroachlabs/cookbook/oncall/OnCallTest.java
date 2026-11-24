package com.cockroachlabs.cookbook.oncall;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.cockroachlabs.cookbook.oncall.Scenarios.Outcome;
import com.cockroachlabs.cookbook.oncall.Scenarios.TwoDoctors;
import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class OnCallTest {
  @BeforeAll
  static void schema() throws Exception {
    try (Connection conn = Scenarios.connect()) {
      Scenarios.applySchema(conn);
    }
  }

  @Test
  void readCommittedAllowsWriteSkew() throws Exception {
    TwoDoctors r = Scenarios.twoDoctors("read-committed");
    assertEquals("granted", r.abe().result());
    assertEquals("granted", r.betty().result());
    assertEquals(0, r.onCall());
  }

  @Test
  void serializableRejectsTheSecondWriter() throws Exception {
    TwoDoctors r = Scenarios.twoDoctors("serializable");
    assertEquals("granted", r.abe().result());
    assertEquals(new Outcome("40001", 1), r.betty());
    assertEquals(1, r.onCall());
  }

  @Test
  void retryRereadsAndDeclines() throws Exception {
    TwoDoctors r = Scenarios.twoDoctors("serializable-retry");
    assertEquals("granted", r.abe().result());
    assertEquals(new Outcome("declined", 2), r.betty());
    assertEquals(1, r.onCall());
  }

  @Test
  void forUpdateKeepsTheRuleAtReadCommitted() throws Exception {
    TwoDoctors r = Scenarios.twoDoctors("read-committed-for-update");
    assertEquals(new Outcome("granted", 1), r.betty());
    assertEquals(new Outcome("declined", 1), r.abe());
    assertEquals(1, r.onCall());
  }

  @ParameterizedTest
  @ValueSource(strings = {"serializable-retry", "read-committed-for-update"})
  void fiveDoctorsAtOnceLeaveOneOnCall(String setup) throws Exception {
    assertArrayEquals(new int[] {4, 1}, Scenarios.crowd(setup, 5));
  }

  @Test
  void otherErrorsAreNotRetried() throws Exception {
    List<Integer> attempts = new ArrayList<>();
    try (Connection conn = Scenarios.connect()) {
      SQLException e =
          assertThrows(
              SQLException.class,
              () ->
                  OnCall.runTransaction(
                      conn,
                      OnCall.Options.RETRY,
                      (c, n) -> {
                        attempts.add(n);
                        try (Statement st = c.createStatement()) {
                          return st.execute("SELECT 1 / 0");
                        }
                      }));
      assertEquals("22012", e.getSQLState());
    }
    assertEquals(List.of(1), attempts);
  }

  @Test
  void givesUpAfterMaxRetries() throws Exception {
    List<Integer> attempts = new ArrayList<>();
    try (Connection conn = Scenarios.connect()) {
      try (Statement st = conn.createStatement()) {
        st.execute("SET inject_retry_errors_enabled = true");
      }
      OnCall.Options opts = new OnCall.Options(Connection.TRANSACTION_SERIALIZABLE, 3, 1, 1);
      SQLException e =
          assertThrows(
              SQLException.class,
              () ->
                  OnCall.runTransaction(
                      conn,
                      opts,
                      (c, n) -> {
                        attempts.add(n);
                        try (Statement st = c.createStatement()) {
                          return st.execute("SELECT 1");
                        }
                      }));
      assertEquals("40001", e.getSQLState());
    }
    assertEquals(List.of(1, 2, 3, 4), attempts);
  }
}
