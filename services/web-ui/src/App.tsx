import { useCallback, useEffect, useState } from "react";
import { BarChart3, Shield, TrendingUp } from "lucide-react";
import {
  ApiClientError,
  getAlertTrends,
  getAppBreakdown,
  getCategoryBreakdown,
  getDailyTrends,
  getDevices,
  getFocusInsights,
  getRawEvents,
  getReady,
} from "./api/client";
import { AlertTrendsChart } from "./components/AlertTrendsChart";
import { AppBreakdownTable } from "./components/AppBreakdownTable";
import { CategoryBarChart, type CategoryScope } from "./components/CategoryBarChart";
import { DailyTrendChart } from "./components/DailyTrendChart";
import { FilterBar, type RangePreset } from "./components/FilterBar";
import { FocusInsightsHeader } from "./components/FocusInsightsHeader";
import { KpiCards } from "./components/KpiCards";
import { LiveAlertsPanel } from "./components/LiveAlertsPanel";
import { MitigationPlaybook } from "./components/MitigationPlaybook";
import { RawSessionDrawer } from "./components/RawSessionDrawer";
import type {
  AlertTrendsResponse,
  AppBreakdownItem,
  CategoryBreakdownItem,
  DailyTrendPoint,
  DeviceItem,
  FocusInsightsResponse,
  RawEventDrilldownItem,
} from "./types/api";
import { shiftIsoDate, todayTaipeiIso } from "./utils/format";

type DashboardTab = "overview" | "insights";

