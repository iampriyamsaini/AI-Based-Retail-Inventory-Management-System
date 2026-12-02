import React, { useEffect, useState } from 'react';
import { useApp } from '../context/AppContext';
import { forecastingService } from '../services/api';
import {
  BrainCircuit,
  Info,
  RefreshCw
} from 'lucide-react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  Legend,
  CartesianGrid
} from 'recharts';

export const Forecasting = () => {
  const { products, addToast } = useApp();

  const [forecastData, setForecastData] = useState(null);
  const [selectedProductId, setSelectedProductId] = useState('');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState(false);

  const loadForecast = async ({ silent = false } = {}) => {
    if (silent) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }

    setLoadError(false);

    try {
      const response = await forecastingService.getForecastData();
      setForecastData(response.data);
    } catch (error) {
      setLoadError(true);
      addToast('Unable to load forecast data. Please try again.', 'error');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => {
    loadForecast();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const productsForecast = forecastData?.productsForecast || {};
  const metadata = forecastData?.modelMetadata;

  useEffect(() => {
    const ids = forecastData
      ? Object.keys(forecastData.productsForecast || {})
      : [];

    if (ids.length === 0) {
      setSelectedProductId('');
      return;
    }

    setSelectedProductId(previous =>
      ids.includes(previous) ? previous : ids[0]
    );
  }, [forecastData]);

  const handleRefresh = async () => {
    await loadForecast({ silent: true });
    addToast('Forecast recalculated from the latest recorded sales.', 'success');
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64 text-sm text-slate-400">
        Loading demand forecast...
      </div>
    );
  }

  if (loadError && !forecastData) {
    return (
      <div className="space-y-6">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">
            Demand Forecasting
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Statistical projections built from your recorded sales history
          </p>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-rose-200 dark:border-rose-900/50 rounded-2xl p-10 shadow-soft text-center">
          <p className="text-sm text-rose-600 dark:text-rose-400 font-semibold">
            Unable to load demand forecasts.
          </p>
          <p className="text-xs text-slate-400 mt-1">
            Please check your connection and try again.
          </p>
          <button
            onClick={() => loadForecast()}
            className="mt-4 inline-flex items-center gap-2 px-3.5 py-2 text-xs font-bold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800 rounded-xl hover:bg-blue-100 transition-colors"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Retry
          </button>
        </div>
      </div>
    );
  }

  const productIds = Object.keys(productsForecast);

  if (productIds.length === 0) {
    return (
      <div className="space-y-6">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">
            Demand Forecasting
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Statistical projections built from your recorded sales history
          </p>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-10 shadow-soft text-center text-sm text-slate-400">
          No products available yet. Add products and record sales to generate
          demand forecasts.
        </div>
      </div>
    );
  }

  // Fall back to the first available product so a stale selection during a
  // refresh can never render an undefined forecast block.
  const forecast = productsForecast[selectedProductId] || productsForecast[productIds[0]];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-xl font-bold text-slate-900 dark:text-white">
              Demand Forecasting
            </h2>
            <span className="px-2 py-0.5 text-[10px] font-bold bg-blue-100 dark:bg-blue-950/60 text-blue-800 dark:text-blue-300 rounded-full border border-blue-200 dark:border-blue-800">
              Statistical Model
            </span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Project future demand from your recorded sales using linear trend regression and rolling averages
          </p>
        </div>

        <button
          onClick={handleRefresh}
          disabled={refreshing}
          className="flex items-center gap-2 px-3.5 py-2 text-xs font-bold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800 rounded-xl hover:bg-blue-100 transition-colors self-start sm:self-auto disabled:opacity-60"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
          Refresh Forecast
        </button>
      </div>

      {/* Method notice banner */}
      <div className="p-4 bg-blue-50 dark:bg-blue-950/30 border border-blue-200 dark:border-blue-900/50 rounded-2xl flex items-start gap-3">
        <Info className="w-5 h-5 text-blue-600 dark:text-blue-400 shrink-0 mt-0.5" />
        <div className="text-xs text-blue-900 dark:text-blue-200 leading-relaxed">
          <strong className="font-bold">How this works:</strong> projections are computed live from your business's recorded sales over the last {metadata?.historyDays ?? 28} days using ordinary least squares trend fitting and a 7-day rolling mean. The values below are reproducible statistics, not a trained machine-learning model.
        </div>
      </div>

      {/* Product Selector */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft flex flex-col md:flex-row gap-4 items-stretch md:items-center justify-between">
        <div className="flex-1 max-w-md">
          <label className="text-[10px] font-bold text-slate-500 uppercase block mb-1">
            Target Product for Prediction
          </label>
          <select
            value={selectedProductId}
            onChange={(e) => setSelectedProductId(e.target.value)}
            className="w-full px-3 py-2 text-xs font-bold bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
          >
            {productIds.map((pId) => {
              const p = products.find(prod => prod.id === pId);

              return (
                <option key={pId} value={pId}>
                  {p ? p.name : productsForecast[pId].name} ({pId})
                </option>
              );
            })}
          </select>
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold text-slate-500">
            Observed units (28d): {forecast.diagnostics?.totalUnitsObserved ?? 0}
          </span>
        </div>
      </div>

      {/* Model Predictions Summary Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">7-Day Projected Demand</span>
          <span className="text-2xl font-extrabold text-blue-600 dark:text-blue-400 mt-1 block">
            {forecast.predicted7DayTotal} units
          </span>
          <span className="text-[11px] text-slate-500 mt-1 block">Avg {forecast.currentDemandRate}</span>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">15-Day Projected Demand</span>
          <span className="text-2xl font-extrabold text-indigo-600 dark:text-indigo-400 mt-1 block">
            {forecast.predicted15DayTotal} units
          </span>
          <span className="text-[11px] text-emerald-600 font-semibold mt-1 block">{forecast.trend}</span>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">30-Day Monthly Estimate</span>
          <span className="text-2xl font-extrabold text-purple-600 dark:text-purple-400 mt-1 block">
            {forecast.predicted30DayTotal} units
          </span>
          <span className="text-[11px] text-slate-500 mt-1 block">Confidence: {forecast.confidenceInterval}</span>
        </div>

        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft">
          <span className="text-slate-400 text-[10px] font-bold uppercase tracking-wider block">Recommended Safety Restock</span>
          <span className="text-2xl font-extrabold text-emerald-600 dark:text-emerald-400 mt-1 block">
            +{forecast.suggestedReorderQuantity} units
          </span>
          <span className="text-[11px] text-slate-500 mt-1 block">Safety buffer: {forecast.safetyStockRecommended} units</span>
        </div>
      </div>

      {/* Main Charts: Actual vs Predicted Demand */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Dual Line Chart (Actual vs Predicted) */}
        <div className="lg:col-span-2 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                Actual Sales vs Projected Curve
              </h3>
              <p className="text-xs text-slate-400">Past 14 days actuals alongside next 14 days projected demand</p>
            </div>
            <span className="text-xs font-semibold px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-400 border border-emerald-200 dark:border-emerald-800">
              R² = {forecast.diagnostics?.r2Score ?? 0}
            </span>
          </div>

          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={forecast.historicalVsPredicted}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#334155" opacity={0.15} />
                <XAxis dataKey="day" stroke="#94a3b8" fontSize={11} tickLine={false} />
                <YAxis stroke="#94a3b8" fontSize={11} tickLine={false} />
                <Tooltip
                  formatter={(val, name) => [val !== null && val !== undefined ? `${val} units` : 'N/A', name === 'actual' ? 'Actual Sales' : 'Projected Demand']}
                  contentStyle={{ backgroundColor: '#0f172a', borderRadius: '12px', borderColor: '#1e293b', color: '#fff' }}
                />
                <Legend wrapperStyle={{ fontSize: '11px', paddingTop: '10px' }} />
                <Line
                  type="monotone"
                  dataKey="actual"
                  name="Historical Actual Demand"
                  stroke="#10b981"
                  strokeWidth={2.5}
                  dot={{ r: 3 }}
                  connectNulls={false}
                />
                <Line
                  type="monotone"
                  dataKey="predicted"
                  name="Projected Demand"
                  stroke="#3b82f6"
                  strokeWidth={2.5}
                  strokeDasharray="4 4"
                  dot={{ r: 3 }}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* 7-Day Day-by-Day Forecast Breakdown */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft flex flex-col justify-between">
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-white">Daily Predicted Velocity</h3>
            <p className="text-xs text-slate-400">Daily forecast with upper/lower bounds</p>

            <div className="mt-4 space-y-2">
              {(forecast.dailyForecast || []).map((df) => (
                <div
                  key={df.day}
                  className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800 flex items-center justify-between text-xs"
                >
                  <div>
                    <span className="font-bold text-slate-800 dark:text-slate-200">{df.day}</span>
                    <span className="text-[10px] text-slate-400 block">{df.date}</span>
                  </div>
                  <div className="text-right">
                    <span className="font-bold text-blue-600 dark:text-blue-400 text-sm">
                      {df.predicted} units
                    </span>
                    <span className="text-[10px] text-slate-400 block">
                      Range: {df.lower} - {df.upper}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Model Performance & Architecture Details */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
        <div className="flex items-center gap-2 pb-3 border-b border-slate-100 dark:border-slate-800">
          <BrainCircuit className="w-5 h-5 text-blue-600" />
          <h3 className="text-sm font-bold text-slate-900 dark:text-white">
            Model Diagnostics & Parameters
          </h3>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mt-4 text-xs">
          <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
            <span className="text-[10px] text-slate-400 uppercase font-bold block">Algorithm Engine</span>
            <span className="font-bold text-slate-900 dark:text-white mt-1 block">
              {metadata?.modelName}
            </span>
          </div>

          <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
            <span className="text-[10px] text-slate-400 uppercase font-bold block">Mean Absolute Error (MAE)</span>
            <span className="font-bold text-emerald-600 dark:text-emerald-400 mt-1 block">
              {forecast.diagnostics?.mae}
            </span>
          </div>

          <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
            <span className="text-[10px] text-slate-400 uppercase font-bold block">Root Mean Square (RMSE)</span>
            <span className="font-bold text-emerald-600 dark:text-emerald-400 mt-1 block">
              {forecast.diagnostics?.rmse}
            </span>
          </div>

          <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
            <span className="text-[10px] text-slate-400 uppercase font-bold block">Forecast Generation Date</span>
            <span className="font-bold text-slate-900 dark:text-white mt-1 block">
              {metadata?.lastTrained}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};
