
import React, { useState, useMemo } from 'react';
import { useApp } from '../context/AppContext';
import { ANOMALY_RECORDS } from '../data/mockData';
import {
  TrendingUp,
  TrendingDown,
  Activity,
  Sparkles,
  CheckCircle2
} from 'lucide-react';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid
} from 'recharts';

export const Analytics = () => {
  const { sales, products } = useApp();

  const [timeframe, setTimeframe] = useState('monthly');
  const [anomalies, setAnomalies] = useState(ANOMALY_RECORDS);

  // Revenue Trend - Actual MongoDB Sales Data
  const trendData = useMemo(() => {
    const parseSaleDate = (dateString) => {
      if (!dateString) return null;

      const parsed = new Date(
        `${String(dateString).replace(' ', 'T')}:00Z`
      );

      return Number.isNaN(parsed.getTime()) ? null : parsed;
    };

    const validSales = sales
      .map(sale => ({
        date: parseSaleDate(sale.date),
        revenue: Number(sale.total) || 0
      }))
      .filter(sale => sale.date !== null);

    // Daily View - Hourly Revenue
    if (timeframe === 'daily') {
      const buckets = Array.from({ length: 24 }, (_, hour) => ({
        label: `${String(hour).padStart(2, '0')}:00`,
        revenue: 0,
        transactions: 0
      }));

      const today = new Date();

      validSales.forEach(sale => {
        const date = sale.date;

        if (
          date.getFullYear() === today.getFullYear() &&
          date.getMonth() === today.getMonth() &&
          date.getDate() === today.getDate()
        ) {
          const hour = date.getHours();

          buckets[hour].revenue += sale.revenue;
          buckets[hour].transactions += 1;
        }
      });

      return buckets;
    }

    // Weekly View - Last 7 Days
    if (timeframe === 'weekly') {
      const today = new Date();

      const buckets = Array.from({ length: 7 }, (_, index) => {
        const date = new Date(today);

        date.setHours(0, 0, 0, 0);
        date.setDate(today.getDate() - (6 - index));

        return {
          dateKey: `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`,
          label: date.toLocaleDateString('en-IN', {
            weekday: 'short'
          }),
          revenue: 0,
          transactions: 0
        };
      });

      validSales.forEach(sale => {
        const date = sale.date;

        const key = `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;

        const bucket = buckets.find(item => item.dateKey === key);

        if (bucket) {
          bucket.revenue += sale.revenue;
          bucket.transactions += 1;
        }
      });

      return buckets.map(({ label, revenue, transactions }) => ({
        label,
        revenue,
        transactions
      }));
    }

    // Monthly View - Last 7 Months
    const today = new Date();

    const buckets = Array.from({ length: 7 }, (_, index) => {
      const date = new Date(
        today.getFullYear(),
        today.getMonth() - (6 - index),
        1
      );

      return {
        monthKey: `${date.getFullYear()}-${date.getMonth()}`,
        label: date.toLocaleDateString('en-IN', {
          month: 'short'
        }),
        revenue: 0,
        transactions: 0
      };
    });

    validSales.forEach(sale => {
      const date = sale.date;

      const key = `${date.getFullYear()}-${date.getMonth()}`;

      const bucket = buckets.find(item => item.monthKey === key);

      if (bucket) {
        bucket.revenue += sale.revenue;
        bucket.transactions += 1;
      }
    });

    return buckets.map(({ label, revenue, transactions }) => ({
      label,
      revenue,
      transactions
    }));
  }, [sales, timeframe]);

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








  const handleVerifyAnomaly = (id) => {
    setAnomalies(prev =>
      prev.map(anomaly =>
        anomaly.id === id
          ? { ...anomaly, status: 'Resolved' }
          : anomaly
      )
    );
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
          {['daily', 'weekly', 'monthly'].map(t => (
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

      {/* Revenue Trend Chart */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">

        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-white capitalize">
              {timeframe} Revenue & Growth Trajectory
            </h3>

            <p className="text-xs text-slate-400">
              Aggregated sales performance across selected horizon
            </p>
          </div>

          <span className="text-xs text-slate-500 dark:text-slate-400">
            Based on recorded sales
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
                formatter={value => [
                  `₹ ${Number(value).toLocaleString('en-IN')}`,
                  'Gross Revenue'
                ]}
                contentStyle={{
                  backgroundColor: '#0f172a',
                  borderRadius: '12px',
                  borderColor: '#1e293b',
                  color: '#fff'
                }}
              />

              <Area
                type="monotone"
                dataKey="revenue"
                stroke="#2563eb"
                strokeWidth={3}
                fillOpacity={1}
                fill="url(#analyticsGrad)"
              />
            </AreaChart>
          </ResponsiveContainer>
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

      {/* AI Anomaly Detection - Demonstration Mode */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft space-y-4">

        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-3 border-b border-slate-100 dark:border-slate-800">

          <div className="flex items-center gap-2">
            <Activity className="w-5 h-5 text-purple-600" />

            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Automated Demand Anomaly Detection Engine
              </h3>

              <p className="text-xs text-slate-400">
                Isolation Forest & Z-score statistical pattern outlier identifier
              </p>
            </div>
          </div>

          <span className="px-2.5 py-1 text-[10px] font-bold rounded-full bg-purple-100 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border border-purple-200 dark:border-purple-800 flex items-center gap-1 self-start sm:self-auto">
            <Sparkles className="w-3 h-3 text-amber-400" />
            Demonstration Mode
          </span>
        </div>

        <div className="p-3 bg-purple-50/60 dark:bg-purple-950/20 rounded-xl text-xs text-purple-900 dark:text-purple-300 border border-purple-100 dark:border-purple-900">
          <strong>Demonstration Interface:</strong> The anomalies listed below illustrate how unexpected retail demand deviations (spikes, abrupt drop-offs, phantom inventory stockouts) are flagged for manager review before future Python backend automated retraining is initiated.
        </div>

        <div className="divide-y divide-slate-100 dark:divide-slate-800">
          {anomalies.map(anomaly => (
            <div
              key={anomaly.id}
              className="py-3.5 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs"
            >
              <div className="min-w-0 flex-1">

                <div className="flex items-center gap-2">
                  <span className="font-bold text-slate-900 dark:text-white">
                    {anomaly.productName}
                  </span>

                  <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-400">
                    {anomaly.detectedType}
                  </span>
                </div>

                <p className="text-[11px] text-slate-500 mt-1">
                  <strong>Impact:</strong> {anomaly.impact} •
                  <strong> Suspected Cause:</strong> {anomaly.suspectedCause}
                </p>

                <div className="mt-1 flex items-center gap-3 text-[10px] text-slate-400">
                  <span>Detected: {anomaly.date}</span>

                  <span>
                    Confidence:{' '}
                    <strong className="text-purple-600 dark:text-purple-400">
                      {anomaly.confidence}
                    </strong>
                  </span>
                </div>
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
