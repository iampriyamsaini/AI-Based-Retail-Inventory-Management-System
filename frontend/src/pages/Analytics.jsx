
import React, { useState, useMemo, useEffect } from 'react';
import { useApp } from '../context/AppContext';
import { analyticsService } from '../services/api';
import { formatCurrency, makeZonedPartsReader } from '../utils/formatters';
import {
  TrendingUp,
  TrendingDown,
  Activity,
  CheckCircle2,
  RotateCcw
} from 'lucide-react';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  BarChart,
  Bar,
  Cell,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid
} from 'recharts';

export const Analytics = () => {
  const { sales, products, returns, settings, addToast, salesSummary } = useApp();

  const [timeframe, setTimeframe] = useState('monthly');
  const [anomalies, setAnomalies] = useState([]);
  const [anomaliesLoading, setAnomaliesLoading] = useState(true);
  const [hasSufficientAnomalyData, setHasSufficientAnomalyData] = useState(true);

  useEffect(() => {
    let cancelled = false;

    const loadAnomalies = async () => {
      try {
        setAnomaliesLoading(true);
        const response = await analyticsService.getAnomalies();

        if (!cancelled) {
          setAnomalies(response.data?.anomalies || []);
          if (typeof response.data?.hasSufficientData === 'boolean') {
            setHasSufficientAnomalyData(response.data.hasSufficientData);
          }
        }
      } catch (error) {
        if (!cancelled) {
          addToast('Unable to load unusual sales activity.', 'error');
        }
      } finally {
        if (!cancelled) {
          setAnomaliesLoading(false);
        }
      }
    };

    loadAnomalies();

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Refund-adjusted revenue trend for the active horizon. Every bucket comes
  // from the same server-side figures as the KPI cards and the Dashboard, so
  // Sales Analytics can never disagree with the rest of the app.
  const trendData = useMemo(() => {
    const parseDateTime = (value) => {
      if (!value) return null;

      if (value instanceof Date) return value;

      const text = String(value);

      const normalized = text.includes('T')
        ? text
        : text.length === 10
          ? `${text}T00:00:00`
          : `${text.replace(' ', 'T')}:00`;

      const withZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(normalized)
        ? normalized
        : `${normalized}Z`;

      const parsed = new Date(withZone);

      return Number.isNaN(parsed.getTime()) ? null : parsed;
    };

    const round2 = (value) => Math.round(value * 100) / 100;

    // Today — hourly gross sales against refunds completed today.
    if (timeframe === 'daily') {
      const buckets = Array.from({ length: 24 }, (_, hour) => ({
        label: `${String(hour).padStart(2, '0')}:00`,
        revenue: 0,
        gross: 0,
        refunds: 0,
        transactions: 0
      }));

      // "Today" and the hourly buckets are evaluated in the business's own
      // timezone (from the signed-in profile), not the browser's, so the
      // hourly chart cannot be shifted by the device's clock.
      const toParts = makeZonedPartsReader();
      const today = toParts(new Date());

      const isToday = (date) => {
        if (!date || !today) return false;

        const parts = toParts(date);

        return !!parts
          && parts.year === today.year
          && parts.month === today.month
          && parts.day === today.day;
      };

      sales.forEach(sale => {
        const date = parseDateTime(sale.date);

        if (!isToday(date)) return;

        const bucket = buckets[toParts(date).hour];

        bucket.gross += Number(sale.total) || 0;
        bucket.transactions += 1;
      });

      returns.forEach(record => {
        if (record.refundStatus !== 'Refunded' || !record.refundCompletedAt) return;

        const date = parseDateTime(record.refundCompletedAt);

        if (!isToday(date)) return;

        buckets[toParts(date).hour].refunds += Number(record.refundAmount) || 0;
      });

      return buckets.map(bucket => ({
        ...bucket,
        revenue: round2(bucket.gross - bucket.refunds)
      }));
    }

    // Weekly / Monthly / Yearly — straight from the server-side series.
    const series = timeframe === 'weekly'
      ? (salesSummary?.daily || []).map(entry => ({
          label: new Date(`${entry.date}T00:00:00`).toLocaleDateString('en-IN', {
            weekday: 'short'
          }),
          gross: Number(entry.grossSales || 0),
          refunds: Number(entry.completedRefunds || 0),
          revenue: Number(entry.netSales || 0)
        }))
      : timeframe === 'yearly'
        ? (salesSummary?.yearly || []).map(entry => ({
            label: String(entry.year),
            gross: Number(entry.grossSales || 0),
            refunds: Number(entry.completedRefunds || 0),
            revenue: Number(entry.netSales || 0)
          }))
        : (salesSummary?.monthly || []).map(entry => ({
            label: new Date(`${entry.month}-01T00:00:00`).toLocaleDateString('en-IN', {
              month: 'short'
            }),
            gross: Number(entry.grossSales || 0),
            refunds: Number(entry.completedRefunds || 0),
            revenue: Number(entry.netSales || 0)
          }));

    return series;
  }, [sales, returns, salesSummary, timeframe]);

  // Best Selling vs Least Selling Products
  const productPerformances = useMemo(() => {
    const counts = {};

    sales.forEach(sale => {
      (sale.items || []).forEach(item => {
        const productId = item.productId;

        if (productId) {
          counts[productId] =
            (counts[productId] || 0) + Number(item.quantity || 0);
        }
      });
    });

    const list = products.map(product => {
      const sellingPrice = Number(product.sellingPrice) || 0;
      const purchasePrice = Number(product.purchasePrice) || 0;

      const margin = sellingPrice > 0
        ? ((sellingPrice - purchasePrice) / sellingPrice) * 100
        : 0;

      return {
        id: product.id,
        name: product.name,
        category: product.category,
        unitsSold: counts[product.id] || 0,
        stock: Number(product.currentStock) || 0,
        margin: margin.toFixed(1)
      };
    });

    list.sort((a, b) => b.unitsSold - a.unitsSold);

    return {
      best: list.slice(0, 5),
      least: list.slice(-5).reverse()
    };
  }, [sales, products]);








  // Refund-adjusted financial figures for the active timeframe.
  //
  // Gross Sales  = invoice value recorded in the period.
  // Completed Refunds = refunds whose status became "Refunded" in the period
  //                     (dated by refundCompletedAt, never the invoice date).
  // Net Sales    = Gross Sales - Completed Refunds.
  // Wastage Loss = inventory cost of damaged/expired stock written off, an
  //                expense tracked separately from revenue.
  //
  // All four come from the same server-side summary the Dashboard uses, so a
  // pending or rejected refund never reduces revenue and the two pages can
  // never disagree.
  const financialSummary = useMemo(() => {
    const periodKey = timeframe === 'daily' ? 'today' : timeframe;
    const period = salesSummary?.periods?.[periodKey] || {};

    const round2 = (value) => Math.round(value * 100) / 100;

    const grossSales = Number(period.grossSales || 0);
    const completedRefunds = Number(period.completedRefunds || 0);
    const netSales = Number(period.netSales ?? grossSales - completedRefunds);
    const wastageLoss = Number(period.wastageLoss || 0);

    return {
      grossSales: round2(grossSales),
      completedRefunds: round2(completedRefunds),
      netSales: round2(netSales),
      wastageLoss: round2(wastageLoss),
      returnRate: grossSales > 0 ? (completedRefunds / grossSales) * 100 : 0
    };
  }, [salesSummary, timeframe]);




  // Category-wise Sales - Actual MongoDB Data
  const categorySalesData = useMemo(() => {
    const productCategories = new Map();

    products.forEach(product => {
      productCategories.set(
        product.id,
        product.category || 'Uncategorized'
      );
    });

    const categoryRevenue = {};

    sales.forEach(sale => {
      (sale.items || []).forEach(item => {
        const category =
          productCategories.get(item.productId) || 'Uncategorized';

        const revenue = Number(
          item.total ?? (Number(item.quantity || 0) * Number(item.price || 0))
        ) || 0;

        categoryRevenue[category] =
          (categoryRevenue[category] || 0) + revenue;
      });
    });

    return Object.entries(categoryRevenue)
      .map(([name, value]) => ({ name, value }))
      .sort((a, b) => b.value - a.value);
  }, [sales, products]);

  const CATEGORY_COLORS = [
    '#3b82f6',
    '#10b981',
    '#f59e0b',
    '#8b5cf6',
    '#ec4899',
    '#06b6d4'
  ];








  const handleVerifyAnomaly = async (id) => {
    try {
      await analyticsService.acknowledgeAnomaly(id);
      setAnomalies(prev => prev.filter(anomaly => anomaly.id !== id));
    } catch (error) {
      addToast('Unable to acknowledge this anomaly.', 'error');
    }
  };

  return (
    <div className="space-y-6">

      {/* Header & Timeframe Switcher */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">
            Business Intelligence & Analytics
          </h2>

          <p className="text-xs text-slate-500 dark:text-slate-400">
            Multi-period revenue metrics, product velocity matrices and demand anomaly detection
          </p>
        </div>

        <div className="flex items-center bg-slate-100 dark:bg-slate-800 p-1 rounded-xl border border-slate-200 dark:border-slate-700 text-xs font-bold self-start sm:self-auto">
          {['daily', 'weekly', 'monthly', 'yearly'].map(t => (
            <button
              key={t}
              onClick={() => setTimeframe(t)}
              className={`px-3 py-1.5 rounded-lg capitalize transition-colors ${
                timeframe === t
                  ? 'bg-white dark:bg-slate-700 text-blue-600 dark:text-blue-400 shadow-xs'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              {t} View
            </button>
          ))}
        </div>
      </div>

      {/* Gross Sales / Completed Refunds / Net Sales / Wastage Loss */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <div className="flex items-center gap-2">
            <TrendingUp className="w-3.5 h-3.5 text-emerald-600" />
            <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider">Gross Sales</span>
          </div>
          <span className="text-xl font-bold text-slate-900 dark:text-white mt-1 block">
            {formatCurrency(financialSummary.grossSales, settings.store.currency)}
          </span>
          <span className="text-[10px] text-slate-400">before completed refunds</span>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <div className="flex items-center gap-2">
            <RotateCcw className="w-3.5 h-3.5 text-rose-600" />
            <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider">Completed Refunds</span>
          </div>
          <span className="text-xl font-bold text-rose-600 dark:text-rose-400 mt-1 block">
            − {formatCurrency(financialSummary.completedRefunds, settings.store.currency)}
          </span>
          <span className="text-[10px] text-slate-400">
            {financialSummary.returnRate.toFixed(1)}% of gross sales
          </span>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <div className="flex items-center gap-2">
            <Activity className="w-3.5 h-3.5 text-blue-600" />
            <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider">Net Sales</span>
          </div>
          <span className="text-xl font-bold text-slate-900 dark:text-white mt-1 block">
            {formatCurrency(financialSummary.netSales, settings.store.currency)}
          </span>
          <span className="text-[10px] text-slate-400">gross sales − completed refunds</span>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <div className="flex items-center gap-2">
            <TrendingDown className="w-3.5 h-3.5 text-amber-600" />
            <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider">Wastage Loss</span>
          </div>
          <span className="text-xl font-bold text-amber-600 dark:text-amber-400 mt-1 block">
            {formatCurrency(financialSummary.wastageLoss, settings.store.currency)}
          </span>
          <span className="text-[10px] text-slate-400">inventory cost, tracked separately</span>
        </div>
      </div>

      {/* Revenue Trend Chart */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">

        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-white capitalize">
              {timeframe} Revenue & Growth Trajectory
            </h3>

            <p className="text-xs text-slate-400">
              Net Sales = Gross Sales − Completed Refunds (pending and rejected refunds excluded)
            </p>
          </div>

          <span className="px-2.5 py-1 text-[10px] font-bold rounded-full bg-blue-100 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800 shrink-0">
            Refund-Adjusted
          </span>
        </div>

        <div className="h-72">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={trendData}>
              <defs>
                <linearGradient
                  id="analyticsGrad"
                  x1="0"
                  y1="0"
                  x2="0"
                  y2="1"
                >
                  <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.4} />
                  <stop offset="95%" stopColor="#3b82f6" stopOpacity={0} />
                </linearGradient>
              </defs>

              <CartesianGrid
                strokeDasharray="3 3"
                vertical={false}
                stroke="#334155"
                opacity={0.15}
              />

              <XAxis
                dataKey="label"
                stroke="#94a3b8"
                fontSize={11}
                tickLine={false}
              />

              <YAxis
                stroke="#94a3b8"
                fontSize={11}
                tickLine={false}
                tickFormatter={value => `₹${value / 1000}k`}
              />

              <Tooltip
                content={({ active, payload, label }) => {
                  if (!active || !payload || payload.length === 0) return null;

                  const point = payload[0].payload;

                  return (
                    <div className="rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white shadow-lg">
                      <p className="font-bold mb-1">{label}</p>
                      <p className="text-slate-300">
                        Gross Sales: {formatCurrency(point.gross, settings.store.currency)}
                      </p>
                      <p className="text-rose-400">
                        Completed Refunds: − {formatCurrency(point.refunds, settings.store.currency)}
                      </p>
                      <p className="text-blue-300 font-semibold">
                        Net Sales: {formatCurrency(point.revenue, settings.store.currency)}
                      </p>
                      {typeof point.transactions === 'number' && (
                        <p className="text-slate-400 mt-1">{point.transactions} invoices</p>
                      )}
                    </div>
                  );
                }}
              />

              <Area
                type="monotone"
                dataKey="gross"
                name="Gross Sales"
                stroke="#94a3b8"
                strokeWidth={2}
                strokeDasharray="4 4"
                fillOpacity={0}
              />

              <Area
                type="monotone"
                dataKey="revenue"
                name="Net Sales"
                stroke="#2563eb"
                strokeWidth={3}
                fillOpacity={1}
                fill="url(#analyticsGrad)"
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="flex items-center gap-4 mt-3 text-[10px] font-semibold text-slate-500 dark:text-slate-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="w-3 h-0.5 rounded-full bg-slate-400" /> Gross Sales
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-3 h-0.5 rounded-full bg-blue-600" /> Net Sales (after completed refunds)
          </span>
        </div>
      </div>




      
      {/* Category-wise Sales Chart */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">

        <div className="mb-4">
          <h3 className="text-sm font-bold text-slate-900 dark:text-white">
            Category-wise Sales Performance
          </h3>

          <p className="text-xs text-slate-400">
            Item sales value by category (before invoice discount and tax)
          </p>
        </div>

        {categorySalesData.length > 0 ? (
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={categorySalesData}
                margin={{ top: 10, right: 15, left: 5, bottom: 10 }}
              >
                <CartesianGrid
                  strokeDasharray="3 3"
                  vertical={false}
                  stroke="#334155"
                  opacity={0.15}
                />

                <XAxis
                  dataKey="name"
                  stroke="#94a3b8"
                  fontSize={11}
                  tickLine={false}
                />

                <YAxis
                  stroke="#94a3b8"
                  fontSize={11}
                  tickLine={false}
                  tickFormatter={value => `₹${value}`}
                />

                <Tooltip
                  formatter={value => [
                    `₹ ${Number(value).toLocaleString('en-IN')}`,
                    'Revenue'
                  ]}
                  contentStyle={{
                    backgroundColor: '#0f172a',
                    borderRadius: '12px',
                    borderColor: '#1e293b',
                    color: '#fff'
                  }}
                />

                <Bar
                  dataKey="value"
                  name="Revenue"
                  fill="#3b82f6"
                  radius={[6, 6, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="h-40 flex items-center justify-center text-xs text-slate-400">
            No category sales recorded yet
          </div>
        )}
      </div>






      {/* Best vs Least Moving Products */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">

        {/* Best Selling Products */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">

          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-emerald-600" />

              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Fast-Moving Velocity Items
              </h3>
            </div>

            <span className="text-[11px] font-semibold text-emerald-600">
              High Turnover
            </span>
          </div>

          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {productPerformances.best.map(item => (
              <div
                key={item.id}
                className="py-3 flex items-center justify-between text-xs"
              >
                <div className="min-w-0 flex-1 pr-3">
                  <span className="font-bold text-slate-900 dark:text-white truncate block">
                    {item.name}
                  </span>

                  <span className="text-[10px] text-slate-400">
                    {item.category} • Margin: {item.margin}%
                  </span>
                </div>

                <div className="text-right shrink-0">
                  <span className="font-extrabold text-emerald-600 dark:text-emerald-400 block">
                    {item.unitsSold} units sold
                  </span>

                  <span className="text-[10px] text-slate-400">
                    Stock: {item.stock} left
                  </span>
                </div>
              </div>
            ))}

            {productPerformances.best.length === 0 && (
              <p className="py-6 text-center text-xs text-slate-400">
                No products available
              </p>
            )}
          </div>
        </div>

        {/* Slow Moving Products */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">

          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <TrendingDown className="w-4 h-4 text-amber-500" />

              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Slow-Moving & Aging Inventory
              </h3>
            </div>

            <span className="text-[11px] font-semibold text-amber-600">
              Promotion Candidates
            </span>
          </div>

          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {productPerformances.least.map(item => (
              <div
                key={item.id}
                className="py-3 flex items-center justify-between text-xs"
              >
                <div className="min-w-0 flex-1 pr-3">
                  <span className="font-bold text-slate-900 dark:text-white truncate block">
                    {item.name}
                  </span>

                  <span className="text-[10px] text-slate-400">
                    {item.category} • Margin: {item.margin}%
                  </span>
                </div>

                <div className="text-right shrink-0">
                  <span className="font-bold text-slate-500 block">
                    {item.unitsSold} units sold
                  </span>

                  <span className="text-[10px] text-amber-600 font-semibold">
                    {item.stock} units locked in stock
                  </span>
                </div>
              </div>
            ))}

            {productPerformances.least.length === 0 && (
              <p className="py-6 text-center text-xs text-slate-400">
                No products available
              </p>
            )}
          </div>
        </div>
      </div>

      {/* Unusual Sales Activity */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft space-y-4">

        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-3 border-b border-slate-100 dark:border-slate-800">

          <div className="flex items-start gap-2.5">
            <Activity className="w-5 h-5 text-purple-600 shrink-0 mt-0.5" />

            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Unusual Sales Activity
              </h3>

              <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 leading-relaxed max-w-3xl">
                This feature checks your sales history to find unusual changes in product demand. For example, it can highlight when a product suddenly sells much more or much less than usual. This helps you identify unexpected sales patterns and make better stock decisions.
              </p>
            </div>
          </div>

          <span className="px-2.5 py-1 text-[10px] font-bold rounded-full bg-purple-100 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border border-purple-200 dark:border-purple-800 self-start sm:self-auto shrink-0">
            Live from sales data
          </span>
        </div>

        {anomaliesLoading && (
          <p className="py-6 text-center text-xs text-slate-400">
            Checking your sales history for unusual demand patterns...
          </p>
        )}

        {!anomaliesLoading && anomalies.length === 0 && (
          <div className="py-6 px-4 text-center rounded-xl bg-slate-50 dark:bg-slate-800/40 border border-slate-100 dark:border-slate-800">
            <p className="text-xs font-medium text-slate-600 dark:text-slate-300">
              {hasSufficientAnomalyData
                ? 'No unusual sales activity detected in the last 28 days.'
                : 'Not enough sales history yet to detect unusual sales activity.'}
            </p>
            <p className="text-[11px] text-slate-400 mt-1">
              {hasSufficientAnomalyData
                ? 'Your recent product sales are within their normal daily range.'
                : 'Record sales across at least 3 different days for a product so unusual demand spikes or drops can be identified.'}
            </p>
          </div>
        )}

        <div className="divide-y divide-slate-100 dark:divide-slate-800">
          {anomalies.map(anomaly => (
            <div
              key={anomaly.id}
              className="py-3.5 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs"
            >
              <div className="min-w-0 flex-1">

                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-bold text-slate-900 dark:text-white">
                    {anomaly.productName}
                  </span>

                  <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-400">
                    {anomaly.detectedType}
                  </span>
                </div>

                {anomaly.explanation ? (
                  <p className="text-[11px] text-slate-600 dark:text-slate-300 mt-1">
                    {anomaly.explanation}
                  </p>
                ) : (
                  <p className="text-[11px] text-slate-500 mt-1">
                    <strong>Impact:</strong> {anomaly.impact} •
                    <strong> Suspected Cause:</strong> {anomaly.suspectedCause}
                  </p>
                )}

                <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[10px] text-slate-500 dark:text-slate-400">
                  <span>Date: <strong className="text-slate-700 dark:text-slate-200">{anomaly.date}</strong></span>

                  {anomaly.observedValue && (
                    <span>Observed: <strong className="text-slate-700 dark:text-slate-200">{anomaly.observedValue}</strong></span>
                  )}

                  {anomaly.baselineValue && (
                    <span>Normal Average: <strong className="text-slate-700 dark:text-slate-200">{anomaly.baselineValue}</strong></span>
                  )}

                  <span>
                    Confidence:{' '}
                    <strong className="text-purple-600 dark:text-purple-400">
                      {anomaly.confidence}
                    </strong>
                  </span>
                </div>

                {Number.isFinite(anomaly.baselineUnits) && Number.isFinite(anomaly.observedUnits) && (
                  <div className="mt-3 w-full max-w-sm">
                    <div className="text-[10px] font-bold text-slate-500 dark:text-slate-400 mb-1">
                      Normal vs actual units sold per day
                    </div>
                    <div className="h-28">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={[
                            { label: 'Normal', units: anomaly.baselineUnits },
                            { label: 'Actual', units: anomaly.observedUnits }
                          ]}
                          margin={{ top: 4, right: 8, left: -20, bottom: 0 }}
                        >
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                          <XAxis dataKey="label" tick={{ fontSize: 10 }} stroke="#94a3b8" />
                          <YAxis tick={{ fontSize: 10 }} stroke="#94a3b8" allowDecimals={false} />
                          <Tooltip
                            formatter={(value) => [`${value} units`, 'Units sold']}
                            contentStyle={{ fontSize: 11, borderRadius: 8 }}
                          />
                          <Bar dataKey="units" radius={[4, 4, 0, 0]}>
                            <Cell fill="#64748b" />
                            <Cell fill={anomaly.detectedType === 'Demand Drop' ? '#f59e0b' : '#e11d48'} />
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">

                <span
                  className={`px-2.5 py-1 rounded-full text-[10px] font-bold ${
                    anomaly.status === 'Resolved'
                      ? 'bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-400'
                      : 'bg-amber-100 dark:bg-amber-950/60 text-amber-800 dark:text-amber-400'
                  }`}
                >
                  {anomaly.status}
                </span>

                {anomaly.status !== 'Resolved' && (
                  <button
                    onClick={() => handleVerifyAnomaly(anomaly.id)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-xl transition-colors"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    Verify & Dismiss
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
