import React, { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { formatCurrency, formatDate } from '../utils/formatters';
import { StatCard } from '../components/common/StatCard';
import { Badge } from '../components/common/Badge';
import {
  Package,
  Layers,
  CircleDollarSign,
  TrendingUp,
  AlertTriangle,
  XCircle,
  Clock,
  ShoppingCart,
  PlusCircle,
  ArrowRight,
  Boxes,
  Truck,
  Sparkles,
  CalendarDays,
  CalendarRange
} from 'lucide-react';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  BarChart,
  Bar,
  PieChart,
  Pie,
  Cell,
  XAxis,
  YAxis,
  Tooltip,
  Legend,
  CartesianGrid
} from 'recharts';

export const Dashboard = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  // Staff see only their own sales performance. Business-wide financial cards
  // and KPIs (business sales totals, wastage loss, business monthly target and
  // inventory valuation) are withheld. The backend enforces the same rule on
  // /analytics/sales-summary, so this is presentation only.
  const isStaff = user?.role === 'Staff';
  const {
    products,
    sales,
    transactions,
    alerts,
    purchaseOrders,
    stats,
    settings,
    monthlyTargets,
    salesSummary
  } = useApp();

  // Category distribution for PieChart
  const categoryData = useMemo(() => {
    const counts = {};
    products.forEach((p) => {
      counts[p.category] = (counts[p.category] || 0) + Number(p.currentStock || 0);
    });
    return Object.entries(counts).map(([name, value]) => ({ name, value }));
  }, [products]);

  // Top Selling Products calculated from sales
  const topSellingData = useMemo(() => {
    const itemSales = {};
    sales.forEach((s) => {
      s.items.forEach((item) => {
        itemSales[item.name] = (itemSales[item.name] || 0) + Number(item.quantity || 0);
      });
    });
    return Object.entries(itemSales)
      .map(([name, quantity]) => ({
        name: name.length > 18 ? name.slice(0, 18) + '...' : name,
        fullName: name,
        quantity
      }))
      .sort((a, b) => b.quantity - a.quantity)
      .slice(0, 5);
  }, [sales]);



  // Daily Net Sales Overview (Past 7 Days) — refund-adjusted so a completed
  // refund reduces the day it actually completed, not the invoice's day.
  const dailySalesData = useMemo(() => {
    const series = salesSummary?.daily || [];

    return series.map((entry, index) => {
      const date = new Date(`${entry.date}T00:00:00`);

      return {
        day: index === series.length - 1
          ? 'Today'
          : date.toLocaleDateString('en-IN', { weekday: 'short' }),
        sales: Number(entry.netSales || 0),
        gross: Number(entry.grossSales || 0),
        refunds: Number(entry.completedRefunds || 0)
      };
    });
  }, [salesSummary]);



  // Monthly Net Revenue Data (Last 6 Months) — refund-adjusted, merged with
  // the stored monthly targets.
  const monthlyRevenueData = useMemo(() => {
    const series = salesSummary?.monthly || [];

    return series.map((entry) => ({
      month: new Date(`${entry.month}-01T00:00:00`).toLocaleDateString('en-IN', {
        month: 'short'
      }),
      revenue: Number(entry.netSales || 0),
      gross: Number(entry.grossSales || 0),
      refunds: Number(entry.completedRefunds || 0),
      target: Number(monthlyTargets[entry.month] ?? 0)
    }));
  }, [salesSummary, monthlyTargets]);




  const currentMonthData = monthlyRevenueData[monthlyRevenueData.length - 1] || {
    revenue: 0,
    target: 0
  };

  const monthlyTargetChange =
    Number.isFinite(currentMonthData.revenue) &&
      Number.isFinite(currentMonthData.target) &&
      currentMonthData.target > 0
      ? ((currentMonthData.revenue - currentMonthData.target) / currentMonthData.target) * 100
      : null;

  // Refund-adjusted sales for every reporting period, computed server-side so
  // the Dashboard and Sales Analytics always agree.
  const summaryPeriods = salesSummary?.periods || {};

  const emptyPeriod = { grossSales: 0, completedRefunds: 0, netSales: 0, wastageLoss: 0 };

  const periodCards = [
    {
      key: 'today',
      label: 'Today',
      Icon: Clock,
      accent: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-950/40 dark:text-emerald-400'
    },
    {
      key: 'weekly',
      label: 'This Week',
      Icon: CalendarDays,
      accent: 'bg-blue-50 text-blue-600 dark:bg-blue-950/40 dark:text-blue-400'
    },
    {
      key: 'monthly',
      label: 'This Month',
      Icon: TrendingUp,
      accent: 'bg-purple-50 text-purple-600 dark:bg-purple-950/40 dark:text-purple-400'
    },
    {
      key: 'yearly',
      label: 'This Year',
      Icon: CalendarRange,
      accent: 'bg-indigo-50 text-indigo-600 dark:bg-indigo-950/40 dark:text-indigo-400'
    }
  ].map((card) => ({ ...card, value: summaryPeriods[card.key] || emptyPeriod }));

  const todayNet = (summaryPeriods.today || emptyPeriod).netSales;
  const yesterdayNet = (summaryPeriods.yesterday || emptyPeriod).netSales;

  // Like-for-like comparison: both days use refund-adjusted Net Sales.
  const todayNetChange = yesterdayNet > 0
    ? ((todayNet - yesterdayNet) / yesterdayNet) * 100
    : null;



  // Colors for Category Pie Chart
  const PIE_COLORS = ['#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#ec4899', '#06b6d4'];

  const recentTransactions = transactions.slice(0, 5);
  const recentSales = sales.slice(0, 5);
  const activeAlerts = alerts.filter(a => a.status === 'active').slice(0, 4);
  const recentPOs = purchaseOrders.slice(0, 4);

  return (
    <div className="space-y-6">
      {/* Top Banner / Welcome & Quick Actions */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 p-6 bg-gradient-to-r from-blue-900 to-indigo-900 rounded-2xl text-white shadow-soft-lg relative overflow-hidden">
        <div className="relative z-10">
          <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-blue-500/20 text-blue-200 text-xs font-semibold backdrop-blur-sm mb-2 border border-blue-400/30">
            <Sparkles className="w-3.5 h-3.5 text-amber-300" />
            AI Enterprise Inventory v2.0
          </div>
          <h2 className="text-xl sm:text-2xl font-extrabold tracking-tight">
            Welcome back, {user?.fullName || 'there'}
          </h2>
          <p className="text-blue-200/90 text-xs sm:text-sm mt-1 max-w-xl">
            Live operations dashboard for {settings.store.name}. You have{' '}
            <span className="font-bold text-white underline cursor-pointer" onClick={() => navigate('/alerts')}>
              {activeAlerts.length} restock alerts
            </span>{' '}
            and {stats.pendingPOs} purchase orders awaiting fulfillment.
          </p>
        </div>

        {/* Quick Action Buttons */}
        <div className="relative z-10 flex flex-wrap items-center gap-2">
          <button
            onClick={() => navigate('/pos')}
            className="flex items-center gap-2 px-4 py-2.5 bg-blue-500 hover:bg-blue-600 text-white rounded-xl text-xs font-bold shadow-md transition-all active:scale-95"
          >
            <ShoppingCart className="w-4 h-4" />
            POS Register
          </button>
          <button
            onClick={() => navigate('/products')}
            className="flex items-center gap-2 px-4 py-2.5 bg-white/10 hover:bg-white/20 text-white border border-white/20 rounded-xl text-xs font-bold backdrop-blur-sm transition-all"
          >
            <PlusCircle className="w-4 h-4" />
            Add Product
          </button>
          <button
            onClick={() => navigate('/purchase-orders')}
            className="flex items-center gap-2 px-4 py-2.5 bg-white/10 hover:bg-white/20 text-white border border-white/20 rounded-xl text-xs font-bold backdrop-blur-sm transition-all"
          >
            <Truck className="w-4 h-4" />
            New PO
          </button>
        </div>

        {/* Decorative backdrop shapes */}
        <div className="absolute right-0 -bottom-10 w-96 h-96 bg-blue-500/10 rounded-full blur-3xl pointer-events-none" />
      </div>

      {/* Refund-Adjusted Sales — Today / Weekly / Monthly / Yearly */}
      <div>
        <div className="mb-3">
          <h3 className="text-sm font-bold text-slate-900 dark:text-white">
            {isStaff ? 'My Sales Performance (Refund-Adjusted)' : 'Sales Performance (Refund-Adjusted)'}
          </h3>
          <p className="text-xs text-slate-400">
            {isStaff
              ? 'Your own sales: Net Sales = Gross Sales − Completed Refunds.'
              : 'Net Sales = Gross Sales − Completed Refunds. Wastage Loss is an inventory-cost expense, tracked separately from revenue.'}
          </p>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
          {periodCards.map(({ key, label, value, Icon, accent }) => (
            <div
              key={key}
              className="bg-white dark:bg-slate-900 border border-slate-200/80 dark:border-slate-800 rounded-2xl p-5 shadow-soft"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-500 dark:text-slate-400 uppercase tracking-wider">
                  {label}
                </span>
                <div className={`p-2.5 rounded-xl ${accent}`}>
                  <Icon className="w-5 h-5" />
                </div>
              </div>

              <div className="mt-3">
                <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Net Sales</p>
                <h4 className="text-2xl font-bold text-slate-900 dark:text-white tracking-tight">
                  {formatCurrency(value.netSales, settings.store.currency)}
                </h4>

                {key === 'today' && (
                  <p className={`text-[11px] font-semibold mt-1 ${todayNetChange === null
                    ? 'text-slate-400'
                    : todayNetChange >= 0
                      ? 'text-emerald-600 dark:text-emerald-400'
                      : 'text-rose-600 dark:text-rose-400'
                    }`}>
                    {todayNetChange === null
                      ? 'No sales yesterday to compare'
                      : `${todayNetChange >= 0 ? '+' : ''}${todayNetChange.toFixed(1)}% vs yesterday`}
                  </p>
                )}

                {!isStaff && key === 'monthly' && monthlyTargetChange !== null && (
                  <p className={`text-[11px] font-semibold mt-1 ${monthlyTargetChange >= 0
                    ? 'text-emerald-600 dark:text-emerald-400'
                    : 'text-rose-600 dark:text-rose-400'
                    }`}>
                    {monthlyTargetChange === 0
                      ? 'On target'
                      : `${monthlyTargetChange > 0 ? '+' : ''}${monthlyTargetChange.toFixed(1)}% vs target`}
                  </p>
                )}
              </div>

              <div className="mt-3 pt-3 border-t border-slate-100 dark:border-slate-800 space-y-1.5 text-[11px]">
                <div className="flex items-center justify-between">
                  <span className="text-slate-500 dark:text-slate-400">Gross Sales</span>
                  <span className="font-semibold text-slate-700 dark:text-slate-200">
                    {formatCurrency(value.grossSales, settings.store.currency)}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-500 dark:text-slate-400">Completed Refunds</span>
                  <span className="font-semibold text-rose-600 dark:text-rose-400">
                    −{formatCurrency(value.completedRefunds, settings.store.currency)}
                  </span>
                </div>
                {!isStaff && (
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500 dark:text-slate-400">Wastage Loss</span>
                    <span className="font-semibold text-amber-600 dark:text-amber-400">
                      {formatCurrency(value.wastageLoss, settings.store.currency)}
                    </span>
                  </div>
                )}
                {!isStaff && key === 'monthly' && currentMonthData.target > 0 && (
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500 dark:text-slate-400">Monthly Target</span>
                    <span className="font-semibold text-slate-700 dark:text-slate-200">
                      {formatCurrency(currentMonthData.target, settings.store.currency)}
                    </span>
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Store Operations */}
      <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
        <StatCard
          title="Total Products"
          value={stats.totalProducts}
          subtitle="SKUs cataloged"
          icon={Package}
          color="blue"
          onClick={() => navigate('/products')}
        />
        <StatCard
          title="Total Inventory Qty"
          value={stats.totalInventoryQty.toLocaleString()}
          subtitle="Physical units in store"
          icon={Layers}
          color="indigo"
          onClick={() => navigate('/inventory')}
        />
        {!isStaff && (
          <StatCard
            title="Inventory Valuation"
            value={formatCurrency(stats.inventoryValuation, settings.store.currency)}
            subtitle="At cost basis"
            icon={CircleDollarSign}
            color="emerald"
            onClick={() => navigate('/inventory')}
          />
        )}
        <StatCard
          title="Low Stock Items"
          value={stats.lowStockCount}
          subtitle="Below safety threshold"
          icon={AlertTriangle}
          color="amber"
          trend={stats.lowStockCount > 0 ? 'Action required' : 'All stock levels OK'}
          trendType={stats.lowStockCount > 0 ? 'down' : 'neutral'}
          onClick={() => navigate('/alerts')}
        />
        <StatCard
          title="Out of Stock"
          value={stats.outOfStockCount}
          subtitle="Zero available stock"
          icon={XCircle}
          color="rose"
          trend={stats.outOfStockCount > 0 ? 'Immediate restock' : 'No stockouts'}
          trendType={stats.outOfStockCount > 0 ? 'down' : 'neutral'}
          onClick={() => navigate('/alerts')}
        />
        <StatCard
          title="Pending POs"
          value={stats.pendingPOs}
          subtitle="Awaiting delivery"
          icon={Clock}
          color="blue"
          onClick={() => navigate('/purchase-orders')}
        />
      </div>

      {/* Primary Charts Row */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Daily Sales Trends */}
        <div className="lg:col-span-2 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Daily Net Sales Overview</h3>
              <p className="text-xs text-slate-400">7-day gross sales, completed refunds & net sales</p>
            </div>
            <span className="text-xs font-semibold text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/60 px-2.5 py-1 rounded-lg">
              Refund-Adjusted
            </span>
          </div>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={dailySalesData}>
                <defs>
                  <linearGradient id="salesGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.4} />
                    <stop offset="95%" stopColor="#3b82f6" stopOpacity={0.0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#334155" opacity={0.15} />
                <XAxis dataKey="day" stroke="#94a3b8" fontSize={11} tickLine={false} />
                <YAxis stroke="#94a3b8" fontSize={11} tickLine={false} tickFormatter={(v) => `₹${v}`} />
                <Tooltip
                  content={({ active, payload, label }) => {
                    if (!active || !payload || !payload.length) return null;
                    const point = payload[0].payload;
                    return (
                      <div className="bg-slate-900 rounded-xl border border-slate-800 text-white px-3 py-2 text-xs space-y-1">
                        <p className="font-bold">{label}</p>
                        <div className="flex items-center justify-between gap-4">
                          <span className="text-slate-400">Gross Sales</span>
                          <span className="font-semibold">{formatCurrency(point.gross, settings.store.currency)}</span>
                        </div>
                        <div className="flex items-center justify-between gap-4">
                          <span className="text-slate-400">Completed Refunds</span>
                          <span className="font-semibold text-rose-400">−{formatCurrency(point.refunds, settings.store.currency)}</span>
                        </div>
                        <div className="flex items-center justify-between gap-4 border-t border-slate-700 pt-1">
                          <span className="text-slate-300 font-semibold">Net Sales</span>
                          <span className="font-bold text-blue-400">{formatCurrency(point.sales, settings.store.currency)}</span>
                        </div>
                      </div>
                    );
                  }}
                />
                <Area type="monotone" dataKey="sales" stroke="#2563eb" strokeWidth={2.5} fillOpacity={1} fill="url(#salesGrad)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Inventory Category Breakdown */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft flex flex-col">
          <div className="flex items-center justify-between mb-2">
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Stock by Category</h3>
              <p className="text-xs text-slate-400">Total units distribution</p>
            </div>
          </div>
          <div className="h-56 relative flex-1">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={categoryData}
                  cx="50%"
                  cy="50%"
                  innerRadius={50}
                  outerRadius={75}
                  paddingAngle={4}
                  dataKey="value"
                >
                  {categoryData.map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={PIE_COLORS[index % PIE_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  formatter={(val, name) => [`${val} units`, name]}
                  contentStyle={{ backgroundColor: '#0f172a', borderRadius: '12px', borderColor: '#1e293b', color: '#fff' }}
                />
              </PieChart>
            </ResponsiveContainer>
          </div>
          {/* Custom legend */}
          <div className="grid grid-cols-2 gap-1.5 pt-2 border-t border-slate-100 dark:border-slate-800 text-[11px]">
            {categoryData.slice(0, 4).map((cat, idx) => (
              <div key={cat.name} className="flex items-center gap-1.5 truncate">
                <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: PIE_COLORS[idx % PIE_COLORS.length] }}></span>
                <span className="text-slate-600 dark:text-slate-400 truncate">{cat.name}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Secondary Charts Row */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Monthly Revenue Chart */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                {isStaff ? 'My Monthly Net Sales' : 'Monthly Net Sales vs Target'}
              </h3>
              <p className="text-xs text-slate-400">
                {isStaff
                  ? 'Your refund-adjusted monthly sales'
                  : 'Refund-adjusted performance & target comparison'}
              </p>
            </div>
          </div>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={monthlyRevenueData} barGap={6}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#334155" opacity={0.15} />
                <XAxis dataKey="month" stroke="#94a3b8" fontSize={11} tickLine={false} />
                <YAxis stroke="#94a3b8" fontSize={11} tickLine={false} tickFormatter={(v) => `₹${v / 1000}k`} />
                <Tooltip
                  content={({ active, payload, label }) => {
                    if (!active || !payload || !payload.length) return null;
                    const point = payload[0].payload;
                    return (
                      <div className="bg-slate-900 rounded-xl border border-slate-800 text-white px-3 py-2 text-xs space-y-1">
                        <p className="font-bold">{label}</p>
                        <div className="flex items-center justify-between gap-4">
                          <span className="text-slate-400">Gross Sales</span>
                          <span className="font-semibold">{formatCurrency(point.gross, settings.store.currency)}</span>
                        </div>
                        <div className="flex items-center justify-between gap-4">
                          <span className="text-slate-400">Completed Refunds</span>
                          <span className="font-semibold text-rose-400">−{formatCurrency(point.refunds, settings.store.currency)}</span>
                        </div>
                        <div className="flex items-center justify-between gap-4 border-t border-slate-700 pt-1">
                          <span className="text-slate-300 font-semibold">Net Sales</span>
                          <span className="font-bold text-blue-400">{formatCurrency(point.revenue, settings.store.currency)}</span>
                        </div>
                        {!isStaff && point.target > 0 && (
                          <div className="flex items-center justify-between gap-4">
                            <span className="text-slate-400">Monthly Target</span>
                            <span className="font-semibold">{formatCurrency(point.target, settings.store.currency)}</span>
                          </div>
                        )}
                      </div>
                    );
                  }}
                />
                <Legend wrapperStyle={{ fontSize: '11px', paddingTop: '10px' }} />
                <Bar dataKey="revenue" name={isStaff ? 'My Net Sales' : 'Net Sales'} fill="#3b82f6" radius={[4, 4, 0, 0]} />
                <Bar dataKey="refunds" name="Completed Refunds" fill="#f43f5e" radius={[4, 4, 0, 0]} />
                {!isStaff && (
                  <Bar dataKey="target" name="Monthly Target" fill="#cbd5e1" radius={[4, 4, 0, 0]} />
                )}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Top Selling Products */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Top Moving Products</h3>
              <p className="text-xs text-slate-400">Based on recent POS checkout transactions</p>
            </div>
            <button
              onClick={() => navigate('/analytics')}
              className="text-xs font-semibold text-blue-600 hover:text-blue-700 dark:text-blue-400 inline-flex items-center gap-1"
            >
              Analytics <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={topSellingData} layout="vertical" margin={{ left: 20 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#334155" opacity={0.15} />
                <XAxis type="number" stroke="#94a3b8" fontSize={11} tickLine={false} />
                <YAxis dataKey="name" type="category" stroke="#94a3b8" fontSize={10} width={90} tickLine={false} />
                <Tooltip
                  formatter={(val) => [`${val} units sold`, 'Volume']}
                  contentStyle={{ backgroundColor: '#0f172a', borderRadius: '12px', borderColor: '#1e293b', color: '#fff' }}
                />
                <Bar dataKey="quantity" fill="#10b981" radius={[0, 4, 4, 0]} barSize={16} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Operational Grids: Recent Transactions, Sales, Alerts, POs */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Recent Inventory Transactions */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <Boxes className="w-4 h-4 text-blue-600" />
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Recent Inventory Audit Trail</h3>
            </div>
            <button
              onClick={() => navigate('/inventory')}
              className="text-xs font-semibold text-blue-600 hover:text-blue-700 dark:text-blue-400"
            >
              Full Ledger
            </button>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {recentTransactions.map((tx) => (
              <div key={tx.id} className="py-3 flex items-center justify-between gap-3 text-xs">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-slate-800 dark:text-slate-200 truncate">
                      {tx.productName}
                    </span>
                    <Badge size="sm">{tx.type}</Badge>
                  </div>
                  <p className="text-[11px] text-slate-400 mt-0.5 truncate">{tx.reason}</p>
                </div>
                <div className="text-right shrink-0">
                  <span
                    className={`font-bold ${tx.type === 'Stock In'
                      ? 'text-emerald-600 dark:text-emerald-400'
                      : tx.type === 'Stock Out'
                        ? 'text-rose-600 dark:text-rose-400'
                        : 'text-blue-600 dark:text-blue-400'
                      }`}
                  >
                    {tx.type === 'Stock In' ? `+${tx.quantity}` : tx.type === 'Stock Out' ? `-${tx.quantity}` : `${tx.quantity > 0 ? '+' : ''}${tx.quantity}`}
                  </span>
                  <p className="text-[10px] text-slate-400">{tx.date.split(' ')[0]}</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Live Low Stock Restock Alerts */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-500" />
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Active Stockout Alerts</h3>
            </div>
            <button
              onClick={() => navigate('/alerts')}
              className="text-xs font-semibold text-blue-600 hover:text-blue-700 dark:text-blue-400"
            >
              Manage ({activeAlerts.length})
            </button>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {activeAlerts.length === 0 ? (
              <p className="text-xs text-slate-400 py-6 text-center">No active alerts. Inventory healthy!</p>
            ) : (
              activeAlerts.map((alt) => (
                <div key={alt.id} className="py-3 flex items-center justify-between gap-3 text-xs">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-slate-800 dark:text-slate-200 truncate">
                        {alt.productName}
                      </span>
                      <Badge size="sm">{alt.severity}</Badge>
                    </div>
                    <p className="text-[11px] text-slate-400 mt-0.5">
                      Current: <strong className="text-slate-700 dark:text-slate-300">{alt.currentStock}</strong> | Min: {alt.reorderPoint} | Rec. Order: +{alt.recommendedOrderQty}
                    </p>
                  </div>
                  <button
                    onClick={() => navigate('/purchase-orders')}
                    className="px-2.5 py-1 text-[11px] font-semibold text-blue-600 bg-blue-50 dark:bg-blue-950/60 hover:bg-blue-100 rounded-lg shrink-0 transition-colors"
                  >
                    Create PO
                  </button>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Recent POS Sales Invoices */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <ShoppingCart className="w-4 h-4 text-emerald-600" />
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Recent POS Sales Invoices</h3>
            </div>
            <button
              onClick={() => navigate('/sales')}
              className="text-xs font-semibold text-blue-600 hover:text-blue-700 dark:text-blue-400"
            >
              All Invoices
            </button>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {recentSales.map((sale) => (
              <div key={sale.id} className="py-3 flex items-center justify-between gap-3 text-xs">
                <div>
                  <span className="font-bold text-slate-800 dark:text-slate-200">
                    {sale.invoiceNumber}
                  </span>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    {sale.customerName} • {sale.items.length} items • {sale.paymentMethod}
                  </p>
                </div>
                <div className="text-right">
                  <span className="font-bold text-slate-900 dark:text-white">
                    {formatCurrency(sale.total, settings.store.currency)}
                  </span>
                  <p className="text-[10px] text-emerald-600 dark:text-emerald-400 font-medium">Completed</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Recent Purchase Orders */}
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-5 shadow-soft">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <Truck className="w-4 h-4 text-indigo-600" />
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Recent Purchase Orders</h3>
            </div>
            <button
              onClick={() => navigate('/purchase-orders')}
              className="text-xs font-semibold text-blue-600 hover:text-blue-700 dark:text-blue-400"
            >
              Manage Orders
            </button>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {recentPOs.map((po) => (
              <div key={po.id} className="py-3 flex items-center justify-between gap-3 text-xs">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-slate-800 dark:text-slate-200">{po.poNumber}</span>
                    <Badge size="sm">{po.status}</Badge>
                  </div>
                  <p className="text-[11px] text-slate-400 mt-0.5">{po.supplierName}</p>
                </div>
                <div className="text-right">
                  <span className="font-bold text-slate-900 dark:text-white">
                    {formatCurrency(po.totalAmount, settings.store.currency)}
                  </span>
                  <p className="text-[10px] text-slate-400">{formatDate(po.orderDate)}</p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