export default function App() {
  const defaultTo = todayTaipeiIso();
  const defaultFrom = shiftIsoDate(defaultTo, -6);

  const [activeTab, setActiveTab] = useState<DashboardTab>("overview");
  const [preset, setPreset] = useState<RangePreset>("7d");
  const [fromDate, setFromDate] = useState<string>(defaultFrom);
  const [toDate, setToDate] = useState<string>(defaultTo);
  const [deviceId, setDeviceId] = useState<string>("");

  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [apiHealthy, setApiHealthy] = useState<boolean | null>(null);

  const [trends, setTrends] = useState<DailyTrendPoint[]>([]);
  const [categories, setCategories] = useState<CategoryBreakdownItem[]>([]);
  const [totalDurationSec, setTotalDurationSec] = useState<number>(0);
  const [alertTrends, setAlertTrends] = useState<AlertTrendsResponse | null>(null);
  const [focusInsights, setFocusInsights] = useState<FocusInsightsResponse | null>(null);

  const [selectedDate, setSelectedDate] = useState<string>(defaultTo);
  const [detailScope, setDetailScope] = useState<CategoryScope>("range");
  const [dayCategories, setDayCategories] = useState<CategoryBreakdownItem[]>([]);
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);

  const [apps, setApps] = useState<AppBreakdownItem[]>([]);
  const [appsTotal, setAppsTotal] = useState<number>(0);

  const [selectedApp, setSelectedApp] = useState<AppBreakdownItem | null>(null);
  const [rawEvents, setRawEvents] = useState<RawEventDrilldownItem[]>([]);
  const [rawTotal, setRawTotal] = useState<number>(0);

  const [loadingRange, setLoadingRange] = useState<boolean>(false);
  const [loadingApps, setLoadingApps] = useState<boolean>(false);
  const [loadingRaw, setLoadingRaw] = useState<boolean>(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [drawerError, setDrawerError] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        await getReady();
        setApiHealthy(true);
      } catch {
        setApiHealthy(false);
      }
      try {
        const res = await getDevices();
        setDevices(res.items);
      } catch {
        // handled by range fetch error state
      }
    })();
  }, []);

  const loadRangeData = useCallback(async () => {
    setLoadingRange(true);
    setErrorBanner(null);
    try {
      const rangeArgs = { from: fromDate, to: toDate, deviceId: deviceId || undefined };
      const [trendsRes, catsRes, alertTrendsRes, insightsRes] = await Promise.all([
        getDailyTrends(rangeArgs),
        getCategoryBreakdown(rangeArgs),
        getAlertTrends(rangeArgs),
        getFocusInsights(rangeArgs),
      ]);
      setTrends(trendsRes.items);
      setCategories(catsRes.items);
      setTotalDurationSec(catsRes.total_duration_sec);
      setAlertTrends(alertTrendsRes);
      setFocusInsights(insightsRes);

      if (trendsRes.items.length > 0) {
        setSelectedDate((prev) => {
          const exists = trendsRes.items.some((pt) => pt.metric_date === prev);
          return exists ? prev : trendsRes.items[trendsRes.items.length - 1].metric_date;
        });
      } else {
        setSelectedDate(toDate);
      }
    } catch (err) {
      if (err instanceof ApiClientError) {
        setErrorBanner(`${err.code}: ${err.message}`);
      } else {
        setErrorBanner("Failed to reach FocusShield API. Verify the backend is running.");
      }
      setTrends([]);
      setCategories([]);
      setTotalDurationSec(0);
      setAlertTrends(null);
      setFocusInsights(null);
    } finally {
      setLoadingRange(false);
    }
  }, [fromDate, toDate, deviceId]);

  useEffect(() => {
    void loadRangeData();
  }, [loadRangeData]);

  useEffect(() => {
    if (detailScope === "day" && !selectedDate) return;
    setLoadingApps(true);
    void (async () => {
      try {
        const appArgs =
          detailScope === "day"
            ? {
                date: selectedDate,
                deviceId: deviceId || undefined,
                category: selectedCategory ?? undefined,
                limit: 50,
                offset: 0,
              }
            : {
                from: fromDate,
                to: toDate,
                deviceId: deviceId || undefined,
                category: selectedCategory ?? undefined,
                limit: 50,
                offset: 0,
              };
        const [appsRes, dayCatsRes] = await Promise.all([
          getAppBreakdown(appArgs),
          selectedDate
            ? getCategoryBreakdown({
                from: selectedDate,
                to: selectedDate,
                deviceId: deviceId || undefined,
              })
            : Promise.resolve(null),
        ]);
        setApps(appsRes.items);
        setAppsTotal(appsRes.total);
        if (dayCatsRes) {
          setDayCategories(dayCatsRes.items);
        }
      } catch (err) {
        if (err instanceof ApiClientError) {
          setErrorBanner(`${err.code}: ${err.message}`);
        }
        setApps([]);
        setAppsTotal(0);
        setDayCategories([]);
      } finally {
        setLoadingApps(false);
      }
    })();
  }, [detailScope, selectedDate, fromDate, toDate, deviceId, selectedCategory]);

  useEffect(() => {
    if (!selectedApp) return;
    setLoadingRaw(true);
    setDrawerError(null);
    void (async () => {
      try {
        const rawArgs =
          detailScope === "day"
            ? {
                date: selectedDate || selectedApp.metric_date,
                deviceId: selectedApp.device_id,
                appName: selectedApp.app_name,
                limit: 100,
                offset: 0,
              }
            : {
                from: fromDate,
                to: toDate,
                deviceId: selectedApp.device_id,
                appName: selectedApp.app_name,
                limit: 100,
                offset: 0,
              };
        const res = await getRawEvents(rawArgs);
        setRawEvents(res.items);
        setRawTotal(res.total);
      } catch (err) {
        if (err instanceof ApiClientError) {
          setDrawerError(`${err.code}: ${err.message}`);
        } else {
          setDrawerError("Failed to query ClickHouse drill-down endpoint.");
        }
        setRawEvents([]);
        setRawTotal(0);
      } finally {
        setLoadingRaw(false);
      }
    })();
  }, [selectedApp, detailScope, selectedDate, fromDate, toDate]);

  const handleSelectPreset = (nextPreset: "7d" | "14d" | "30d") => {
    const days = nextPreset === "7d" ? 6 : nextPreset === "14d" ? 13 : 29;
    const end = todayTaipeiIso();
    setPreset(nextPreset);
    setToDate(end);
    setFromDate(shiftIsoDate(end, -days));
    setDetailScope("range");
  };

  const handleSelectDate = (metricDate: string) => {
    if (detailScope === "day" && selectedDate === metricDate) {
      setDetailScope("range");
      return;
    }
    setSelectedDate(metricDate);
    setDetailScope("day");
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
              <Shield className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-slate-900">FocusShield</h1>
              <p className="text-xs text-slate-500">
                Screen Time DataHub • Redpanda Live Alerts + PostgreSQL Rollups + ClickHouse Drill-down
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700">
              Asia/Taipei (UTC+8)
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700">
              <span
                className={`h-2 w-2 rounded-full ${
                  apiHealthy === true
                    ? "bg-emerald-500"
                    : apiHealthy === false
                      ? "bg-rose-500"
                      : "bg-amber-400"
                }`}
              />
              {apiHealthy === true
                ? "API Ready"
                : apiHealthy === false
                  ? "API Offline"
                  : "Checking..."}
            </span>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <nav
            aria-label="Dashboard sections"
            className="inline-flex rounded-xl border border-slate-200 bg-white p-1 shadow-sm"
          >
            <button
              type="button"
              onClick={() => setActiveTab("overview")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                activeTab === "overview"
                  ? "bg-indigo-600 text-white shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              Overview
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("insights")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                activeTab === "insights"
                  ? "bg-indigo-600 text-white shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <TrendingUp className="h-3.5 w-3.5" />
              Alerts &amp; Insights
              {alertTrends && alertTrends.total_alerts > 0 && (
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                    activeTab === "insights"
                      ? "bg-indigo-500 text-white"
                      : "bg-slate-100 text-slate-700"
                  }`}
                >
                  {alertTrends.total_alerts}
                </span>
              )}
            </button>
          </nav>
        </div>

        <FilterBar
          preset={preset}
          fromDate={fromDate}
          toDate={toDate}
          deviceId={deviceId}
          devices={devices}
          loading={loadingRange}
          onSelectPreset={handleSelectPreset}
          onChangeFrom={(val) => {
            setPreset("custom");
            setFromDate(val);
            setDetailScope("range");
          }}
          onChangeTo={(val) => {
            setPreset("custom");
            setToDate(val);
            setDetailScope("range");
          }}
          onChangeDevice={setDeviceId}
          onRefresh={() => void loadRangeData()}
        />

        {errorBanner && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-700">
            {errorBanner}
          </div>
        )}

        {activeTab === "overview" ? (
          <>
            <KpiCards
              trends={trends}
              categories={categories}
              totalDurationSec={totalDurationSec}
            />

            <LiveAlertsPanel deviceId={deviceId || undefined} />

            <section className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              <DailyTrendChart
                items={trends}
                selectedDate={selectedDate}
                isDayScoped={detailScope === "day"}
                onSelectDate={handleSelectDate}
                onClearDayScope={() => setDetailScope("range")}
              />
              <CategoryBarChart
                items={detailScope === "day" ? dayCategories : categories}
                scope={detailScope}
                selectedDate={selectedDate}
                rangeLabel={`${fromDate} to ${toDate}`}
                selectedCategory={selectedCategory}
                onChangeScope={setDetailScope}
                onToggleCategory={(cat) =>
                  setSelectedCategory((prev) => (prev === cat ? null : cat))
                }
              />
            </section>

            <AppBreakdownTable
              scope={detailScope}
              metricDate={selectedDate}
              rangeLabel={`${fromDate} to ${toDate}`}
              selectedCategory={selectedCategory}
              items={apps}
              total={appsTotal}
              loading={loadingApps}
              onChangeScope={setDetailScope}
              onClearCategory={() => setSelectedCategory(null)}
              onSelectApp={setSelectedApp}
            />
          </>
        ) : (
          <>
            <FocusInsightsHeader trends={alertTrends} insights={focusInsights} />
            <AlertTrendsChart trends={alertTrends} loading={loadingRange} />
            <MitigationPlaybook
              recommendations={focusInsights?.recommendations ?? []}
              loading={loadingRange}
            />
          </>
        )}
      </main>

      <RawSessionDrawer
        selectedApp={selectedApp}
        scopeLabel={detailScope === "day" ? selectedDate : `${fromDate} to ${toDate}`}
        showEventDate={detailScope === "range"}
        events={rawEvents}
        total={rawTotal}
        loading={loadingRaw}
        error={drawerError}
        onClose={() => setSelectedApp(null)}
      />
    </div>
  );
}
