import React, { useState, useMemo, useRef, useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { formatCurrency, formatDate, getExpiryStatus } from '../utils/formatters';
import { Modal } from '../components/common/Modal';
import { ConfirmModal } from '../components/common/ConfirmModal';
import { Badge } from '../components/common/Badge';
import { EmptyState } from '../components/common/EmptyState';
import { ImageCropModal } from '../components/common/ImageCropModal';
import { uploadService } from '../services/api';
import { resolveAssetUrl, IMAGE_ACCEPT, IMAGE_MAX_BYTES } from '../utils/media';
import {
  Plus,
  Search,
  Filter,
  ArrowUpDown,
  Edit2,
  Trash2,
  Eye,
  Package,
  Building2,
  LayoutGrid,
  List,
  ImagePlus,
  Loader2,
  ShoppingCart
} from 'lucide-react';

// Products view preference shared across refreshes, logins and new sessions.
const PRODUCTS_VIEW_STORAGE_KEY = 'stockify.products.viewMode';
const DEFAULT_PRODUCTS_VIEW = 'grid';

const getStoredProductsView = () => {
  try {
    const stored = localStorage.getItem(PRODUCTS_VIEW_STORAGE_KEY);
    return stored === 'table' || stored === 'grid' ? stored : DEFAULT_PRODUCTS_VIEW;
  } catch {
    return DEFAULT_PRODUCTS_VIEW;
  }
};

// Resolve a product's creation time for the "Date Added" sort options.
// Uses only the real creation timestamp (`createdAt`) - never `updatedAt` or
// any modification date. Products without a valid creation timestamp are
// handled consistently by sorting them as the earliest (epoch 0).
const getProductCreatedTime = (product) => {
  const time = new Date(product?.createdAt ?? 0).getTime();
  return Number.isNaN(time) ? 0 : time;
};

export const Products = () => {
  const { products, suppliers, addProduct, updateProduct, deleteProduct, addToCart, settings, globalSearchQuery, categories, addCategory } = useApp();
  const location = useLocation();
  const navigate = useNavigate();

  const [search, setSearch] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('All');
  const [selectedStatus, setSelectedStatus] = useState('All');
  const [sortBy, setSortBy] = useState('name-asc');
  const [viewMode, setViewMode] = useState(getStoredProductsView); // 'table' | 'grid'

  // Persist the chosen view so it survives refresh, logout/login and new sessions.
  useEffect(() => {
    try {
      localStorage.setItem(PRODUCTS_VIEW_STORAGE_KEY, viewMode);
    } catch {
      // Ignore storage failures (e.g. private browsing / quota).
    }
  }, [viewMode]);

  // Modal States
  const [isAddEditOpen, setIsAddEditOpen] = useState(false);
  const [isDetailOpen, setIsDetailOpen] = useState(false);
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  const [selectedProduct, setSelectedProduct] = useState(null);

  // Form State
  const initialForm = {
    name: '',
    sku: '',
    barcode: '',
    category: '',
    description: '',
    purchasePrice: '',
    sellingPrice: '',
    gstRate: String(settings.store.taxRate ?? 5),
    currentStock: '',
    minStockLevel: '10',
    supplierId: suppliers[0]?.id || '',
    expiryDate: '',
    image: ''
  };
  const [formData, setFormData] = useState(initialForm);
  const [formErrors, setFormErrors] = useState({});
  const [isAddingCategory, setIsAddingCategory] = useState(false);
  const [newCategoryName, setNewCategoryName] = useState('');
  const [isUploadingImage, setIsUploadingImage] = useState(false);
  const [cropFile, setCropFile] = useState(null);
  const [cropImageSrc, setCropImageSrc] = useState(null);
  const imageInputRef = useRef(null);
  const imageUrlDirtyRef = useRef(false);

  // Combine local search with global topbar search
  const effectiveSearch = (search || globalSearchQuery).toLowerCase();

  // Filter & Sort Logic
  const filteredProducts = useMemo(() => {
    return products
      .filter((p) => {
        const matchesSearch =
          p.name.toLowerCase().includes(effectiveSearch) ||
          p.sku.toLowerCase().includes(effectiveSearch) ||
          (p.barcode && p.barcode.includes(effectiveSearch));

        const matchesCategory =
          selectedCategory === 'All' ||
          String(p.category || '').trim().toLowerCase() === String(selectedCategory).trim().toLowerCase();
        const matchesStatus = selectedStatus === 'All' || p.status === selectedStatus;

        return matchesSearch && matchesCategory && matchesStatus;
      })
      .sort((a, b) => {
        switch (sortBy) {
          case 'name-asc':
            return a.name.localeCompare(b.name);
          case 'name-desc':
            return b.name.localeCompare(a.name);
          case 'price-asc':
            return Number(a.sellingPrice) - Number(b.sellingPrice);
          case 'price-desc':
            return Number(b.sellingPrice) - Number(a.sellingPrice);
          case 'stock-asc':
            return Number(a.currentStock) - Number(b.currentStock);
          case 'stock-desc':
            return Number(b.currentStock) - Number(a.currentStock);
          case 'expiry-asc':
            return new Date(a.expiryDate || '2099-01-01') - new Date(b.expiryDate || '2099-01-01');
          case 'date-asc':
            return getProductCreatedTime(a) - getProductCreatedTime(b);
          case 'date-desc':
            return getProductCreatedTime(b) - getProductCreatedTime(a);
          default:
            return 0;
        }
      });
  }, [products, effectiveSearch, selectedCategory, selectedStatus, sortBy]);

  // Form handlers
  // Open Edit modal when navigated from Global Search Detail Modal
  useEffect(() => {
    const editId = location.state?.editProductId;
    if (!editId || products.length === 0) return;

    const target = products.find((p) => p.id === editId);
    if (target) {
      handleOpenEdit(target);
      navigate(location.pathname, { replace: true, state: {} });
    }
  }, [location.state, products]);

  const handleOpenAdd = () => {
    setSelectedProduct(null);
    setFormData({
      ...initialForm,
      sku: `SKU-${Math.floor(1000 + Math.random() * 9000)}`,
      barcode: `890${Math.floor(1000000000 + Math.random() * 9000000000)}`,
      supplierId: suppliers[0]?.id || '',
      category: categories[0]?.name || '',
      image: ''
    });
    setIsAddingCategory(false);
    setNewCategoryName('');
    setFormErrors({});
    setIsAddEditOpen(true);
  };

  const handleAddCategory = async () => {
    const name = newCategoryName.trim();
    if (!name) return;
    try {
      const created = await addCategory(name);
      setFormData(prev => ({ ...prev, category: created.name }));
      setNewCategoryName('');
      setIsAddingCategory(false);
    } catch {
      // Error toast is raised by the context; keep the input open.
    }
  };

  const handleImageSelect = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;

    if (!IMAGE_ACCEPT.split(',').includes(file.type)) {
      setFormErrors(prev => ({ ...prev, image: 'Please choose a JPG, PNG, WEBP or GIF image.' }));
      return;
    }

    if (file.size > IMAGE_MAX_BYTES) {
      setFormErrors(prev => ({ ...prev, image: 'Image must be 3 MB or smaller.' }));
      return;
    }

    setFormErrors(prev => ({ ...prev, image: undefined }));
    setCropFile(file);
  };

  // A previously cropped upload is stored as a relative /uploads URL. Resolve
  // it before handing it to the cropper so it can be cropped again.
  const handleCropRemoteImage = (imageValue = formData.image) => {
    const url = imageValue?.trim();
    if (!url) {
      return false;
    }

    let isHttpImageUrl = false;
    if (/^https?:\/\//i.test(url)) {
      try {
        const parsed = new URL(url);
        isHttpImageUrl = ['http:', 'https:'].includes(parsed.protocol) && !!parsed.hostname && parsed.hostname !== '.';
      } catch {
        isHttpImageUrl = false;
      }
    }

    const isStoredUpload = /^\/uploads\/[^?#]+/.test(url);
    if (!isHttpImageUrl && !url.startsWith('data:image/') && !isStoredUpload) {
      setFormErrors(prev => ({ ...prev, image: 'Enter a valid image URL that starts with http:// or https://.' }));
      return false;
    }

    setFormErrors(prev => ({ ...prev, image: undefined }));
    setCropImageSrc(resolveAssetUrl(url));
    return true;
  };

  const handleCroppedProductImage = async (croppedFile) => {
    setCropFile(null);
    setCropImageSrc(null);
    setIsUploadingImage(true);
    setFormErrors(prev => ({ ...prev, image: undefined }));

    try {
      const response = await uploadService.image(croppedFile);
      setFormData(prev => ({ ...prev, image: response.data.url }));
    } catch (err) {
      setFormErrors(prev => ({
        ...prev,
        image: err.response?.data?.detail || err.message || 'Image upload failed. Please try again.'
      }));
    } finally {
      setIsUploadingImage(false);
    }
  };

  const handleOpenEdit = (product) => {
    setSelectedProduct(product);
    setFormData({
      name: product.name,
      sku: product.sku,
      barcode: product.barcode || '',
      category: product.category,
      description: product.description || '',
      purchasePrice: product.purchasePrice,
      sellingPrice: product.sellingPrice,
      gstRate: String(product.gstRate ?? settings.store.taxRate ?? 5),
      currentStock: product.currentStock,
      minStockLevel: product.minStockLevel,
      supplierId: product.supplierId || '',
      expiryDate: product.expiryDate || '',
      image: product.image || ''
    });
    setIsAddingCategory(false);
    setNewCategoryName('');
    setFormErrors({});
    setIsAddEditOpen(true);
  };

  const validateForm = () => {
    const errors = {};
    if (!formData.name.trim()) errors.name = 'Product name is required';
    if (!formData.sku.trim()) errors.sku = 'SKU is required';
    if (!formData.category) errors.category = 'Please select or add a category';
    if (!formData.purchasePrice || Number(formData.purchasePrice) < 0) errors.purchasePrice = 'Valid purchase price required';
    if (!formData.sellingPrice || Number(formData.sellingPrice) <= 0) errors.sellingPrice = 'Valid selling price required';
    if (formData.currentStock === '' || Number(formData.currentStock) < 0) errors.currentStock = 'Current stock must be 0 or more';
    if (!formData.minStockLevel || Number(formData.minStockLevel) < 0) errors.minStockLevel = 'Min stock level required';
    setFormErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!validateForm()) return;

    const supplierObj = suppliers.find(s => s.id === formData.supplierId);

    const payload = {
      name: formData.name.trim(),
      sku: formData.sku.trim().toUpperCase(),
      barcode: formData.barcode.trim(),
      category: formData.category,
      description: formData.description.trim(),
      purchasePrice: Number(formData.purchasePrice),
      sellingPrice: Number(formData.sellingPrice),
      gstRate: Number(formData.gstRate),
      currentStock: Number(formData.currentStock),
      minStockLevel: Number(formData.minStockLevel),
      supplierId: formData.supplierId,
      supplierName: supplierObj ? supplierObj.name : 'Direct Supplier',
      expiryDate: formData.expiryDate,
      // No fabricated default image: products without a photo stay imageless.
      image: formData.image || ''
    };

    if (selectedProduct) {
      await updateProduct(selectedProduct.id, payload);
    } else {
      await addProduct(payload);
    }
    setIsAddEditOpen(false);
  };

  const handleDeleteConfirm = async () => {
    if (selectedProduct) {
      await deleteProduct(selectedProduct.id);
      setIsDeleteOpen(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Top Header & Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">Product Catalog</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Manage your retail SKUs, pricing, inventory thresholds and supplier mappings ({filteredProducts.length} items)
          </p>
        </div>

        <div className="flex items-center gap-2">
          {/* View Mode Toggle */}
          <div className="flex items-center bg-slate-100 dark:bg-slate-800 p-1 rounded-xl border border-slate-200 dark:border-slate-700">
            <button
              onClick={() => setViewMode('table')}
              className={`p-1.5 rounded-lg transition-colors ${
                viewMode === 'table'
                  ? 'bg-white dark:bg-slate-700 text-blue-600 dark:text-blue-400 shadow-xs font-bold'
                  : 'text-slate-500 hover:text-slate-800 dark:hover:text-slate-200'
              }`}
              title="Table View"
            >
              <List className="w-4 h-4" />
            </button>
            <button
              onClick={() => setViewMode('grid')}
              className={`p-1.5 rounded-lg transition-colors ${
                viewMode === 'grid'
                  ? 'bg-white dark:bg-slate-700 text-blue-600 dark:text-blue-400 shadow-xs font-bold'
                  : 'text-slate-500 hover:text-slate-800 dark:hover:text-slate-200'
              }`}
              title="Grid Cards View"
            >
              <LayoutGrid className="w-4 h-4" />
            </button>
          </div>

          <button
            onClick={handleOpenAdd}
            className="flex items-center gap-2 px-4 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-bold shadow-md shadow-blue-500/20 transition-all active:scale-95"
          >
            <Plus className="w-4 h-4" />
            Add New Product
          </button>
        </div>
      </div>

      {/* Filter & Search Bar Toolbar */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-4 shadow-soft flex flex-col md:flex-row gap-3 items-stretch md:items-center justify-between">
        {/* Search */}
        <div className="relative flex-1">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            placeholder="Search by name, SKU, or barcode..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-9 pr-4 py-2 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:border-blue-500 transition-colors"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Category Filter */}
          <div className="flex items-center gap-1.5">
            <Filter className="w-3.5 h-3.5 text-slate-400" />
            <select
              value={selectedCategory}
              onChange={(e) => setSelectedCategory(e.target.value)}
              className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
            >
              <option value="All">All Categories</option>
              {categories.map((cat) => (
                <option key={cat.id} value={cat.name}>
                  {cat.name}
                </option>
              ))}
            </select>
          </div>

          {/* Stock Status Filter */}
          <select
            value={selectedStatus}
            onChange={(e) => setSelectedStatus(e.target.value)}
            className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
          >
            <option value="All">All Statuses</option>
            <option value="In Stock">In Stock</option>
            <option value="Low Stock">Low Stock</option>
            <option value="Critical Stock">Critical Stock</option>
            <option value="Out of Stock">Out of Stock</option>
            <option value="Expired">Expired</option>
          </select>

          {/* Sort By */}
          <div className="flex items-center gap-1.5">
            <ArrowUpDown className="w-3.5 h-3.5 text-slate-400" />
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs text-slate-700 dark:text-slate-300 rounded-xl px-3 py-2 focus:outline-none focus:border-blue-500"
            >
              <option value="name-asc">Name (A-Z)</option>
              <option value="name-desc">Name (Z-A)</option>
              <option value="price-asc">Price (Low to High)</option>
              <option value="price-desc">Price (High to Low)</option>
              <option value="stock-asc">Stock (Low to High)</option>
              <option value="stock-desc">Stock (High to Low)</option>
              <option value="expiry-asc">Expiry Date (Earliest)</option>
              <option value="date-asc">Date Added (Oldest)</option>
              <option value="date-desc">Date Added (Newest)</option>
            </select>
          </div>
        </div>
      </div>

      {/* Main Products Display */}
      {filteredProducts.length === 0 ? (
        <EmptyState
          title="No products match your criteria"
          description="Try clearing search filters or add a new product to your inventory."
          actionLabel="Clear Filters"
          onAction={() => {
            setSearch('');
            setSelectedCategory('All');
            setSelectedStatus('All');
          }}
        />
      ) : viewMode === 'table' ? (
        /* Table View */
        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-slate-50/80 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">
                  <th className="py-3.5 px-4">Product Info</th>
                  <th className="py-3.5 px-4">Category</th>
                  <th className="py-3.5 px-4 text-right">Cost Price</th>
                  <th className="py-3.5 px-4 text-right">Selling Price</th>
                  <th className="py-3.5 px-4 text-center">Current Stock</th>
                  <th className="py-3.5 px-4">Status</th>
                  <th className="py-3.5 px-4">Expiry</th>
                  <th className="py-3.5 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800 text-slate-700 dark:text-slate-300">
                {filteredProducts.map((p) => {
                  const expiryInfo = getExpiryStatus(p.expiryDate);
                  return (
                    <tr
                      key={p.id}
                      className="hover:bg-slate-50/60 dark:hover:bg-slate-800/40 transition-colors"
                    >
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-3">
                          {p.image ? (
                            <img
                              src={resolveAssetUrl(p.image)}
                              alt={p.name}
                              className="w-10 h-10 rounded-xl object-contain bg-slate-50 dark:bg-slate-800 ring-1 ring-slate-200 dark:ring-slate-700 shrink-0"
                            />
                          ) : (
                            <div className="w-10 h-10 rounded-xl bg-slate-100 dark:bg-slate-800 ring-1 ring-slate-200 dark:ring-slate-700 shrink-0 flex items-center justify-center">
                              <Package className="w-4 h-4 text-slate-400" />
                            </div>
                          )}
                          <div className="min-w-0">
                            <span className="font-bold text-slate-900 dark:text-white block truncate max-w-xs">
                              {p.name}
                            </span>
                            <div className="flex items-center gap-2 text-[10px] text-slate-400 mt-0.5">
                              <span>SKU: {p.sku}</span>
                              {p.barcode && <span>• Barcode: {p.barcode}</span>}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="py-3 px-4">
                        <span className="px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 font-medium">
                          {p.category}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-right font-medium">
                        {formatCurrency(p.purchasePrice, settings.store.currency)}
                      </td>
                      <td className="py-3 px-4 text-right font-bold text-slate-900 dark:text-white">
                        {formatCurrency(p.sellingPrice, settings.store.currency)}
                      </td>
                      <td className="py-3 px-4 text-center">
                        <span
                          className={`font-bold ${
                            Number(p.currentStock) === 0
                              ? 'text-rose-600 dark:text-rose-400'
                              : Number(p.currentStock) <= Number(p.minStockLevel)
                              ? 'text-amber-600 dark:text-amber-400'
                              : 'text-slate-800 dark:text-slate-200'
                          }`}
                        >
                          {p.currentStock} units
                        </span>
                        <span className="block text-[10px] text-slate-400">Min: {p.minStockLevel}</span>
                      </td>
                      <td className="py-3 px-4">
                        <Badge size="sm">{p.status}</Badge>
                      </td>
                      <td className="py-3 px-4">
                        <span className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-bold ${expiryInfo.badgeClass}`}>
                          {p.expiryDate ? formatDate(p.expiryDate) : 'N/A'}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          <button
                            onClick={() => {
                              setSelectedProduct(p);
                              setIsDetailOpen(true);
                            }}
                            className="p-1.5 text-slate-500 hover:text-blue-600 dark:hover:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-950/50 rounded-lg transition-colors"
                            title="View Details"
                          >
                            <Eye className="w-4 h-4" />
                          </button>
                          <button
                            onClick={() => handleOpenEdit(p)}
                            className="p-1.5 text-slate-500 hover:text-amber-600 dark:hover:text-amber-400 hover:bg-amber-50 dark:hover:bg-amber-950/50 rounded-lg transition-colors"
                            title="Edit Product"
                          >
                            <Edit2 className="w-4 h-4" />
                          </button>
                          <button
                            onClick={() => {
                              setSelectedProduct(p);
                              setIsDeleteOpen(true);
                            }}
                            className="p-1.5 text-slate-500 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/50 rounded-lg transition-colors"
                            title="Delete Product"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        /* Grid Cards View */
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
          {filteredProducts.map((p) => {
            const margin = (((p.sellingPrice - p.purchasePrice) / p.sellingPrice) * 100).toFixed(1);
            return (
              <div
                key={p.id}
                className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl overflow-hidden shadow-soft hover:shadow-soft-lg transition-all flex flex-col"
              >
                <div className="relative h-44 bg-slate-100 dark:bg-slate-800 overflow-hidden">
                  {p.image ? (
                    <img src={resolveAssetUrl(p.image)} alt={p.name} className="w-full h-full object-contain" />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center">
                      <Package className="w-10 h-10 text-slate-300 dark:text-slate-600" />
                    </div>
                  )}
                  <span
                    className={`absolute top-2.5 left-2.5 text-[10px] font-extrabold px-2 py-0.5 rounded-md text-white ${
                      Number(p.currentStock) === 0
                        ? 'bg-rose-600'
                        : Number(p.currentStock) <= Number(p.minStockLevel)
                          ? 'bg-amber-600'
                          : 'bg-slate-900/80 backdrop-blur-sm'
                    }`}
                  >
                    {p.currentStock} in stock
                  </span>
                  <button
                    type="button"
                    onClick={() => addToCart(p)}
                    disabled={Number(p.currentStock) <= 0}
                    title={Number(p.currentStock) <= 0 ? 'Out of stock' : 'Add to Cart'}
                    className={`absolute top-2.5 right-2.5 p-1.5 rounded-lg text-white shadow-sm transition-colors ${
                      Number(p.currentStock) <= 0
                        ? 'bg-slate-400/80 cursor-not-allowed'
                        : 'bg-blue-600 hover:bg-blue-700'
                    }`}
                  >
                    <ShoppingCart className="w-3.5 h-3.5" />
                  </button>
                  <div className="absolute bottom-2.5 right-2.5 bg-slate-900/80 backdrop-blur-sm text-white px-2 py-0.5 rounded-md text-[10px] font-bold">
                    Margin {margin}%
                  </div>
                </div>

                <div className="p-4 flex-1 flex flex-col justify-between">
                  <div>
                    <span className="text-[10px] font-bold text-blue-600 dark:text-blue-400 uppercase tracking-wide">
                      {p.category}
                    </span>
                    <h3 className="font-bold text-slate-900 dark:text-white text-sm line-clamp-1 mt-0.5">
                      {p.name}
                    </h3>
                    <p className="text-[11px] text-slate-400 mt-1 line-clamp-2">{p.description}</p>
                  </div>

                  <div className="mt-4 pt-3 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between">
                    <div>
                      <span className="text-[10px] text-slate-400 block">Retail Price</span>
                      <span className="text-sm font-bold text-slate-900 dark:text-white">
                        {formatCurrency(p.sellingPrice, settings.store.currency)}
                      </span>
                    </div>
                    <div className="text-right">
                      <span className="text-[10px] text-slate-400 block">Stock</span>
                      <span
                        className={`text-sm font-bold ${
                          p.currentStock <= p.minStockLevel ? 'text-amber-600' : 'text-slate-800 dark:text-slate-200'
                        }`}
                      >
                        {p.currentStock} units
                      </span>
                    </div>
                  </div>

                  <div className="mt-3 flex items-center gap-1.5 pt-2">
                    <button
                      onClick={() => {
                        setSelectedProduct(p);
                        setIsDetailOpen(true);
                      }}
                      className="flex-1 py-1.5 text-xs font-semibold text-slate-700 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 rounded-xl transition-colors"
                    >
                      Details
                    </button>
                    <button
                      onClick={() => handleOpenEdit(p)}
                      className="p-1.5 text-amber-600 bg-amber-50 dark:bg-amber-950/50 hover:bg-amber-100 rounded-xl transition-colors"
                      title="Edit"
                    >
                      <Edit2 className="w-3.5 h-3.5" />
                    </button>
                    <button
                      onClick={() => {
                        setSelectedProduct(p);
                        setIsDeleteOpen(true);
                      }}
                      className="p-1.5 text-rose-600 bg-rose-50 dark:bg-rose-950/50 hover:bg-rose-100 rounded-xl transition-colors"
                      title="Delete"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Add / Edit Product Modal */}
      <Modal
        isOpen={isAddEditOpen}
        onClose={() => setIsAddEditOpen(false)}
        title={selectedProduct ? 'Edit Product Details' : 'Add New Inventory Product'}
        subtitle="Ensure SKU, barcodes and cost prices match your vendor manifests"
        maxWidth="max-w-2xl"
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Name */}
            <div className="md:col-span-2">
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Product Name *
              </label>
              <input
                type="text"
                value={formData.name}
                onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                placeholder="e.g. Amul Taaza Homogenised Toned Milk 1L"
                className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                  formErrors.name ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
              />
              {formErrors.name && <p className="text-[10px] text-rose-500 mt-1">{formErrors.name}</p>}
            </div>

            {/* SKU */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                SKU (Stock Keeping Unit) *
              </label>
              <input
                type="text"
                value={formData.sku}
                onChange={(e) => setFormData({ ...formData, sku: e.target.value })}
                placeholder="e.g. MILK-AMUL-01"
                className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl uppercase font-mono focus:outline-none ${
                  formErrors.sku ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
              />
              {formErrors.sku && <p className="text-[10px] text-rose-500 mt-1">{formErrors.sku}</p>}
            </div>

            {/* Barcode */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                EAN / Barcode (Optional)
              </label>
              <input
                type="text"
                value={formData.barcode}
                onChange={(e) => setFormData({ ...formData, barcode: e.target.value })}
                placeholder="e.g. 8901262010051"
                className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl font-mono focus:outline-none focus:border-blue-500"
              />
            </div>

            {/* Category */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Category *
              </label>
              {isAddingCategory ? (
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    autoFocus
                    value={newCategoryName}
                    onChange={(e) => setNewCategoryName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        handleAddCategory();
                      }
                    }}
                    placeholder="New category name"
                    className="flex-1 px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
                  />
                  <button
                    type="button"
                    onClick={handleAddCategory}
                    disabled={!newCategoryName.trim()}
                    className="px-3 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded-xl"
                  >
                    Add
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setIsAddingCategory(false);
                      setNewCategoryName('');
                    }}
                    className="px-3 py-2 text-xs text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl"
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <div className="flex items-center gap-2">
                  <select
                    value={formData.category}
                    onChange={(e) => setFormData({ ...formData, category: e.target.value })}
                    className={`flex-1 px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                      formErrors.category ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                    }`}
                  >
                    <option value="">Select a category</option>
                    {categories.map((cat) => (
                      <option key={cat.id} value={cat.name}>
                        {cat.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => setIsAddingCategory(true)}
                    className="flex items-center gap-1 px-3 py-2 text-xs font-semibold text-blue-600 bg-blue-50 dark:bg-blue-950/50 hover:bg-blue-100 rounded-xl whitespace-nowrap"
                  >
                    <Plus className="w-3.5 h-3.5" /> New
                  </button>
                </div>
              )}
              {formErrors.category && !isAddingCategory && (
                <p className="text-[10px] text-rose-500 mt-1">{formErrors.category}</p>
              )}
            </div>

            {/* Primary Supplier */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Primary Supplier
              </label>
              <select
                value={formData.supplierId}
                onChange={(e) => setFormData({ ...formData, supplierId: e.target.value })}
                className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
              >
                {suppliers.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.leadTime}d lead)
                  </option>
                ))}
              </select>
            </div>

            {/* Purchase Price */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Purchase Cost (₹) *
              </label>
              <input
                type="number"
                step="0.01"
                value={formData.purchasePrice}
                onChange={(e) => setFormData({ ...formData, purchasePrice: e.target.value })}
                placeholder="62.00"
                className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                  formErrors.purchasePrice ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
              />
              {formErrors.purchasePrice && (
                <p className="text-[10px] text-rose-500 mt-1">{formErrors.purchasePrice}</p>
              )}
            </div>

            {/* Selling Price */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Retail Selling Price (₹) *
              </label>
              <input
                type="number"
                step="0.01"
                value={formData.sellingPrice}
                onChange={(e) => setFormData({ ...formData, sellingPrice: e.target.value })}
                placeholder="72.00"
                className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                  formErrors.sellingPrice ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
              />
              {formErrors.sellingPrice && (
                <p className="text-[10px] text-rose-500 mt-1">{formErrors.sellingPrice}</p>
              )}
            </div>

            {/* GST Slab */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                GST Slab (%) *
              </label>
              <select
                value={formData.gstRate}
                onChange={(e) => setFormData({ ...formData, gstRate: e.target.value })}
                className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
              >
                {[0, 5, 12, 18, 28].map((rate) => (
                  <option key={rate} value={String(rate)}>
                    {rate}%
                  </option>
                ))}
              </select>
            </div>

            {/* Current Stock */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Current Initial Stock *
              </label>
              <input
                type="number"
                value={formData.currentStock}
                onChange={(e) => setFormData({ ...formData, currentStock: e.target.value })}
                placeholder="20"
                className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                  formErrors.currentStock ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
              />
              {formErrors.currentStock && (
                <p className="text-[10px] text-rose-500 mt-1">{formErrors.currentStock}</p>
              )}
            </div>

            {/* Minimum Stock Level */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Reorder Threshold (Min Stock) *
              </label>
              <input
                type="number"
                value={formData.minStockLevel}
                onChange={(e) => setFormData({ ...formData, minStockLevel: e.target.value })}
                placeholder="10"
                className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                  formErrors.minStockLevel ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                }`}
              />
            </div>

            {/* Expiry Date */}
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Batch Expiry Date
              </label>
              <input
                type="date"
                value={formData.expiryDate}
                onChange={(e) => setFormData({ ...formData, expiryDate: e.target.value })}
                className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
              />
            </div>

            {/* Product Image */}
            <div className="md:col-span-2">
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Product Image
              </label>

              <div className="flex items-start gap-2.5">
                <button
                  type="button"
                  onClick={() => handleCropRemoteImage(formData.image)}
                  disabled={!formData.image || isUploadingImage}
                  title={formData.image ? 'Click to crop this image again' : 'No image selected'}
                  aria-label="Crop current product image"
                  className="w-12 h-12 rounded-xl bg-slate-50 dark:bg-slate-800 ring-1 ring-slate-200 dark:ring-slate-700 flex items-center justify-center overflow-hidden shrink-0 disabled:cursor-default"
                >
                  {formData.image ? (
                    <img
                      src={resolveAssetUrl(formData.image)}
                      alt="Product preview"
                      className="w-full h-full object-contain"
                    />
                  ) : (
                    <Package className="w-5 h-5 text-slate-300 dark:text-slate-600" />
                  )}
                </button>

                <div className="flex-1 min-w-0 space-y-2">
                  <div className="flex flex-wrap items-start gap-2">
                    {/* Upload / Remove are stacked so Remove sits directly
                        below the Upload Image button; the URL field takes
                        the remaining width on desktop and wraps to a full
                        line on narrow screens so the placeholder is never
                        cut off. */}
                    <div className="flex flex-col gap-2 shrink-0">
                      <button
                        type="button"
                        onClick={() => imageInputRef.current?.click()}
                        data-skip-image-url-crop="true"
                        disabled={isUploadingImage}
                        className="flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-semibold text-blue-600 bg-blue-50 dark:bg-blue-950/50 hover:bg-blue-100 disabled:opacity-60 rounded-xl"
                      >
                        {isUploadingImage ? (
                          <><Loader2 className="w-3.5 h-3.5 animate-spin" /> Uploading...</>
                        ) : (
                          <><ImagePlus className="w-3.5 h-3.5" /> Upload Image</>
                        )}
                      </button>

                      {formData.image && (
                        <button
                          type="button"
                          onClick={() => {
                            setFormData(prev => ({ ...prev, image: '' }));
                            setFormErrors(prev => ({ ...prev, image: undefined }));
                          }}
                          data-skip-image-url-crop="true"
                          className="flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-semibold text-white bg-rose-600 hover:bg-rose-700 rounded-xl"
                        >
                          Remove
                        </button>
                      )}
                    </div>

                    <input
                      type="text"
                      value={formData.image}
                      onChange={(e) => {
                        imageUrlDirtyRef.current = true;
                        setFormData(prev => ({ ...prev, image: e.target.value }));
                        setFormErrors(prev => ({ ...prev, image: undefined }));
                      }}
                      onBlur={(e) => {
                        if (e.relatedTarget?.dataset?.skipImageUrlCrop) return;
                        if (!imageUrlDirtyRef.current) return;
                        imageUrlDirtyRef.current = false;
                        handleCropRemoteImage(e.target.value);
                      }}
                      onPaste={(e) => {
                        const pastedValue = e.clipboardData.getData('text').trim();
                        if (!pastedValue) return;
                        e.preventDefault();
                        imageUrlDirtyRef.current = false;
                        setFormData(prev => ({ ...prev, image: pastedValue }));
                        handleCropRemoteImage(pastedValue);
                      }}
                      placeholder="Or paste an image URL (https://...)"
                      className="flex-1 min-w-[200px] px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
                    />
                  </div>

                  <input
                    ref={imageInputRef}
                    type="file"
                    accept={IMAGE_ACCEPT}
                    onChange={handleImageSelect}
                    className="hidden"
                  />

                  {formErrors.image && (
                    <p className="text-[10px] text-rose-500">{formErrors.image}</p>
                  )}
                </div>
              </div>
            </div>

            {/* Description */}
            <div className="md:col-span-2">
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Product Description
              </label>
              <textarea
                rows={2}
                value={formData.description}
                onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                placeholder="Short commercial specification, pack size, ingredients..."
                className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          <div className="flex items-center justify-end gap-3 pt-4 border-t border-slate-100 dark:border-slate-800">
            <button
              type="button"
              onClick={() => setIsAddEditOpen(false)}
              className="px-4 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="px-5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-md transition-colors"
            >
              {selectedProduct ? 'Save Changes' : 'Create Product'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Product Detail Modal */}
      {selectedProduct && (
        <Modal
          isOpen={isDetailOpen}
          onClose={() => setIsDetailOpen(false)}
          title="Product Specification & Master Data"
          maxWidth="max-w-xl"
        >
          <div className="space-y-4">
            <div className="flex items-start gap-4">
              {selectedProduct.image ? (
                <img
                  src={resolveAssetUrl(selectedProduct.image)}
                  alt={selectedProduct.name}
                  className="w-24 h-24 rounded-2xl object-contain bg-slate-50 dark:bg-slate-800 ring-1 ring-slate-200 dark:ring-slate-700 shadow-sm shrink-0"
                />
              ) : (
                <div className="w-24 h-24 rounded-2xl bg-slate-100 dark:bg-slate-800 ring-1 ring-slate-200 dark:ring-slate-700 shrink-0 flex items-center justify-center">
                  <Package className="w-7 h-7 text-slate-300 dark:text-slate-600" />
                </div>
              )}
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2">
                  <Badge size="sm">{selectedProduct.category}</Badge>
                  <Badge size="sm">{selectedProduct.status}</Badge>
                </div>
                <h3 className="text-base font-bold text-slate-900 dark:text-white mt-1">
                  {selectedProduct.name}
                </h3>
                <p className="text-xs text-slate-500 mt-1 leading-relaxed">
                  {selectedProduct.description || 'No description provided.'}
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 pt-3 border-t border-slate-100 dark:border-slate-800 text-xs">
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">SKU</span>
                <span className="font-mono font-bold text-slate-900 dark:text-white mt-0.5 block">
                  {selectedProduct.sku}
                </span>
              </div>
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">Barcode</span>
                <span className="font-mono text-slate-700 dark:text-slate-300 mt-0.5 block">
                  {selectedProduct.barcode || 'N/A'}
                </span>
              </div>
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">Gross Margin</span>
                <span className="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5 block">
                  {(((selectedProduct.sellingPrice - selectedProduct.purchasePrice) / selectedProduct.sellingPrice) * 100).toFixed(1)}%
                </span>
              </div>
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">Cost Price</span>
                <span className="font-bold text-slate-900 dark:text-white mt-0.5 block">
                  {formatCurrency(selectedProduct.purchasePrice, settings.store.currency)}
                </span>
              </div>
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">Selling Price</span>
                <span className="font-bold text-blue-600 dark:text-blue-400 mt-0.5 block">
                  {formatCurrency(selectedProduct.sellingPrice, settings.store.currency)}
                </span>
              </div>
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">GST Slab</span>
                <span className="font-bold text-slate-900 dark:text-white mt-0.5 block">
                  {selectedProduct.gstRate ?? settings.store.taxRate ?? 5}%
                </span>
              </div>
              <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl">
                <span className="text-[10px] text-slate-400 block uppercase font-bold">Stock on Hand</span>
                <span className="font-bold text-slate-900 dark:text-white mt-0.5 block">
                  {selectedProduct.currentStock} (Min: {selectedProduct.minStockLevel})
                </span>
              </div>
            </div>

            <div className="p-3 bg-slate-50 dark:bg-slate-800/60 rounded-xl flex items-center justify-between text-xs">
              <div className="flex items-center gap-2">
                <Building2 className="w-4 h-4 text-slate-400" />
                <div>
                  <span className="text-[10px] text-slate-400 block">Supplier</span>
                  <span className="font-bold text-slate-800 dark:text-slate-200">
                    {selectedProduct.supplierName || 'Direct Manufacturer'}
                  </span>
                </div>
              </div>
              <div className="text-right">
                <span className="text-[10px] text-slate-400 block">Batch Expiry</span>
                <span className="font-bold text-slate-800 dark:text-slate-200">
                  {selectedProduct.expiryDate ? formatDate(selectedProduct.expiryDate) : 'Non-perishable'}
                </span>
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-3">
              <button
                onClick={() => {
                  setIsDetailOpen(false);
                  handleOpenEdit(selectedProduct);
                }}
                className="px-4 py-2 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-xl transition-colors"
              >
                Edit Details
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* Delete Confirmation Modal */}
      <ConfirmModal
        isOpen={isDeleteOpen}
        onClose={() => setIsDeleteOpen(false)}
        onConfirm={handleDeleteConfirm}
        title="Delete Product"
        message={`Are you sure you want to permanently delete "${selectedProduct?.name}" (SKU: ${selectedProduct?.sku})? This will remove it from future sales registers.`}
        confirmText="Confirm Delete"
      />

      {/* Product Image Cropper */}
      <ImageCropModal
        file={cropFile}
        imageSrc={cropImageSrc}
        isOpen={!!cropFile || !!cropImageSrc}
        onCancel={() => {
          setCropFile(null);
          setCropImageSrc(null);
        }}
        onCropComplete={handleCroppedProductImage}
        aspectRatio={1}
        cropShape="rect"
        title="Crop Product Image"
      />
    </div>
  );
};
