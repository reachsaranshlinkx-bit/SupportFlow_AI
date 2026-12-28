import assert from "node:assert/strict";
import { test } from "node:test";

import {
  computeAnalyticsDateRange,
  formatAnalyticsApiError,
  formatResponseDuration,
} from "./analytics-helpers";

test("computeAnalyticsDateRange computes inclusive UTC date ranges", () => {
  const fixed = new Date("2026-12-28T12:00:00Z");
  assert.deepEqual(computeAnalyticsDateRange("7d", fixed), {
    startDate: "2026-12-22",
    endDate: "2026-12-28",
  });
  assert.deepEqual(computeAnalyticsDateRange("30d", fixed), {
    startDate: "2026-11-29",
    endDate: "2026-12-28",
  });
});

test("formatResponseDuration formats seconds, minutes, and null safely", () => {
  assert.equal(formatResponseDuration(null), "—");
  assert.equal(formatResponseDuration(42), "42s");
  assert.equal(formatResponseDuration(120), "2m");
  assert.equal(formatResponseDuration(125.4), "2m 5s");
});

test("formatAnalyticsApiError maps 401, 403, 422 and network errors safely", () => {
  assert.ok(formatAnalyticsApiError({ status: 401 }).includes("sign in"));
  assert.ok(formatAnalyticsApiError({ status: 403 }).includes("permission"));
  assert.ok(formatAnalyticsApiError({ status: 422 }).includes("date range"));
  assert.ok(formatAnalyticsApiError({ status: 0 }).includes("Network error"));
});
